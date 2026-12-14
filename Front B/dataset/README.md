# Dataset B: Python merge conflicts mined from public repositories

**31 791 conflict blocks from 295 public GitHub repositories**, collected on 22/11/2026.
Each block has what a model reads (base, left, right and surrounding context) and the
resolution the developer actually committed, which is what a model's answer is compared with.

This is every block extracted during the collection (32 378), minus the 577 blocks from
repositories whose licence is unknown, missing or copyleft only (AGPL, LGPL), and 10 blocks that
contain a credential (an access token, private keys in test files): those are not redistributed here.
The earlier 7 221-block version applied extra filters that were only needed for training a model
(prompt under 512 tokens, at most 30 blocks per repository, at most 20 lines per side...); the
project now uses hosted models through OpenRouter, so those filters are dropped.

## Files

| File | Content |
| --- | --- |
| `blocks_01.jsonl` … `blocks_10.jsonl` | The blocks, one JSON object per line, grouped by repository (alphabetical). About 20 MB each |
| `SHARDS.txt` | Blocks, size and first/last repository of each shard |
| `repos.csv` | The 301 repositories mined (including the ones excluded for their licence): URL, detected licence, commit analysed, counters |
| `manifest_collection.json` | Counters of the original collection (for the 7 221-block version) |

Why plain JSONL: Git compresses every file itself, so gzip saves nothing in the repository; plain
text keeps diffs readable and GitHub can show it. Shards stay well under GitHub's 50 MB warning and
100 MB limit.

## Usable blocks

MergeSolver (`merge_resolver.evaluate`) reads every shard by default and skips the blocks it
cannot score:

| | Blocks |
| --- | ---: |
| In this folder | 31 791 |
| No reference resolution (context not found or ambiguous in the merge commit, file missing) | −5 161 |
| Reference unreliable (conflict markers committed, invalid Python) | −230 |
| Exact duplicates of another block | −114 |
| **Usable for evaluation** | **26 249** |

`--original-subset` restricts to the 7 221 blocks of the earlier version; `--default-branch-only`
to merges on the default branch, whose resolutions are the most reliable.

## Fields

| Field | Meaning |
| --- | --- |
| `id` | `repository:merge(12 chars):file:block number` |
| `context_before`, `left`, `base`, `right`, `context_after` | The conflict in diff3 form and up to 20 lines of context on each side |
| `resolution` | What the developer committed in place of the conflict (`null` when it could not be located) |
| `resolution_kind` | `left`, `right`, `base`, `both` (one side after the other) or `other` (combined or rewritten) |
| `repo`, `repo_url`, `license` | Origin repository and its detected licence |
| `merge_sha`, `merge_url`, `merge_date`, `parent_left`, `parent_right`, `merge_bases` | The merge commit replayed |
| `file`, `file_type`, `block_index`, `start_line` | Where the block is (`file_type`: production, tests or metadata) |
| `on_default_branch` | Whether the merge is in the history of the default branch |
| `status`, `reject_reason` | `pending` for the 7 221 blocks of the earlier version; otherwise `rejected` and the filter that removed it |
| `n_tokens`, `token_counter` | Estimated prompt length (regular expression, not a real tokenizer) |
| `partition` | Train/validation split of the earlier version (`null` for the other blocks); no longer used |
| `analyzed_version`, `collected_at` | Repository commit and time of the collection |

To check a block by hand: clone `repo_url`, then
`git -c merge.conflictStyle=diff3 merge-tree --write-tree <parent_left> <parent_right>`.

## Reading it in Python

```python
import glob, json
blocks = [json.loads(line)
          for path in sorted(glob.glob("blocks_*.jsonl"))
          for line in open(path, encoding="utf-8")]
assert len(blocks) == 31791
```

## Licences

Every block comes from a repository under MIT, BSD-2-Clause, BSD-3-Clause or Apache-2.0, or
offering one of them as a choice (e.g. `AGPL OR Apache-2.0`, used here under Apache-2.0), as detected from the licence files at the repository root (a heuristic, to
check before any wider distribution). Each block keeps its `repo_url` and `license`: the code in it
remains under that licence and belongs to its authors.

## Known limits

- **About 83 % of the usable blocks come from merges outside the default branch** (4 559 are on it), mostly pull-request
  branches where the author merged the main branch in. Their resolution is less certain: the pull
  request may have been abandoned or reworked. Use `--default-branch-only` for the most reliable set.
- **Near-duplicates**: the same conflict can appear in several merges of one repository with a
  different context.
- **Bias towards recent merges**: history was walked from newest to oldest.
- Collection details and the extraction code are in the Drive folder *Dataset B - dépôts publics*.
