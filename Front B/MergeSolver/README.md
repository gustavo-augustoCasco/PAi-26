# MergeSolver: resolving merge conflicts with OpenRouter models

PAi 26 THALES · Frente B

`merge_resolver` asks a model hosted on [OpenRouter](https://openrouter.ai) to resolve Python merge
conflicts, then checks each answer automatically against the resolution the developer actually
committed (sections 8 and 9 of the project specification). The conflicts come from
[`Front B/dataset`](../dataset/README.md): 41 358 blocks from 293 repositories, all usable.

No model is trained: the project uses hosted models as they are. (The first version of this code,
on Drive, also had PyTorch training; it was removed on 14/12/2026.)

## Quick start

All commands are run from this folder (`cd "Front B\MergeSolver"`).

1. **Settings**: the key and model live in `Front B\.env`, shared with the OpenRouter script. If it
   doesn't exist yet, set it up as described in [Front B/README.md](../README.md).
   `OPENROUTER_MODEL` picks the model; errors are explained there too.
2. **Install**:

   ```powershell
   python -m pip install -r requirements.txt
   ```

3. **Try it on the 3 demo conflicts** in `examples/demo_conflicts.jsonl` (well under a cent):

   ```powershell
   python -m merge_resolver.evaluate --model api --data examples/demo_conflicts.jsonl --cache runs/api_cache.jsonl --out runs/demo.json
   ```

4. **Evaluate on the dataset**. Start with a random sample: the full 41 358 blocks is about
   48 million prompt tokens (an estimate), plus the answers, so check the model's price first.

   ```powershell
   python -m merge_resolver.evaluate --model api --sample 200 --cache runs/api_cache.jsonl --out runs/llm.json
   ```

It prints a one-line summary. `runs/llm.json` has the metrics (overall, for trivial and
non-trivial conflicts, per source, per repository in `by_repo`); `runs/llm.rows.jsonl` has, for each
conflict, the model's answer (`response`) and how it was judged (`category`); `runs/llm.results.csv`
has one row per block (`model`, `id`, `repo`, `resolution_kind`, `category`), to compare models
and repositories in a spreadsheet or pandas. Output in `runs/` is never committed.

### Options

| Option | What it does |
| --- | --- |
| `--model api` | OpenRouter, model from `OPENROUTER_MODEL` in `Front B\.env` (default) |
| `--model api:<model ID>` | Another OpenRouter model for this run, e.g. `api:anthropic/claude-haiku-5.5` |
| `--model baseline:<strategy>` | No AI: `left`, `right`, `both`, `base` or `abstain`. Free; the numbers a model has to beat |
| `--sample N` / `--seed S` | A fixed random subset of N blocks (same S, same blocks) |
| `--default-branch-only` | Only merges on the default branch, whose resolutions are the most reliable |
| `--repos a/b,c/d` | Only these repositories (names as in `Front B/dataset/repos.csv`) |
| `--data <files>` | Other JSONL files (glob allowed); default: every shard of `Front B/dataset` |
| `--cache <file>` | Keep every answer; a run stopped by an error resumes without paying twice |
| `--requests-per-minute N` | Pace of API calls (default 20) |
| `--max-new-tokens N` | Longest answer allowed (default 2048) |
| `--prompt baseline\|v2\|v2plus` | What the model reads (`merge_resolver/prompts.py`). `baseline` (default): the original instruction in one message. `v2`: a system message that explains diff3, says a wrong answer costs twice an abstention and asks for a 1–3 sentence explanation before the code; the user message gives the file path and the snippet. `v2plus` (v2+): as v2, but the model returns only the lines that replace the conflict, or `ABSTAIN` (also accepted as the whole answer without a code block); the program puts the context back before scoring |
| `--prompt-lambda λ` | v2 / v2plus: state the scoring in plain numbers ("a right resolution earns 1 point, a wrong one loses λ points, and returning the snippet unchanged scores 0") instead of the original "costs twice as much" |
| `--word-merge` | First merge word by word without AI (`merge_resolver/wordmerge.py`); only the blocks it cannot merge go to the model. Each row's `solved_by` says which step answered |
| `--api-base <URL>` | Another OpenAI-compatible provider instead of OpenRouter (key in `LLM_API_KEY`) |

**Only public data** (sources A, B, D) may be sent to OpenRouter, never the client's code.

### Reference results without AI

Measured on 15/12/2026 on the 41 358 blocks of the dataset.

| Strategy | Correct | Net score |
| --- | ---: | ---: |
| keep left | 32.8 % | −1.02 |
| keep right | 29.3 % | −1.12 |
| both sides | 11.0 % | −1.67 |
| abstain | 0 % | 0.00 |

A useful model has to beat keeping the left side (33 % correct) while making fewer mistakes:
abstaining on every block already scores 0, better than any of these strategies.

## How answers are judged

The model receives the conflict with its context and must return the whole snippet in one code
block, either resolved or unchanged (abstaining). Three automatic checks, then a comparison with the
developer's resolution:

| Category | Meaning |
| --- | --- |
| `text_identical` | Exactly what the developer committed |
| `normalized_identical` | Same code, differs only in comments or spacing |
| `ast_identical` | Same Python syntax tree (e.g. extra parentheses) |
| `conflict_kept` | The model abstained and returned the conflict unchanged |
| `different` | Valid answer, but not the developer's resolution |
| `invalid` | No single code block, context changed, invalid Python or markers left |

The first three count as **correct**, the last two as **wrong**.
**Net score** = (correct − λ × wrong) / total, with λ = 2, so a wrong answer costs more than an
abstention. **Precision** = correct / (correct + wrong). Change λ with `--lam`.

## Grid of experiments

[`experiments/grid.csv`](experiments/grid.csv) lists every configuration tested (repositories,
prompt, wording, λ in the prompt, λ of the score, model), one per row; add rows to test more.
`python experiments/run_grid.py` runs only what is missing, then writes the scores of every
configuration to `experiments/results.csv` (`--dry-run` lists what would be sent to the API first).
Configurations that differ only in the λ of the score share their answers: rescoring costs nothing.

## Layout

| File | Role |
| --- | --- |
| `merge_resolver/data.py` | Reads the dataset; one `Example` per usable conflict block |
| `merge_resolver/api_model.py` | The OpenRouter model: settings from `.env`, retries, cache |
| `merge_resolver/baselines.py` | Reference strategies without AI |
| `merge_resolver/wordmerge.py` | Word-level three-way merge without AI, tried before the model |
| `merge_resolver/prompts.py` | The prompts (`baseline`, `v2`) |
| `merge_resolver/scoring.py` | The 3 automatic checks, the 6 categories, the metrics |
| `merge_resolver/evaluate.py` | Command line: run a model on the blocks, classify, report |
| `tests/test_backbone.py` | Tests (`python -m pytest tests -q`) |
| `examples/demo_conflicts.jsonl` | 3 small made-up conflicts to try the pipeline |

Any other model only needs a `generate(prompts, num_samples, max_new_tokens, temperature)` method
returning, for each prompt, a list of answers with a `.text` (see `APIResolver`).

## Choices

- **λ = 2**, decided on 22/11/2026.
- **Syntax check with `ast.parse`, not `compile()`**: `compile()` refuses a bare `return` in a fragment
  cut out of a function. The check applies only when the reference parses on its own.
- **Code block**: the answer is read from the first to the last fence line, so code containing ```
  is handled. An answer with several blocks fails the context check. A `<think>` section before the
  answer is ignored.
- **Temperature 0**: one deterministic answer per conflict.

## Not included yet

Search for similar past conflicts, a command to resolve the
conflicts of a real repository.
