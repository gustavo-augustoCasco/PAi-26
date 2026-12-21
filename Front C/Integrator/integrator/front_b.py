"""Route B: propose resolutions for the merge conflicts of a repository with Front B (MergeSolver).

For each conflicted Python file, the three versions Git keeps (ancestor, ours, theirs) are merged
in memory in diff3 form, the form Front B was built and measured on. Each conflict then goes
through the best configuration of Front B's experiments:

  1. Sans IA (arch.SansIA, default rules): same change on both sides, one side unchanged, or
     changes to different words merged word by word. Free.
  2. otherwise the model, with prompt v2+: it returns only the lines that replace the conflict,
     or ABSTAIN when unsure. An abstention leaves the conflict for the developer.

Nothing is written unless `apply` is set; even then nothing is staged or committed.
"""
from __future__ import annotations

import ast
from dataclasses import dataclass, field
from pathlib import Path

from . import git
from .paths import FRONT_B, use

CONTEXT = 20          # lines of context on each side, as in Front B/dataset
PROMPT = "v2plus"
MARKS = ("<<<<<<< left", "||||||| base", "=======", ">>>>>>> right")


@dataclass
class Block:
    number: int                          # 1-based, within its file
    left: list[str]
    base: list[str]
    right: list[str]
    solved_by: str | None = None         # "sans-ia", "model", or None (left to the developer)
    resolution: list[str] | None = None
    note: str = ""                       # model's explanation, or why it was not resolved
    cost: float = 0.0


@dataclass
class FileResult:
    path: str
    blocks: list[Block] = field(default_factory=list)
    skipped: str = ""                    # why the file was not handled at all
    merged_text: str | None = None       # the file with the resolved conflicts replaced
    parses: bool | None = None           # does the fully resolved file parse as Python?
    written: bool = False

    @property
    def resolved(self) -> int:
        return sum(b.resolution is not None for b in self.blocks)


def split(text: str):
    """The lines of a diff3 text and the (start, base, separator, end) indexes of each conflict."""
    lines = text.split("\n")
    spans, i = [], 0
    while i < len(lines):
        if lines[i] == MARKS[0]:
            try:
                ib = lines.index(MARKS[1], i + 1)
                isep = lines.index(MARKS[2], ib + 1)
                iend = lines.index(MARKS[3], isep + 1)
            except ValueError:
                break
            spans.append((i, ib, isep, iend))
            i = iend
        i += 1
    return lines, spans


def _example(path: str, number: int, lines, spans, k):
    """Front B's Example for conflict k, with up to CONTEXT lines that belong to no other conflict."""
    from data import Example
    i0, _, _, iend = spans[k]
    lo = max(spans[k - 1][3] + 1 if k else 0, i0 - CONTEXT)
    hi = min(spans[k + 1][0] if k + 1 < len(spans) else len(lines), iend + 1 + CONTEXT)
    return Example.from_snippet(f"{path}#{number}", "\n".join(lines[lo:hi]), file=path)


def read_answer(text: str):
    """(resolution lines or None, explanation) from a v2+ answer."""
    from arch import ABSTAIN
    from scoring import code_block, strip_reasoning
    text = strip_reasoning(text)
    explanation = text.split("```")[0].strip()
    block = code_block(text)
    if block is None:
        if text.strip().strip("`").strip() == ABSTAIN:
            return None, "the model abstained (not confident)"
        return None, "the model's answer had no code block"
    if block.strip() == ABSTAIN:
        return None, explanation or "the model abstained (not confident)"
    resolution = block.split("\n") if block.strip() else []
    if any(line.startswith(("<<<<<<<", ">>>>>>>", "|||||||")) for line in resolution):
        return None, "the model's answer still contained conflict markers"
    return resolution, explanation


RULE_NOTES = {
    "same": "both sides made the same change: kept it, without AI",
    "one_side": "only one side changed this: kept that side, without AI",
    "words": "each side changed different words: merged without AI",
    "lines": "each side changed different lines: merged without AI",
}


def _resolve_block(ex, block: Block, model) -> None:
    """model: (arch.Model, model ID), or None when AI is off."""
    from arch import SansIA
    found = SansIA().rule(ex)
    if found is None and model is None:
        # Without AI the word merge is the only way left. With AI the model is asked instead:
        # it was right more often on these blocks (Front B, stage 1 of 21/12/2026).
        found = SansIA(("words",)).rule(ex)
    if found is not None:
        block.solved_by, block.resolution = "sans-ia", found[1]
        block.note = RULE_NOTES[found[0]]
        return
    if model is None:
        block.note = "needs AI or a developer (both sides changed the same words); AI is off"
        return
    client, model_id = model
    reply = client.solve(ex, model_id, PROMPT)
    block.cost = reply.cost
    block.resolution, block.note = read_answer(reply.text)
    if block.resolution is not None:
        block.solved_by = "model"


def _rebuild(lines, spans, blocks) -> str:
    out, pos = [], 0
    for (i0, _, _, iend), block in zip(spans, blocks):
        out += lines[pos:i0]
        out += block.resolution if block.resolution is not None else lines[i0:iend + 1]
        pos = iend + 1
    return "\n".join(out + lines[pos:])


def _parses(text: str) -> bool:
    try:
        ast.parse(text)
        return True
    except (SyntaxError, ValueError):
        return False


def resolve_file(root: Path, path: str, model) -> FileResult:
    result = FileResult(path)
    if not path.endswith(".py"):
        result.skipped = "not a Python file (Front B handles Python only): resolve it by hand"
        return result
    ours, theirs = git.stage(root, path, 2), git.stage(root, path, 3)
    if ours is None or theirs is None:
        result.skipped = "deleted on one side of the merge: decide by hand whether to keep it"
        return result
    base = git.stage(root, path, 1) or ""          # no ancestor: the file was added on both sides
    lines, spans = split(git.diff3(base, ours, theirs))
    if not spans:
        result.skipped = "Git reports a conflict but the text merges cleanly: check the file and `git add` it"
        return result
    for k, (i0, ib, isep, iend) in enumerate(spans):
        block = Block(k + 1, lines[i0 + 1:ib], lines[ib + 1:isep], lines[isep + 1:iend])
        _resolve_block(_example(path, k + 1, lines, spans, k), block, model)
        result.blocks.append(block)
    result.merged_text = _rebuild(lines, spans, result.blocks)
    if result.resolved == len(result.blocks):
        result.parses = _parses(result.merged_text)
    return result


def write(root: Path, result: FileResult) -> None:
    """Write the proposal over the working file, keeping its line endings. Never stages it."""
    target = root / result.path
    old = target.read_bytes() if target.exists() else b""
    text = result.merged_text
    if b"\r\n" in old:
        text = text.replace("\r\n", "\n").replace("\n", "\r\n")
    target.write_bytes(text.encode("utf-8", "surrogateescape"))
    result.written = True


def make_model(settings, cache: Path | None):
    """(Front B's OpenRouter client, model ID), as _resolve_block expects."""
    use(FRONT_B)
    from arch import Model
    return Model(cache=cache, key=settings.api_key), settings.model


def run(root: Path, files: list[str], *, model=None, apply: bool = False) -> list[FileResult]:
    use(FRONT_B)
    results = []
    for path in files:
        res = resolve_file(root, path, model)
        if apply and res.merged_text is not None and res.resolved:
            write(root, res)
        results.append(res)
    return results


def to_dict(results: list[FileResult]) -> list[dict]:
    return [{"file": r.path, "skipped": r.skipped or None, "written": r.written, "parses": r.parses,
             "conflicts": len(r.blocks), "resolved": r.resolved,
             "blocks": [{"number": b.number, "solved_by": b.solved_by, "resolution": b.resolution,
                         "note": b.note, "cost_usd": b.cost, "left": b.left, "base": b.base,
                         "right": b.right} for b in r.blocks]}
            for r in results]


def format_text(results: list[FileResult], apply: bool) -> str:
    out = []
    total = sum(len(r.blocks) for r in results)
    done = sum(r.resolved for r in results)
    cost = sum(b.cost for r in results for b in r.blocks)
    for r in results:
        out += ["", f"File: {r.path}"]
        if r.skipped:
            out.append(f"  Not handled: {r.skipped}")
            continue
        for b in r.blocks:
            if b.resolution is None:
                out.append(f"  Conflict {b.number}/{len(r.blocks)}: LEFT FOR YOU — {b.note}")
                continue
            how = "no AI" if b.solved_by == "sans-ia" else "model"
            out.append(f"  Conflict {b.number}/{len(r.blocks)}: RESOLVED ({how})")
            if b.note:
                out.append(f"    Why: {b.note}")
            out += ["    | " + line for line in (b.resolution or ["(conflict deleted)"])]
        if r.parses is False:
            out.append("  Warning: with these resolutions the file is not valid Python. Check it.")
        if r.written:
            out.append("  Written to the working file (not staged).")
    out += ["", f"Summary: {done}/{total} conflicts resolved"
                + (f" · model cost ${cost:.4f}" if cost else "")]
    if not apply and done:
        out.append("Nothing was written. Run again with --apply to write the resolutions into the files.")
    if apply and done:
        out.append("Next: review the files (git diff), `git add` them, then run this again: "
                   "Front A will list who is affected by the merged changes.")
    if done < total:
        out.append("Conflicts left for you keep their markers, in diff3 form (left / base / right).")
    return "\n".join(out)
