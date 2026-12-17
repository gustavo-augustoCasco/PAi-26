"""Decide which front handles the repository, from its Git state alone."""
from dataclasses import dataclass, field

from . import git


@dataclass
class Route:
    front: str                    # "B" (merge conflicts), "A" (impact analysis), or "" (nothing to do)
    kind: str                     # "merge", "impact", "staged_needed", "clean"
    reason: str
    files: list[str] = field(default_factory=list)


def decide(root) -> Route:
    if not git.has_head(root):
        raise git.GitError("The repository needs a first commit (HEAD).")
    unmerged = git.unmerged_files(root)
    if unmerged:
        marked = [f for f in unmerged if git.has_markers(root, f)]
        if marked:
            return Route("B", "merge", f"merge conflicts in {len(marked)} file(s)", marked)
        return Route("", "staged_needed",
                     "the conflicted files no longer contain conflict markers, but Git still lists them "
                     "as conflicted: review them, run `git add` on them, then run this again for the "
                     "impact analysis", unmerged)
    changed = git.changed_files(root)
    if changed:
        return Route("A", "impact", f"uncommitted changes in {len(changed)} file(s)", changed)
    return Route("", "clean", "no merge conflicts and no uncommitted changes: nothing to analyze")
