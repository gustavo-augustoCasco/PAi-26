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
| `solver.py` | Runs the grid, scores, writes the results |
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

## Sans IA

Four rules, tried in this order; `same` and `one_side` compare the versions without indentation,
repeated spaces or blank lines.

| Rule | When | Answer | On by default |
| --- | --- | --- | :---: |
| `same` | both sides made the same change | that change | yes |
| `one_side` | one side left the base as it was | the other side | yes |
| `words` | the sides changed different words | both changes, merged word by word | yes |
| `lines` | the sides changed different lines | both changes, merged line by line | no |

Measured on 17/12/2026 on the 41 358 blocks of the dataset, alone (no model, abstaining on the rest):

| Rules | Blocks resolved | Right when applied | Correct | Net score (λ = 2) |
| --- | ---: | ---: | ---: | ---: |
| `same` | 526 | 96.4 % | | |
| `one_side` | 1 523 | 86.1 % | | |
| `words` (after the two above) | 10 664 | 64.8 % | | |
| `lines` (after the two above) | 6 151 | 61.9 % | | |
| `same` + `one_side` | 2 049 | | 4.4 % | +0.033 |
| + `words` (default) | 12 713 | | 21.1 % | +0.018 |
| + `lines` | 8 200 | | 13.6 % | +0.012 |

`words` is just under the 2 in 3 a rule needs to raise the net score at λ = 2, but in a run the
blocks it skips go to a model, which is not more reliable on them (OpenMDAO, 15/12/2026: 42 of
200 blocks; [demo/openmdao/word_merge_cases.md](demo/openmdao/word_merge_cases.md) reviews each
one it got "wrong"). Versions over 3 000 words (generated files) skip it: diffing them is too slow.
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
