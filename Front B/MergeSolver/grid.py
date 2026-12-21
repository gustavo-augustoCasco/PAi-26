"""The grid of a run: edit the lists below, then `python solver.py`.

One run per combination of MODELS x PROMPTS x LAMBDAS x SANS_IA, all on the same blocks.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

from arch import PROMPTS as KNOWN_PROMPTS
from data import Example, load_blocks

# Stage 0, the pilot (about $2): every cheap model on one block from each repository, to learn
# the real cost per request, which models fail, whether telling the model lambda changes when it
# abstains, and which combinations of models (cascade.py) beat the best single one. Sonnet is
# there as the model a cascade escalates to.
NAME = "pilot"                   # results go to runs/<NAME>/

# OpenRouter model IDs (https://openrouter.ai/models). Prices on 21/12/2026, $ per million tokens
# (prompt / answer). Models that can answer without thinking are asked to (budget.py).
MODELS = [
    "anthropic/claude-haiku-5.5",                 # 0.10 / 0.50
    "deepseek/deepseek-v4.1-flash",               # 0.13 / 0.59
    "qwen/qwen3-coder-next",                      # 0.12 / 0.80
    "openai/gpt-4.1-mini",                        # 0.40 / 1.60
    "openai/gpt-4o-mini",                         # 0.15 / 0.60
    "mistralai/codestral-2508",                   # 0.30 / 0.90
    "google/gemini-2.5-flash-lite",               # 0.10 / 0.40
    "mistralai/mistral-small-3.2-24b-instruct",   # 0.075 / 0.20
    "anthropic/claude-sonnet-5.5",                # 3.00 / 15.00: the escalation target
    # None,                      # no model: free, abstains on what SansIA cannot resolve
]

PROMPTS = ["v2plus", "v2plus_lam"]   # names from prompt.yaml

# Cost of a wrong answer in the net score. Prompts with {lam} / {points} (cost_aware, v2_lam,
# v2plus_lam) also tell it to the model, so they are asked once per lambda; the others are asked
# once and scored at every lambda.
LAMBDAS = [0.5, 2.0]             # the two ends: v2plus_lam is asked at each

SANS_IA = [True]                 # True: rules first, model on the rest. False: model alone

REPOS = "all"                    # "all", or names from dataset/repos.csv
BLOCKS = "all"                   # "all", or block ids from dataset/index.csv
PER_REPO = 1                     # None, or this many random blocks per repository
DEFAULT_BRANCH_ONLY = True       # only merges on the default branch: the most reliable resolutions
MAX_TOKENS = 1500                # None, or skip blocks whose prompt is longer (90 % of blocks fit)
SAMPLE = None                    # None, or the size of a random subset of the selection
SEED = 0

# Spending limits. TOTAL_USD is for every run together: a run may only spend what the key has
# not spent yet below it. MAX_USD and MAX_CALLS are per run (solver.py --max-usd / --max-calls
# can lower them, never raise them).
TOTAL_USD = 25.0                 # the whole project, all stages
MAX_USD = 5.0                    # hard cap in $: a request whose worst case does not fit is not sent
MAX_CALLS = 4000                 # hard cap on API calls, retries included
WORKERS = 24                     # requests in flight at once (each model ID paced separately)
REQUESTS_PER_MINUTE = 60         # per model ID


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
        return load_blocks(REPOS, BLOCKS, SAMPLE, SEED, per_repo=PER_REPO,
                           default_branch_only=DEFAULT_BRANCH_ONLY, max_tokens=MAX_TOKENS)
    except ValueError as exc:
        raise SystemExit(f"grid.py: {exc}") from None
