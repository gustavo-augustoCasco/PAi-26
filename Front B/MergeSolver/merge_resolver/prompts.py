"""The prompts the model can be given (`--prompt <name>` in evaluate.py).

    baseline  the original instruction (data.PROMPT_INSTRUCTION) in one user message
    v2        a system message with the rules, then the file path and the snippet

A prompt is either a string (one user message) or a (system, user) pair.
"""
from __future__ import annotations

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

PROMPTS = ("baseline", "v2")


def build_prompt(ex, name: str = "baseline"):
    """What the model receives for one block."""
    if name == "baseline":
        return ex.prompt
    if name == "v2":
        path = ex.meta.get("file")
        header = f"File: {path}\n\n" if path else ""
        return (V2_SYSTEM, f"{header}```python\n{ex.snippet}\n```")
    raise ValueError(f"unknown prompt {name!r}: choose among {', '.join(PROMPTS)}")
