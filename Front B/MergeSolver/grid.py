"""The grid of a run: edit the lists below, then `python solver.py`.

One run per combination of MODELS x PROMPTS x LAMBDAS x SANS_IA, all on the same blocks.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

from arch import PROMPTS as KNOWN_PROMPTS
from data import Example, load_blocks

NAME = "test"                    # results go to runs/<NAME>/

# OpenRouter model IDs, copied from https://openrouter.ai/models (check the price first).
MODELS = [
    "anthropic/claude-haiku-5.5",
    # "anthropic/claude-sonnet-5.5",
    # "openai/gpt-4o-mini",
    # "google/gemini-2.5-flash",
    # "mistralai/codestral-2508",
    # "qwen/qwen-2.5-coder-32b-instruct",
    # None,                      # no model: free, abstains on what SansIA cannot resolve
]

PROMPTS = ["baseline"]           # names from prompt.yaml: baseline, cost_aware, short, v2, v2_lam, v2plus, v2plus_lam

LAMBDAS = [2.0]                  # cost of a wrong answer in the net score ({lam} / {points} in a prompt)

SANS_IA = [True]                 # True: rules first, model on the rest. False: model alone

REPOS = ["httpie/cli"]           # "all", or names from dataset/repos.csv
BLOCKS = "all"                   # "all", or block ids from dataset/index.csv
SAMPLE = None                    # None, or the size of a random subset of the selection
SEED = 0


@dataclass(frozen=True)
class Run:
    model: str | None
    prompt: str
    lam: float
    sans_ia: bool


def runs() -> list[Run]:
    unknown = [p for p in PROMPTS if p not in KNOWN_PROMPTS]
    if unknown:
        raise SystemExit(f"grid.py: unknown prompt {unknown}: prompt.yaml has {', '.join(KNOWN_PROMPTS)}")
    if not (MODELS and PROMPTS and LAMBDAS and SANS_IA):
        raise SystemExit("grid.py: MODELS, PROMPTS, LAMBDAS and SANS_IA each need at least one value")
    return [Run(*combo) for combo in product(MODELS, PROMPTS, LAMBDAS, SANS_IA)]


def blocks() -> list[Example]:
    try:
        return load_blocks(REPOS, BLOCKS, SAMPLE, SEED)
    except ValueError as exc:
        raise SystemExit(f"grid.py: {exc}") from None
