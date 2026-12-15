"""Word-level merge without AI: the first step before asking a model.

Git compares whole lines: when both branches touch the same line, it reports a
conflict even if they changed different words of it. This module redoes the
three-way merge word by word (as `git merge-file` does with lines):

    base  ->  left : which words the left branch changed
    base  ->  right: which words the right branch changed
    if no two changes touch the same words (or are adjacent): apply both
    otherwise: give up (None) and leave the conflict to the model

It is deliberately cautious: two changes that touch, even without overlapping,
count as a conflict. No AI, no cost, a few milliseconds per block.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

# Numbers (1e-4, 0.5, 0x1F as one token), words, runs of spaces/newlines, single
# punctuation characters: joining the tokens gives the text back exactly. Numbers are
# one token so that 1e-4 -> 1e-3 on one side and 1e-4 -> 2e-4 on the other is a conflict,
# not the made-up 2e-3.
_TOKEN = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?\w*|\w+|\s+|[^\w\s]")


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(text)


def _changes(base: list[str], other: list[str], side: str):
    """(start, end, replacement, side) for every region of base the other version changed."""
    sm = SequenceMatcher(None, base, other, autojunk=False)
    return [(i1, i2, tuple(other[j1:j2]), side)
            for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"]


def word_merge(base: list[str], left: list[str], right: list[str]) -> list[str] | None:
    """Merged lines, or None when the two sides changed the same (or adjacent) words."""
    if left == right:
        return list(left)
    if left == base:
        return list(right)
    if right == base:
        return list(left)
    tb = tokens("\n".join(base))
    changes = sorted(_changes(tb, tokens("\n".join(left)), "left")
                     + _changes(tb, tokens("\n".join(right)), "right"),
                     key=lambda c: (c[0], c[1]))
    out, pos, last = [], 0, None
    for start, end, repl, side in changes:
        if last is not None and start <= last[1]:              # touches the previous change
            if (start, end, repl) == last[:3]:
                continue                                       # both sides made the same change
            if side != last[3]:
                return None                                    # a real conflict at word level
        out += tb[pos:start] + list(repl)
        pos, last = end, (start, end, repl, side)
    out += tb[pos:]
    return "".join(out).split("\n")
