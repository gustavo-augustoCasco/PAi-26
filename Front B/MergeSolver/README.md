# MergeSolver: resolving merge conflicts, with and without AI

PAi 26 THALES · Frente B

A conflict block goes first through rules that need no AI (**Sans IA**); what they cannot resolve is
sent to a model hosted on [OpenRouter](https://openrouter.ai). Every answer is then checked against
the resolution the developer actually committed. The conflicts come from
[`Front B/dataset`](../dataset/README.md): 41 358 blocks from 293 repositories.

## Files

| File | Role |
| --- | --- |
| `arch.py` | The architecture: `SansIA` (rules), `Model` (OpenRouter), `Solver` (both together) |
| `prompt.yaml` | Every prompt, by name. `baseline` is the default |
| `grid.py` | The run: which models, prompts, lambdas and blocks. **This is the file you edit** |
| `solver.py` | Runs the grid, scores, writes the results (`--dry-run`: cost estimate, sends nothing) |
| `budget.py` | Live OpenRouter prices, and the hard caps in $ and in calls of a paid run |
| `cascade.py` | Combinations of models (fallback, agreement, escalation, vote), scored from the answers already paid for |
| `routing.py` | A cheap model first, a stronger one only where the cheap answer looks unsafe; scored the same way |
| `data.py` | Reads the blocks of the dataset |
| `scoring.py` | The automatic checks, the categories, the metrics |
| `demo.ipynb` | The same pipeline step by step, on two conflicts of one repository |
| `demo/`, `experiments/` | The OpenMDAO experiments of 15/12/2026 (3 models × prompts × λ): results and reports |
| `tests/` | `python -m pytest tests -q` |

## A run

From this folder (`cd "Front B\MergeSolver"`):

1. **Install** (once):

   ```powershell
   python -m pip install -r requirements.txt
   ```

2. **Key** (once per computer): create `Front B\.env` and paste your OpenRouter key in it.

   ```powershell
   Copy-Item "..\.env.example" "..\.env"
   notepad "..\.env"
   ```

   Details and error messages: [Front B/README.md](../README.md).

3. **Grid**: edit the lists at the top of `grid.py`.

   | Setting | Meaning |
   | --- | --- |
   | `MODELS` | OpenRouter model IDs (examples are commented out). `None`: no model, Sans IA alone |
   | `PROMPTS` | Names from `prompt.yaml` |
   | `LAMBDAS` | λ, the cost of a wrong answer |
   | `SANS_IA` | `True`: rules first, model on the rest. `False`: model alone. `[True, False]` compares both |
   | `REPOS` | `"all"`, or names from `dataset/repos.csv` |
   | `BLOCKS` | `"all"`, or block ids from `dataset/index.csv` |
   | `SAMPLE`, `SEED` | A fixed random subset of the selection |

   There is one run per combination of `MODELS` × `PROMPTS` × `LAMBDAS` × `SANS_IA`. As committed,
   the grid is a small test: one model, the 30 blocks of `httpie/cli` (26 API calls).

4. **Run**:

   ```powershell
   python solver.py
   ```

It prints one line per run and writes `runs/<NAME>/` (never committed): `summary.csv` (metrics per
run), `results.csv` (one line per run and block: `solved_by`, `category`) and `answers.jsonl` (the
same with the full answers). API answers are kept in `runs/cache.jsonl`: a run stopped by an error
resumes without paying twice, and two runs that send the same prompt to the same model pay once.

The full dataset is about 48 million prompt tokens (an estimate), plus the answers: check the
model's price and start with `SAMPLE`.

**Only public data** may be sent to OpenRouter (the dataset is), never the client's code.

## Running the grid on GitHub Actions

For a big grid, or from a phone: the workflow **Merge grid** (`.github/workflows/merge-grid.yml`)
runs `solver.py` on GitHub's machines. It never starts by itself.

1. Once: add the OpenRouter key as a repository secret named `LLM_API_KEY`
   (Settings → Secrets and variables → Actions). The workflow gives it to the code as
   `OPENROUTER_API_KEY`, only in the step that runs the grid.
2. Actions → **Merge grid** → **Run workflow**. `dry_run` is ticked by default: the run shows,
   on its page, how many requests the grid needs and their expected and worst-case cost, and sends
   nothing.
3. Run it again with `dry_run` unticked. Leave `max_usd` and `max_calls` empty to use the caps of
   `grid.py`; a value there can only lower them.
4. The results are the artifact **merge-grid-N** at the bottom of the run's page; the main
   tables are also on the page itself.

**How the spending stays under control:**

- Before each request, its worst possible cost (the whole prompt plus the longest answer allowed,
  2048 tokens, thinking included) is reserved against the cap. A request that might not fit is never
  sent, so the cap holds even with 24 requests in flight. Retries count too.
- The cap is also lowered to what is left on the key's own limit, and to what is left of
  `grid.TOTAL_USD` ($25 for every run together) given what the key has spent, both read from
  OpenRouter (free).
- A prompt that does not mention λ is the same request at every λ: it is sent once.
- Models that can answer without thinking are asked to: thinking tokens are paid as answer tokens.
- Every answer is cached as soon as it arrives, and the cache is kept between runs: a run stopped
  by a cap, an error or a timeout continues where it stopped, and nothing is paid twice.
- A block whose answer never came is `not_run`, left out of the metrics rather than counted as wrong.

### Spending $25 in stages

Each stage decides what the next one buys. Answers are cached, so a later stage never pays again
for an answer it already has. `grid.TOTAL_USD` ($25) holds for every run together: before a paid
run, the solver reads what the key has spent so far and lowers the run's cap to what is left.

| Stage | About | What runs | What it decides |
| --- | ---: | --- | --- |
| 0. Pilot (committed) | $2 | 8 cheap models + Sonnet × v2plus, v2plus_lam at λ 0.5 and 2; one block from each of the 172 repositories | Real cost per request, failing models, whether λ in the prompt changes abstention, which combinations beat the best single model |
| 1. Screen | $5 | The best models and combinations, more blocks | The top 3 |
| 2. Deepen | $8 | Top 3 on about 800 new blocks | The finalist and its abstention policy per λ |
| 3. Confirm | $6 | The finalist on about 1 500 blocks never used before | The number to report |
| Reserve | $4 | Reruns, one follow-up | |

Every paid run also scores, for free, the combinations of its models (`cascade.py`): a model
asked only when another abstains, two models that must agree, a third one asked when they don't
(Sonnet, say), and majority votes. They are in `cascade.csv` and at the end of `summary.md`.
The best of hundreds of combinations on the same blocks is flattered: that is what stages 2 and
3 are for.

Stage 0, the pilot (21/12/2026, $2.79): Sonnet 5.5 was the only model above zero at λ = 2
(70 % right, 79 % precision on the blocks it was asked); the cheap models almost never abstained
(precision 18-57 %); telling the model λ changed nothing; the word-merge rule was right 58 % of
the time there (66 % on all usable blocks).

Stage 1 (21/12/2026, $4.79), 847 blocks the pilot did not use: Sonnet 70.2 % correct, 21.5 % wrong,
8.3 % abstained ($5.43 per 1000 blocks); DeepSeek V4.1 Flash 57.3 / 41.4 / 1.3 % ($0.14).

As committed, `grid.py` is stage 2, on the same 847 blocks, so the answers of stage 1 are reused:
DeepSeek thinking (`@think-low`, `@think-high`), with worked examples in the prompt (`v2plus_ex`),
and asked three times (`@s1`, `@s2`, temperature 0.7). `routing.py` then scores DeepSeek first and
Sonnet only where DeepSeek's answer looks unsafe: not exactly one of the sides, or not the same
when asked again. About $2.80 of new requests, cap $4. `model@variant` is defined in
`arch.VARIANTS`; `grid.PAIRS` lists the exact (model, prompt) pairs to run.

## Sans IA

Four rules, tried in this order; `same` and `one_side` compare the versions without indentation,
repeated spaces or blank lines.

| Rule | When | Answer | On by default |
| --- | --- | --- | :---: |
| `same` | both sides made the same change | that change | yes |
| `one_side` | one side left the base as it was | the other side | yes |
| `words` | the sides changed different words | both changes, merged word by word | no (since stage 1) |
| `lines` | the sides changed different lines | both changes, merged line by line | no |

Measured on 17/12/2026 on the 41 358 blocks of the dataset, alone (no model, abstaining on the rest):

| Rules | Blocks resolved | Right when applied | Correct | Net score (λ = 2) |
| --- | ---: | ---: | ---: | ---: |
| `same` | 526 | 96.4 % | | |
| `one_side` | 1 523 | 86.1 % | | |
| `words` (after the two above) | 10 664 | 64.8 % | | |
| `lines` (after the two above) | 6 151 | 61.9 % | | |
| `same` + `one_side` | 2 049 | | 4.4 % | +0.033 |
| + `words` | 12 713 | | 21.1 % | +0.018 |
| + `lines` | 8 200 | | 13.6 % | +0.012 |

`words` is just under the 2 in 3 a rule needs to raise the net score at λ = 2. It is off since
stage 1 (21/12/2026): on the 247 of 847 blocks it could merge, it was right 70 % of the time,
Sonnet 5.5 77 % (13 abstentions), so letting it answer cost 0.022 ± 0.016 points per block at
λ = 0.5 and 0.059 ± 0.033 at λ = 2. It is about 30 000 times faster (0.1 ms against 3.2 s for
Sonnet) and free: worth showing as an instant suggestion that the model's answer then confirms or
replaces, not as the final answer. Earlier, on OpenMDAO (15/12/2026, 42 of 200 blocks), the models
were not more reliable than it; [demo/openmdao/word_merge_cases.md](demo/openmdao/word_merge_cases.md)
reviews each one it got "wrong". Versions over 3 000 words (generated files) skip it: diffing them is too slow.
`SansIA(rules=...)` picks the rules.

## Prompts

`prompt.yaml` holds every prompt. A prompt is one text (a user message) or a `system` + `user`
pair; `answer: lines` means the model returns only the lines that replace the conflict (or
`ABSTAIN`), and `arch.py` puts the context back before scoring. Placeholders: `{snippet}`,
`{file}`, `{lam}`, `{points}`. To try a new prompt, add it there and put its name in `PROMPTS`.

| Name | What it is |
| --- | --- |
| `baseline` | The prompt the dataset was built with (default) |
| `cost_aware` | Baseline + the score rule (+1, −λ, 0), so the model can decide when to abstain |
| `short` | The shortest instruction that still gives a readable answer |
| `v2` | System message explaining diff3 and when to abstain ("a mistake costs twice as much"); the model explains, then gives the snippet |
| `v2plus` | As v2, but the model returns only the replacement lines, or `ABSTAIN`: about 10× shorter answers. Best precision on OpenMDAO |
| `v2plus_ex` | v2plus + five worked examples, two of them abstentions |
| `v2_lam`, `v2plus_lam` | As v2 / v2plus, with the cost of a mistake in numbers (λ) |

## How answers are judged

The answer must be the whole snippet in one code block, either resolved or unchanged (abstaining).

| Category | Meaning |
| --- | --- |
| `text_identical` | Exactly what the developer committed |
| `normalized_identical` | Same code, differs only in comments or spacing |
| `ast_identical` | Same Python syntax tree (e.g. extra parentheses) |
| `conflict_kept` | Abstention: the conflict returned unchanged |
| `different` | Valid answer, but not the developer's resolution |
| `invalid` | No single code block, context changed, invalid Python or markers left |

The first three count as **correct**, the last two as **wrong**.
**Net score** = (correct − λ × wrong) / total. **Precision** = correct / (correct + wrong).

## Choices

- **λ = 2** by default, decided on 22/11/2026.
- **Temperature 0**: one deterministic answer per conflict.
- **Syntax check with `ast.parse`, not `compile()`**: `compile()` refuses a bare `return` in a fragment
  cut out of a function. The check applies only when the reference parses on its own.
- **Code block**: the answer is read from the first to the last fence line, so code containing ```
  is handled. A `<think>` section before the answer is ignored.
- **The key** is read from `Front B\.env` only when a model is first called, is sent to
  `openrouter.ai` over https only (redirects are refused), and is never printed or written anywhere.

## Not included yet

Word-level pre-merge without AI, search for similar past conflicts, a command to resolve the
conflicts of a real repository.
