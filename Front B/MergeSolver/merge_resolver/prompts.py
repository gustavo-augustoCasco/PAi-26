"""The prompts the model can be given (`--prompt <name>` in evaluate.py).

    baseline  the original instruction (data.PROMPT_INSTRUCTION) in one user message
    v2        a system message with the rules, then the file path and the snippet
    v2plus    as v2 ("v2+"), but the model returns only the lines that replace the conflict
              (or ABSTAIN), not the whole snippet: about 10 times shorter answers, and the
              context can no longer be changed or cut off. full_answer() rebuilds the snippet
              so the scoring is the same as for the other prompts.

With `lam` (--prompt-lambda), v2 and v2+ state the scoring in plain numbers instead of the
original "a wrong resolution costs twice as much as no resolution": "a right resolution earns
1 point, a wrong one loses <lam> points, and ... scores 0". Without it, the original wording.

A prompt is either a string (one user message) or a (system, user) pair.
"""
from __future__ import annotations

from .scoring import code_block

V2_SYSTEM = """You resolve Git merge conflicts in Python code.

The user sends a snippet of a Python file. It contains one conflict in diff3 format:
<<<<<<< left    starts the version of the branch being merged into (left)
||||||| base    starts the common ancestor both branches started from (base)
=======         starts the version of the incoming branch (right)
>>>>>>> right   ends the conflict
Every line outside the markers is context and is already correct.

How to resolve: compare each side with base to see what each branch changed. A good
resolution usually keeps the changes of both branches. When one change makes the other
obsolete (for example, a line that one branch edited and the other removed or rewrote),
keep the one that still makes sense.

Answer format: first, in one to three sentences, say what each side changed and what you
kept. Then give the entire snippet, context included, in one ```python code block, with the
conflict replaced by your resolution and no markers left. Copy the context lines exactly,
with the same indentation and spacing. Write no other code block.

When to abstain: a wrong resolution costs twice as much as no resolution. If you are not
confident, for instance when the intent of the two sides is unclear or the right answer
depends on code you cannot see, return the snippet exactly as given, markers included, in
the code block."""

_V2_HEAD = V2_SYSTEM.split("\n\nAnswer format:")[0]     # what diff3 is, how to resolve
V2PLUS_SYSTEM = _V2_HEAD + """

Answer format: first, in one to three sentences, say what each side changed and what you
kept. Then give, in one ```python code block, only the lines that replace the conflict: from
the line after <<<<<<< left to the line before >>>>>>> right, markers excluded, with the
indentation they must have in the file. Do not repeat the context. If the conflict must simply
be deleted, give an empty code block. Write no other code block.

When to abstain: a wrong resolution costs twice as much as no resolution. If you are not
confident, for instance when the intent of the two sides is unclear or the right answer
depends on code you cannot see, write only ABSTAIN inside the code block."""

PROMPTS = ("baseline", "v2", "v2plus")
ABSTAIN = "ABSTAIN"


ORIGINAL_COST = "a wrong resolution costs twice as much as no resolution."


def cost_sentence(lam: float, abstain: str) -> str:
    points = f"{lam:g} point" + ("" if lam == 1 else "s")
    return f"a right resolution earns 1 point, a wrong one loses {points}, and {abstain} scores 0."


def build_prompt(ex, name: str = "baseline", lam: float | None = None):
    """What the model receives for one block. lam: state this cost of a wrong answer (v2, v2+)."""
    if name == "baseline":
        return ex.prompt
    if name in ("v2", "v2plus"):
        path = ex.meta.get("file")
        header = f"File: {path}\n\n" if path else ""
        system = V2_SYSTEM if name == "v2" else V2PLUS_SYSTEM
        if lam is not None:
            abstain = ("returning the snippet unchanged" if name == "v2" else "answering ABSTAIN")
            system = system.replace(ORIGINAL_COST, cost_sentence(lam, abstain))
        return (system, f"{header}```python\n{ex.snippet}\n```")
    raise ValueError(f"unknown prompt {name!r}: choose among {', '.join(PROMPTS)}")


def full_answer(response: str, ex, name: str = "baseline") -> str:
    """The answer as a whole snippet, the form scoring.classify() expects.

    Only v2plus answers need it: their code block holds the resolution alone (or ABSTAIN),
    so the context around it is put back. Any explanation before the block is dropped.
    """
    if name != "v2plus":
        return response
    block = code_block(response)
    if block is None and response.strip().strip("`").strip() == ABSTAIN:
        block = ABSTAIN                                   # the bare word, without a code block
    if block is None:
        return response                                   # no code block: invalid, as before
    if block.strip() == ABSTAIN:
        lines = ex.snippet.split("\n")                    # abstention = conflict returned unchanged
    else:
        lines = ex.before + (block.split("\n") if block.strip() else []) + ex.after
    return "```python\n" + "\n".join(lines) + "\n```"
