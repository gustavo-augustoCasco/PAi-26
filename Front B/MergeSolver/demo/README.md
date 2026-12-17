# Demonstration on OpenMDAO/OpenMDAO

A proof of concept of the whole pipeline on one repository, not a measure of quality:
200 conflict blocks of [OpenMDAO](https://github.com/OpenMDAO/OpenMDAO) (Apache-2.0, public),
3 Claude models, 3 prompts (baseline, v2, v2+), and the cost of a mistake λ = 2, 1.5, 1.
Every configuration tested is listed in [`experiments/grid.csv`](../experiments/grid.csv),
its scores in [`experiments/results.csv`](../experiments/results.csv).

Every document below also exists as a PDF next to it.

**Pipeline**, for each conflict block:

1. **Word-level merge, no AI** (now the `words` rule of `SansIA` in `arch.py`): if the two
   branches changed different words, apply both changes. Solves 42 of the 200 blocks.
2. **Model** (OpenRouter) for the other 158: it returns the snippet resolved, or unchanged
   when unsure (abstention, left to a human).
3. **Automatic checks and comparison** with what the developer committed (`scoring.py`).

## Files

| File | What it shows |
| --- | --- |
| [openmdao/results.md](openmdao/results.md) | **Start here**: one table of every method's numbers, then every figure, then the λ grid |
| [openmdao/walkthrough.md](openmdao/walkthrough.md) | One conflict followed step by step: the conflict, what the model receives, its explanation and answer, the checks, the verdict |
| [openmdao/examples.md](openmdao/examples.md) | More blocks, grouped by outcome, with each model's answer |
| [openmdao/word_merge_cases.md](openmdao/word_merge_cases.md) | Every block the word-level merge got "wrong", with a verdict on each, and 5 it got right |
| `openmdao/1_outcomes_<prompt>.png` | How each of the 200 blocks was settled, per model (prompts baseline, v2, v2+) |
| `openmdao/2_net_score.png` | Net score (right − 2 × wrong) / 200 |
| `openmdao/3_by_kind.png` | Share right by what the developer did (kept left, right, both, other) |
| `openmdao/4_cost.png` | What each run cost |
| `openmdao/5_lambda.png` | Right / abstained / wrong when the prompt says a mistake costs λ = 2, 1.5 or 1 points |

## Reproduce

These results were produced on 15/12/2026 with the former `merge_resolver` package and its
`experiments/run_grid.py`, `demo/openmdao_report.py`, `demo/word_merge_cases.py` and
`demo/make_pdf.py` (in the Git history of the `Casco` branch, commit `3891136`). They are kept
here as a record.

The same configurations run with the current code: put them in `grid.py` and run `solver.py`
(about $47 for the whole grid, almost all of it Opus and Sonnet):

```python
NAME = "openmdao"
MODELS = ["anthropic/claude-haiku-5.5", "anthropic/claude-sonnet-5.5", "anthropic/claude-opus-5.5"]
PROMPTS = ["baseline", "v2", "v2plus", "v2_lam", "v2plus_lam"]
LAMBDAS = [2.0, 1.5, 1.0]
SANS_IA = [True]
REPOS = ["OpenMDAO/OpenMDAO"]
```

Two differences with the 15/12 runs: Sans IA also applies its `same` and `one_side` rules ignoring
spacing (the word-level merge alone compared exact text), and the λ of the prompt follows the λ
of the score (in the 15/12 grid, `baseline`, `v2` and `v2plus` were scored at several λ but always
said "twice as much").
