"""The grid of a run: edit the lists below, then `python solver.py`.

One run per combination of MODELS x PROMPTS x LAMBDAS x SANS_IA, all on the same blocks.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

from arch import PROMPTS as KNOWN_PROMPTS
from data import Example, load_blocks

NAME = "cheap-grid"              # results go to runs/<NAME>/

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
    # "anthropic/claude-sonnet-5.5",
    # None,                      # no model: free, abstains on what SansIA cannot resolve
]

PROMPTS = ["baseline", "cost_aware", "short", "v2plus_lam"]   # names from prompt.yaml

# Cost of a wrong answer in the net score. Prompts with {lam} / {points} (cost_aware,
# v2plus_lam) also tell it to the model, so they are asked once per lambda; the others are asked
# once and scored at every lambda.
LAMBDAS = [0.5, 1.0, 1.5, 2.0]

SANS_IA = [True]                 # True: rules first, model on the rest. False: model alone

REPOS = ["google/pytype", "OpenMDAO/OpenMDAO", "opendatacube/datacube-core", "optuna/optuna",
         "yt-project/yt", "datalad/datalad", "pallets/jinja", "nipreps/fmriprep", "plotly/dash",
         "aws/aws-cli", "flairNLP/flair", "nipy/nipype", "dipy/dipy", "nipreps/mriqc",
         "pymc-devs/pytensor", "Toblerity/Fiona", "nf-core/tools", "borgbackup/borg", "SCons/scons",
         "agronholm/anyio"]   # the 20 with most usable blocks
# REPOS: "all", or names from dataset/repos.csv
BLOCKS = "all"                   # "all", or block ids from dataset/index.csv
PER_REPO = 20                    # None, or this many random blocks per repository
DEFAULT_BRANCH_ONLY = True       # only merges on the default branch: the most reliable resolutions
MAX_TOKENS = 1500                # None, or skip blocks whose prompt is longer (90 % of blocks fit)
SAMPLE = None                    # None, or the size of a random subset of the selection
SEED = 0

# Spending limits of a paid run (solver.py --max-usd / --max-calls can lower them, never raise them).
MAX_USD = 15.0                   # hard cap in $: a request whose worst case does not fit is not sent
MAX_CALLS = 25000                # hard cap on API calls, retries included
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
