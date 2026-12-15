# Demonstration on OpenMDAO/OpenMDAO

A proof of concept of the whole pipeline on one repository, not a measure of quality:
200 conflict blocks of [OpenMDAO](https://github.com/OpenMDAO/OpenMDAO) (Apache-2.0, public),
3 Claude models, 3 prompts (baseline, v2, v2+), and the cost of a mistake λ = 2, 1.5, 1.
Every configuration tested is listed in [`experiments/grid.csv`](../experiments/grid.csv),
its scores in [`experiments/results.csv`](../experiments/results.csv).

Every document below also exists as a PDF next to it (`python demo/make_pdf.py`).

**Pipeline**, for each conflict block:

1. **Word-level merge, no AI** (`merge_resolver/wordmerge.py`): if the two branches changed
   different words, apply both changes. Solves 42 of the 200 blocks.
2. **Model** (OpenRouter) for the other 158: it returns the snippet resolved, or unchanged
   when unsure (abstention, left to a human).
3. **Automatic checks and comparison** with what the developer committed (`merge_resolver/scoring.py`).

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

From `Front B/MergeSolver`, with a key in `Front B/.env`. Every model run of the grid (about $47 in
total on 15/12/2026, almost all of it Opus and Sonnet; `--dry-run` first lists what would be sent):

```powershell
python experiments/run_grid.py --jobs 6
```

The strategies without AI (free):

```powershell
foreach ($s in "left", "right", "both", "abstain") { python -m merge_resolver.evaluate --model baseline:$s --repos OpenMDAO/OpenMDAO --out runs/openmdao/baseline_$s.json }
python -m merge_resolver.evaluate --model baseline:abstain --word-merge --repos OpenMDAO/OpenMDAO --out runs/openmdao/wordmerge_only.json
```

Then the figures and documents:

```powershell
python demo/openmdao_report.py
python demo/word_merge_cases.py
python demo/make_pdf.py
```

The answers are cached: running again costs nothing.
