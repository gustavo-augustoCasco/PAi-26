# merge_resolver — backbone of the conflict-resolution model

PAi 26 THALES · Frente B · 22/11/2026

Training, validation and test code for the model that resolves Python merge conflicts
(sections 8 and 9 of the project specification). The model itself is a placeholder:
`DummyResolver`, a tiny byte-level network. A real model replaces it with one flag.

**Status.** The parts without PyTorch (`data.py`, `scoring.py`, `evaluate.py`, `baselines.py`,
`api_model.py`) are tested, including on the 7 221 blocks of dataset B. `api_model.py` now talks to
**OpenRouter** by default (14/12/2026); its settings and error handling are tested, and a real call
reached OpenRouter, but no full run with a live key has been made yet. The PyTorch parts (`model.py`,
`train.py`) have **not been run**: PyTorch was not available where this was written. `HFResolver` has
not been run either.

## Quick start: solve conflicts with an OpenRouter model

All commands are run from this folder (`cd "Front B\MergeSolver"`).

1. **Settings**: the key and model live in `Front B\.env`, shared with the OpenRouter script. If it
   doesn't exist yet, set it up as described in [Front B/README.md](../README.md).
   `OPENROUTER_MODEL` picks the model; errors are explained there too.
2. **Install** (no PyTorch needed):

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. **Try it on the 3 demo conflicts** in `examples/demo_conflicts.jsonl` (costs well under a cent):

   ```powershell
   python -m merge_resolver.evaluate --model api --data examples/demo_conflicts.jsonl --cache runs/api_cache.jsonl --out runs/demo.json
   ```

   It prints a one-line summary. `runs/demo.json` has the metrics; `runs/demo.rows.jsonl` has, for each
   conflict, the model's answer (`response`) and how it was judged (`category`).

4. **Real evaluation** on dataset B: download the `dataset_B_2048.part0*.jsonl.gz` files from the Drive
   folder *Dataset B - dépôts publics*, put them in a `data` folder here (dataset files are never
   committed), then:

   ```powershell
   python -m merge_resolver.evaluate --model api --data "data/dataset_B*.jsonl.gz" --partition validation --sample 200 --cache runs/api_cache.jsonl --out runs/llm.json
   ```

   - Another model for one run, without editing `.env`: `--model api:<model ID>`.
   - Compare with the no-AI strategies: `--model baseline:left` (or `right`, `both`, `base`, `abstain`).
   - Stopped by an error or a rate limit? Run the same command again: with `--cache`, answers already
     received are reused, not paid for twice.
   - **Only public data** (sources A, B, D) may be sent to OpenRouter, never the client's code.

Hosted models are for **evaluation only**: training (`train.py`) changes the model's weights, which an
API does not give access to. Training still uses `dummy` or `hf:<model name>` on a GPU machine.

### What each category means

| Category | Meaning |
| --- | --- |
| `text_identical` | Exactly what the developer committed |
| `normalized_identical` | Same code, differs only in comments or spacing |
| `ast_identical` | Same Python syntax tree (e.g. extra parentheses) |
| `conflict_kept` | The model abstained and returned the conflict unchanged |
| `different` | Valid answer, but not the developer's resolution |
| `invalid` | No single code block, context changed, invalid Python or markers left |

**Net score** = (correct − λ × wrong) / total, with λ = 2 and wrong = `different` + `invalid`, so a wrong
answer costs more than an abstention. **Precision** = correct / (correct + wrong).

## Layout

| File | Role | Needs PyTorch |
| --- | --- | --- |
| `merge_resolver/data.py` | Reads the dataset JSONL files; one `Example` per conflict block | no |
| `merge_resolver/scoring.py` | The 3 automatic checks, the 6 categories, the reward, the metrics | no |
| `merge_resolver/evaluate.py` | Validation and test: generate, classify, report | no (the model does) |
| `merge_resolver/baselines.py` | Reference strategies without AI: keep left, keep right, both, base, abstain | no |
| `merge_resolver/api_model.py` | A hosted model: OpenRouter by default (settings in `Front B/.env`), or any OpenAI-compatible API | no |
| `merge_resolver/model.py` | `ResolverModel` interface, `DummyResolver`, `HFResolver` | yes |
| `merge_resolver/train.py` | GRPO and SFT training, periodic validation, checkpoints | yes |
| `tests/test_backbone.py` | Tests of data, scoring, evaluation and OpenRouter settings | no |
| `examples/demo_conflicts.jsonl` | 3 small made-up conflicts to try the pipeline | no |

## Swapping the model

Everything talks to the `ResolverModel` interface (`model.py`):

| Method | What it does |
| --- | --- |
| `encode_prompt(prompt)` | Prompt to token ids, chat template included |
| `encode_response(text)` | Answer to token ids, ending with `eos_id` |
| `decode(ids)` | Token ids to text |
| `forward(input_ids, attention_mask)` | Next-token logits `[batch, time, vocab]` |
| `generate(prompts, num_samples, max_new_tokens, temperature)` | Answers; a default loop built on `forward` is provided |

```
--model dummy                  # fictitious model, CPU
--model hf:<model name>        # Hugging Face model + LoRA adapters (HFResolver)
--model api                    # OpenRouter, model from OPENROUTER_MODEL in Front B/.env, evaluation only (default)
--model api:<model ID>         # another OpenRouter model (or another provider with --api-base and LLM_API_KEY)
--model baseline:<strategy>    # left, right, both, base or abstain, evaluation only
```

Any other model: subclass `ResolverModel`, implement the four first methods, add it to `build_model`.

## Running

```
# training with validation every N steps (quick settings for the fictitious model)
python -m merge_resolver.train --mode grpo --model dummy --data "dataset_B.part*.jsonl.gz" \
       --out-dir runs/debug --limit 32 --max-steps 4 --group-size 4 --max-new-tokens 64 \
       --eval-every 2 --eval-examples 8

# supervised control, same data and validation
python -m merge_resolver.train --mode sft --model dummy --data "dataset_B.part*.jsonl.gz" --out-dir runs/sft

# test
python -m merge_resolver.evaluate --model dummy --checkpoint runs/debug/best.pt \
       --data "source_A/*.jsonl.gz" --out runs/debug/test_report.json

# reference strategy, no PyTorch needed
python -m merge_resolver.evaluate --model baseline:left --data "dataset_B.part*.jsonl.gz" \
       --partition validation --out runs/left.json

# OpenRouter model on a random sample of 200 validation blocks (public data only; key and model in Front B/.env)
python -m merge_resolver.evaluate --model api \
       --data "dataset_B.part*.jsonl.gz" --partition validation --sample 200 \
       --requests-per-minute 20 --cache runs/api_cache.jsonl --out runs/llm.json

# tests
python -m pytest tests -q
```

- **Train**: partition `train` of dataset B.
- **Validation**: partition `validation` of dataset B (other repositories than train). It picks the
  checkpoint (`best.pt`, highest net score).
- **Test**: a separate file with the same fields (sources A and C). It does not exist yet, and must
  never be used to choose a setting.

A run writes `config.json`, `log.jsonl` (one line per step and per validation), `best.pt`, `last.pt`.

## What is implemented

| Element | Value | Where |
| --- | --- | --- |
| Checks | one code block, context unchanged, valid Python | `scoring.run_checks` |
| Categories | text / normalized / AST identical, conflict kept, different, invalid | `scoring.classify` |
| Reward | format 1 + {1.0, 0.5, 0.1, 0 or −μ} − syntax penalty | `scoring.reward` |
| Metrics | shares, precision, net score with λ, trivial vs non-trivial | `scoring.summarize`, `evaluate.evaluate` |
| GRPO | G = 16, temperature 0.9, ε = 0.2, β = 0, loss divided by the tokens of the step | `train.grpo_step` |
| SFT | cross-entropy on the answer tokens only, prompt masked | `train.sft_step` |
| Optimiser | AdamW, learning rate 5e-5, 30 warm-up steps | `train.train` |
| Real model | 4-bit base, LoRA rank and alpha 128 | `model.HFResolver` |

## Choices

- **λ = 2 and μ = 0**, decided on 22/11/2026 (`--lam 2.0`, `--mu 0.0`, the defaults).
- **Syntax check with `ast.parse`, not `compile()`**: `compile()` refuses a bare `return` in a fragment
  cut out of a function. The check applies only when the reference parses on its own, which is the
  case for 2 694 of the 7 221 blocks of dataset B (37 %).
- **Code block**: the answer is read from the first to the last fence line, so code containing ```
  is handled. An answer with several blocks fails the context check.
- **Prompt length** is not enforced by default (`--max-prompt-tokens 0`): the fictitious model counts
  bytes, not tokens. Set 512 with the real model.

## Not included yet

Word-level pre-merge without AI, search for similar past conflicts, the CLI, paged 8-bit AdamW.
