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

Three rules, comparing the versions without indentation, repeated spaces or blank lines.
Measured on 17/12/2026 on the 41 358 blocks:

| Rule | When | Answer | Blocks | Correct |
| --- | --- | --- | ---: | ---: |
| `same` | both sides made the same change | that change | 526 | 96.4 % |
| `one_side` | one side left the base as it was | the other side | 1 523 | 86.1 % |
| `merge` | the sides changed different lines | both changes | 6 151 | 61.9 % |

`same` and `one_side` are on: together they resolve 5 % of the blocks for free, with a net score of
+0.033 (abstaining everywhere scores 0). `merge` is off: with λ = 2 a rule must be right more than
2 times out of 3 to help, and it is not. `SansIA(rules=SansIA.RULES)` turns it on.

For comparison, always keeping the left side is correct on 32.8 % of the blocks but scores −1.02
(measured on 15/12/2026).

## Prompts

`prompt.yaml` holds every prompt; `{snippet}` is replaced by the conflict with its context and
`{lam}` by λ. To try a new prompt, add it there and put its name in `PROMPTS`.

| Name | What it is |
| --- | --- |
| `baseline` | The prompt the dataset was built with (default) |
| `cost_aware` | Baseline + the score rule (+1, −λ, 0), so the model can decide when to abstain |
| `short` | The shortest instruction that still gives a readable answer |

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
