"""Conflict blocks of Front B/dataset: one Example per line of the JSONL shards."""
from __future__ import annotations

import csv
import json
import random
from dataclasses import dataclass
from pathlib import Path

DATASET = Path(__file__).resolve().parents[1] / "dataset"
MARK_START, MARK_BASE, MARK_SEP, MARK_END = "<<<<<<< left", "||||||| base", "=======", ">>>>>>> right"


@dataclass
class Example:
    """One conflict block: its context, the three versions, and the developer's resolution."""

    id: str
    repo: str
    before: list[str]                     # context lines above the conflict
    left: list[str]
    base: list[str]
    right: list[str]
    after: list[str]                      # context lines below the conflict
    resolution: list[str] | None = None   # None when unknown (a conflict to resolve for real)
    resolution_kind: str | None = None
    file: str = ""                        # path of the file in its repository

    @property
    def snippet(self) -> str:
        """Context + conflict with diff3 markers: what a prompt shows."""
        return "\n".join(self.before + [MARK_START] + self.left + [MARK_BASE] + self.base
                         + [MARK_SEP] + self.right + [MARK_END] + self.after)

    @property
    def reference(self) -> str | None:
        """The snippet as the developer committed it."""
        return None if self.resolution is None else self.resolved(self.resolution)

    def resolved(self, lines: list[str]) -> str:
        """The snippet with `lines` in place of the conflict."""
        return "\n".join(self.before + lines + self.after)

    @classmethod
    def from_record(cls, rec: dict) -> "Example":
        return cls(id=rec["id"], repo=rec.get("repo", ""),
                   before=list(rec["context_before"]), left=list(rec["left"]), base=list(rec["base"]),
                   right=list(rec["right"]), after=list(rec["context_after"]),
                   resolution=rec.get("resolution"), resolution_kind=rec.get("resolution_kind"),
                   file=rec.get("file", ""))

    @classmethod
    def from_snippet(cls, id: str, snippet: str, file: str = "", repo: str = "") -> "Example":
        """A conflict to resolve for real: context + one conflict with diff3 markers, no resolution."""
        lines = snippet.split("\n")
        i0 = lines.index(MARK_START)
        ib = lines.index(MARK_BASE, i0 + 1)
        isep = lines.index(MARK_SEP, ib + 1)
        iend = lines.index(MARK_END, isep + 1)
        return cls(id=id, repo=repo, before=lines[:i0], left=lines[i0 + 1:ib], base=lines[ib + 1:isep],
                   right=lines[isep + 1:iend], after=lines[iend + 1:], file=file)


def repo_names(dataset: Path = DATASET) -> list[str]:
    with open(dataset / "repos.csv", encoding="utf-8", newline="") as f:
        return [row["repo"] for row in csv.DictReader(f) if row["file"]]


def load_blocks(repos="all", blocks="all", sample: int | None = None, seed: int = 0,
                dataset: Path = DATASET, *, per_repo: int | None = None,
                default_branch_only: bool = False, max_tokens: int | None = None,
                exclude=()) -> list[Example]:
    """Blocks of the dataset.

    repos:    "all" or a list of repository names (as in repos.csv)
    blocks:   "all" or a list of block ids (as in index.csv)
    sample:   keep a fixed random subset of this size (same seed, same blocks)
    per_repo: keep a fixed random subset of this size in each repository
    default_branch_only: only merges on the default branch (the most reliable resolutions)
    max_tokens: only blocks whose prompt is at most this long (n_tokens in index.csv)
    exclude:  block ids to leave out before sampling (blocks an earlier stage already used)
    """
    wanted_repos = None if repos == "all" else set(repos)
    wanted_ids = None if blocks == "all" else set(blocks)
    with open(dataset / "repos.csv", encoding="utf-8", newline="") as f:
        shard_of = {row["repo"]: row["file"] for row in csv.DictReader(f) if row["file"]}   # repos with blocks
    needed = wanted_repos
    if wanted_ids is not None:       # an id starts with its repository
        of_ids = {i.split(":", 1)[0] for i in wanted_ids}
        needed = of_ids if needed is None else needed & of_ids
    unknown = sorted((needed or set()) - set(shard_of))
    if unknown:
        raise ValueError(f"not in the dataset: {', '.join(unknown)} (names are in dataset/repos.csv)")
    shards = sorted(set(shard_of.values()) if needed is None else {shard_of[r] for r in needed})

    examples = []
    for shard in shards:
        with open(dataset / shard, encoding="utf-8") as f:
            for line in f:
                rec = json.loads(line)
                if needed is not None and rec["repo"] not in needed:
                    continue
                if wanted_ids is not None and rec["id"] not in wanted_ids:
                    continue
                if default_branch_only and not rec.get("on_default_branch"):
                    continue
                if max_tokens is not None and rec.get("n_tokens", 0) > max_tokens:
                    continue
                examples.append(Example.from_record(rec))
    if wanted_ids is not None:
        missing = sorted(wanted_ids - {ex.id for ex in examples})
        if missing:
            raise ValueError(f"block ids not found: {', '.join(missing)} (ids are in dataset/index.csv)")
    if exclude:
        exclude = set(exclude)
        examples = [ex for ex in examples if ex.id not in exclude]
    if per_repo is not None:
        by_repo: dict[str, list[Example]] = {}
        for ex in examples:
            by_repo.setdefault(ex.repo, []).append(ex)
        examples = [ex for repo in sorted(by_repo)
                    for ex in random.Random(f"{seed}:{repo}").sample(by_repo[repo], min(per_repo, len(by_repo[repo])))]
    if sample is not None and sample < len(examples):
        examples = random.Random(seed).sample(examples, sample)
    return examples
