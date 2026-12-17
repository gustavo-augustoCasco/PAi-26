# Dataset B: Python merge conflicts mined from public repositories

**41 358 usable conflict blocks from 293 public GitHub repositories**, mined on 14–15/12/2026.
Each block has what a model reads (base, left, right and surrounding context) and the
resolution the developer actually committed, which is what a model's answer is compared with.

Every block here is usable: its reference resolution was found in the merge commit and passed the
checks below. Nothing needs to be skipped when evaluating.

## At a glance

Drawn by `code/plot_dataset.py`.

| | |
| --- | --- |
| ![Blocks per repository](figures/1_blocks_per_repo.png) | ![How the developer resolved the conflict](figures/2_resolution_kind.png) |
| ![Resolution by kind of file](figures/3_kind_by_file_type.png) | ![Year of the merge](figures/4_merge_year.png) |
| ![Prompt size](figures/5_prompt_size.png) | ![Where the merge happened](figures/6_default_branch.png) |

![Estimated cost of one evaluation](figures/7_cost_estimate.png)

The cost figure (`code/plot_cost.py`) uses OpenRouter's prices of the day it is run.

- **Prompts: 47 964 844 tokens**, the sum of `n_tokens` over the 41 358 blocks. Each prompt is
  the instruction (102 tokens) plus the snippet (context + conflict with its markers).
- **Answers: about 43 746 328 tokens.** The model is asked to send back the whole snippet, so an
  answer is the prompt minus the instruction: 47 964 844 − 41 358 × 102 = 43 746 328. This is an
  upper value: a resolved snippet loses the markers and usually one side, so it is shorter; an
  abstention (conflict returned unchanged) is exactly this length.
- **Cost per model** = prompt tokens × input price + answer tokens × output price.

It assumes the model sends back the snippet only: reasoning ("thinking") tokens are not counted and can multiply the cost of the answers several times. Start with a small `SAMPLE` in MergeSolver's `grid.py`.

## Files

| File | Content |
| --- | --- |
| `blocks_01.jsonl` … `blocks_15.jsonl` | The blocks, one JSON object per line, grouped by repository (alphabetical, a repository never split across files). Under 20 MB each |
| `index.csv` | One row per block: `id`, `repo`, `file` (which shard), `line` (line number in that shard), `resolution_kind`, `file_type`, `on_default_branch`, `merge_date`, `n_tokens` |
| `repos.csv` | One row per repository: URL, licence, number of blocks, how many on the default branch, mix of resolution kinds, shard, blocks extracted, merges examined, why mining stopped, commit analysed |
| `code/` | The code that built this folder (see below) |

`index.csv` and `repos.csv` are for per-repository work: pick blocks, count them, or join them to
evaluation results (MergeSolver's `solver.py` writes a `results.csv` with the same `id` and `repo`).

Why plain JSONL: Git compresses every file itself, so gzip saves nothing in the repository; plain
text keeps diffs readable and GitHub can show it. Shards stay well under GitHub's 50 MB warning and
100 MB limit.

## How it was built

| | Blocks |
| --- | ---: |
| Conflict blocks extracted from 294 repositories | 74 517 |
| Reference resolution not found (context missing or ambiguous in the merge commit, file deleted) | −13 255 |
| Developer committed conflict markers | −964 |
| Developer's resolution is not valid Python while a side was | −156 |
| Contains a credential (token, private key) | −17 |
| Exact duplicate of another block (same snippet and resolution) | −1 296 |
| Over the cap of 200 per repository (the oldest are dropped) | −17 471 |
| **In this folder** | **41 358** |

164 repositories reach the cap; 61 have fewer than 50 blocks because their history has few
conflicts. About 20 % of blocks are on the default branch (8 295).
Resolution kinds: `other` 14 948, `left` 11 890, `right` 10 722, `both` 3 729, `base` 69.

To rebuild (Git ≥ 2.38, Python ≥ 3.9, no other package; several hours and a few GB of disk):

```
cd "Front B/dataset/code"
python mine_many.py candidates.txt --shards shards --workdir clones --jobs 5 --max-merges 10000 --max-blocks-per-repo 0 --max-located-per-repo 300 --clone-timeout 1800 --pr-timeout 600 --mine-seconds 1200
python build_usable.py --shards shards --out .. --cap 200
```

| Script | Role |
| --- | --- |
| `mine_many.py` | Clones each repository (with pull-request branches), runs `extract_conflicts.py`, deletes the clone. Can be stopped and restarted: finished repositories are skipped |
| `extract_conflicts.py` | Replays every two-parent merge with `git merge-tree` (diff3), cuts each conflict with up to 20 lines of context, finds the developer's resolution. `current` mode extracts the conflicts of a merge in progress |
| `plot_dataset.py` | Draws the six figures in `figures/` from `index.csv` and `repos.csv` (needs `matplotlib`); `--repos` for a subset |
| `plot_cost.py` | Draws `figures/7_cost_estimate.png`: cost of one full evaluation per model, with live OpenRouter prices (`--models`, `--sample`) |
| `build_usable.py` | Keeps the usable blocks, applies the cap, writes the shards, `index.csv` and `repos.csv` |
| `consolidate.py` | Former step, from when a model was to be trained (train/validation split, 30-block cap); kept for reference |
| `candidates.txt` | Original candidate list. The 2026-12 run used the 294 repositories with an accepted licence from the first collection |

`mine_many.py` re-detects the licence of each repository; `build_usable.py` keeps a repository only
if every licence file found is MIT, BSD-2-Clause, BSD-3-Clause or Apache-2.0.

## Fields

| Field | Meaning |
| --- | --- |
| `id` | `repository:merge(12 chars):file:block number` |
| `context_before`, `left`, `base`, `right`, `context_after` | The conflict in diff3 form and up to 20 lines of context on each side, **as lists of lines** (`[]` is no line, `[""]` one empty line) |
| `resolution` | What the developer committed in place of the conflict, as a list of lines |
| `resolution_kind` | `left`, `right`, `base`, `both` (one side after the other) or `other` (combined or rewritten) |
| `repo`, `repo_url`, `license` | Origin repository and its detected licence |
| `merge_sha`, `merge_url`, `merge_date`, `parent_left`, `parent_right`, `merge_bases` | The merge commit replayed |
| `file`, `file_type`, `block_index`, `start_line` | Where the block is (`file_type`: production, tests or metadata) |
| `on_default_branch` | Whether the merge is in the history of the default branch |
| `n_tokens`, `token_counter` | Estimated prompt length (regular expression, not a real tokenizer) |

To check a block by hand: clone `repo_url`, then
`git -c merge.conflictStyle=diff3 merge-tree --write-tree <parent_left> <parent_right>`.

## Reading it in Python

```python
import csv, glob, json
blocks = [json.loads(line)
          for path in sorted(glob.glob("blocks_*.jsonl"))
          for line in open(path, encoding="utf-8")]
assert len(blocks) == 41358

repos = {r["repo"]: int(r["blocks"]) for r in csv.DictReader(open("repos.csv", encoding="utf-8"))}
```

Or through MergeSolver: `load_blocks(repos=["scipy/scipy"])` in `data.py`.

## Licences

Every block comes from a repository whose licence files are all MIT, BSD-2-Clause, BSD-3-Clause or
Apache-2.0, as detected from the files at the repository root (a heuristic, to check before any
wider distribution). Each block keeps its `repo_url` and `license`: the code in it remains under
that licence and belongs to its authors.

## Known limits

- **About 80 % of blocks come from merges outside the default branch**, mostly pull-request
  branches where the author merged the main branch in. Their resolution is less certain: the pull
  request may have been abandoned or reworked. `index.csv` has `on_default_branch` to pick the most reliable set.
- **Near-duplicates**: the same conflict can appear in several merges of one repository with a
  different context.
- **Bias towards recent merges**: history was walked from newest to oldest, and the cap keeps the newest.
