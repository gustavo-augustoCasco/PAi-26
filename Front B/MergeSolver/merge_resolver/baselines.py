"""Reference strategies without any AI.

They answer through the same generate() method as a model, reading only what a
model reads (the prompt), so they go through exactly the same evaluation. They
give the numbers any real model has to beat.

    left     always keep the left side (the branch merged into)
    right    always keep the right side (the branch brought in)
    base     always go back to the common ancestor
    both     left side, then right side
    abstain  always return the conflict unchanged
"""
from __future__ import annotations

from .data import MARK_BASE, MARK_END, MARK_SEP, MARK_START
from .scoring import code_block

STRATEGIES = ("left", "right", "base", "both", "abstain")


class Answer:
    def __init__(self, text: str):
        self.text, self.token_ids = text, []


class BaselineResolver:
    full_snippet = True     # always answers with the whole snippet, whatever the prompt asks
    def __init__(self, strategy: str):
        if strategy not in STRATEGIES:
            raise ValueError(f"unknown strategy {strategy!r}: choose among {', '.join(STRATEGIES)}")
        self.strategy = strategy

    def resolve(self, prompt) -> str:
        if isinstance(prompt, (tuple, list)):   # (system, user): the snippet is in the user message
            prompt = prompt[1]
        snippet = code_block(prompt)            # the conflict, as the model receives it
        if self.strategy == "abstain":
            return snippet
        lines = snippet.split("\n")
        i0 = lines.index(MARK_START)
        ib = lines.index(MARK_BASE, i0 + 1)
        isep = lines.index(MARK_SEP, ib + 1)
        iend = lines.index(MARK_END, isep + 1)
        sides = {"left": lines[i0 + 1:ib], "base": lines[ib + 1:isep], "right": lines[isep + 1:iend]}
        sides["both"] = sides["left"] + sides["right"]
        return "\n".join(lines[:i0] + sides[self.strategy] + lines[iend + 1:])

    def generate(self, prompts, num_samples=1, max_new_tokens=0, temperature=0.0):
        return [[Answer(f"```python\n{self.resolve(p)}\n```")] * num_samples for p in prompts]
