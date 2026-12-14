"""Dataset of conflict blocks.

Reads the JSONL files of Front B/dataset (plain or .gz, one block per line,
as written by extract_conflicts.py / consolidate.py) and turns each usable
line into an Example.
"""
from __future__ import annotations

import glob
import gzip
import json
import random
from dataclasses import dataclass, field

MARK_START, MARK_BASE, MARK_SEP, MARK_END = "<<<<<<< left", "||||||| base", "=======", ">>>>>>> right"

# Same instruction as in extract_conflicts.py; only used when a record has no "prompt".
PROMPT_INSTRUCTION = (
    "You are a merge conflict resolution expert. Below is a code snippet with "
    "surrounding context that contains a merge conflict. Return the entire "
    "snippet, including all context, in a single Markdown code block. Do not "
    "modify the context and keep the spacing exactly as provided. Think about "
    "the intent of both sides of the merge. If you are unsure how to resolve "
    "the conflict, or if the intent is ambiguous, return the snippet "
    "unchanged, with the conflict.\n\nHere is the code snippet:"
)


def _lines(text: str | None) -> list[str]:
    return text.split("\n") if text else []


@dataclass
class Example:
    """One conflict block: what the model reads, and (when known) the answer."""

    id: str
    prompt: str                 # instruction + snippet in a code block
    snippet: str                # context + conflict with diff3 markers
    before: list[str]           # context lines above the conflict
    left: list[str]
    base: list[str]
    right: list[str]
    after: list[str]            # context lines below the conflict
    resolution: list[str] | None = None   # developer's resolution; None at inference
    repo: str = ""
    source: str = ""
    resolution_kind: str | None = None
    meta: dict = field(default_factory=dict)

    @property
    def reference(self) -> str | None:
        """The snippet as the developer committed it (context + resolution)."""
        if self.resolution is None:
            return None
        return "\n".join(self.before + self.resolution + self.after)

    def with_side(self, side: str) -> str:
        """The snippet with one side ("left", "base" or "right") taken as is."""
        return "\n".join(self.before + getattr(self, side) + self.after)

    @classmethod
    def from_record(cls, rec: dict) -> "Example":
        if rec.get("snippet"):
            # The snippet is the reference for context and sides: joined fields
            # cannot tell "no line" from "one empty line".
            lines = rec["snippet"].split("\n")
            i0 = lines.index(MARK_START)
            ib = lines.index(MARK_BASE, i0 + 1)
            isep = lines.index(MARK_SEP, ib + 1)
            iend = lines.index(MARK_END, isep + 1)
            before, left, base = lines[:i0], lines[i0 + 1:ib], lines[ib + 1:isep]
            right, after = lines[isep + 1:iend], lines[iend + 1:]
            snippet = rec["snippet"]
        else:
            before, after = _lines(rec.get("context_before")), _lines(rec.get("context_after"))
            left, base, right = _lines(rec.get("left")), _lines(rec.get("base")), _lines(rec.get("right"))
            snippet = "\n".join(before + [MARK_START] + left + [MARK_BASE] + base
                                + [MARK_SEP] + right + [MARK_END] + after)
        resolution = rec.get("resolution")
        return cls(
            id=str(rec.get("id", "")),
            prompt=rec.get("prompt") or f"{PROMPT_INSTRUCTION}\n```python\n{snippet}\n```",
            snippet=snippet,
            before=before, left=left, base=base, right=right, after=after,
            resolution=None if resolution is None else _lines(resolution),
            repo=rec.get("repo", ""),
            source=rec.get("source", ""),
            resolution_kind=rec.get("resolution_kind"),
            meta={k: rec[k] for k in ("merge_url", "file", "partition", "on_default_branch") if k in rec},
        )


# Blocks that can never be scored: the developer's resolution is missing or unreliable,
# or the block repeats another one. Every other block of the dataset is used.
UNUSABLE_REASONS = (
    "markers_left_in_resolution",    # the developer committed the conflict markers
    "reference_not_valid_python",    # the committed resolution does not parse
    "duplicate", "duplicate_across_repos",
    "repo_licence_not_accepted",     # not in Front B/dataset anyway
)


def usable(rec: dict) -> bool:
    """True when the block has a reference resolution a model's answer can be scored against."""
    return rec.get("resolution") is not None and rec.get("reject_reason") not in UNUSABLE_REASONS


class ConflictDataset:
    """Blocks read from one or several JSONL files.

        data = ConflictDataset("../dataset/blocks_*.jsonl")           # every usable block
        old  = ConflictDataset("../dataset/blocks_*.jsonl", original_subset=True)  # the 7 221

    original_subset keeps only the blocks that passed every filter of the first
    extraction (status "pending"), several of which were only needed when the plan
    was to train a model (prompt under 512 tokens, at most 30 blocks per repository...).
    """

    def __init__(self, pattern: str, partition: str | None = None, limit: int | None = None,
                 default_branch_only: bool = False, original_subset: bool = False):
        paths = sorted(glob.glob(pattern))
        if not paths:
            raise FileNotFoundError(f"no file matches {pattern!r}")
        self.examples: list[Example] = []
        self.skipped = 0     # blocks without a usable reference
        for path in paths:
            opener = gzip.open if path.endswith(".gz") else open
            with opener(path, "rt", encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    rec = json.loads(line)
                    if not usable(rec):
                        self.skipped += 1
                        continue
                    if original_subset and rec.get("status", "pending") != "pending":
                        continue
                    if partition and rec.get("partition") != partition:
                        continue
                    if default_branch_only and not rec.get("on_default_branch"):
                        continue
                    self.examples.append(Example.from_record(rec))
                    if limit and len(self.examples) >= limit:
                        return

    def __len__(self) -> int:
        return len(self.examples)

    def __getitem__(self, index):
        return self.examples[index]

    def sample(self, n: int, seed: int = 0) -> list[Example]:
        """A fixed random subset, e.g. for a quick, cheap evaluation."""
        if n >= len(self.examples):
            return list(self.examples)
        return random.Random(seed).sample(self.examples, n)
