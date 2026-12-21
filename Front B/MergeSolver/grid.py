"""The grid of a run: edit the lists below, then `python solver.py`.

One run per combination of MODELS x PROMPTS x LAMBDAS x SANS_IA, all on the same blocks.
"""
from __future__ import annotations

from dataclasses import dataclass
from itertools import product

from arch import PROMPTS as KNOWN_PROMPTS
from data import Example, load_blocks

# Stage 2: making DeepSeek better, on the 847 blocks of stage 1, where the answers of Sonnet and
# of plain DeepSeek are already paid for. DeepSeek thinking (little, a lot), with worked examples,
# and asked three times. routing.py then scores, for free, DeepSeek first and Sonnet only where
# DeepSeek's answer looks unsafe.
NAME = "stage2"                  # results go to runs/<NAME>/

# OpenRouter model IDs (https://openrouter.ai/models), with an optional "@variant" (arch.VARIANTS).
# Prices on 21/12/2026, $ per million tokens (prompt / answer). Models that can answer without
# thinking are asked to (budget.py), except in the think variants.
SONNET = "anthropic/claude-sonnet-5.5"            # 3.00 / 15.00
DEEPSEEK = "deepseek/deepseek-v4.1-flash"         # 0.13 / 0.59
MODELS = [SONNET, DEEPSEEK]
PROMPTS = ["v2plus"]             # names from prompt.yaml

# None: every model with every prompt. Or the exact (model, prompt) pairs to run.
PAIRS = [
    (SONNET, "v2plus"),                    # paid in stage 1
    (DEEPSEEK, "v2plus"),                  # paid in stage 1
    (DEEPSEEK + "@think-low", "v2plus"),
    (DEEPSEEK + "@think-high", "v2plus"),
    (DEEPSEEK, "v2plus_ex"),
    (DEEPSEEK + "@s1", "v2plus"),          # with the stage 1 answer: three answers per block
    (DEEPSEEK + "@s2", "v2plus"),
]

# Cost of a wrong answer in the net score. Prompts with {lam} / {points} (cost_aware, v2_lam,
# v2plus_lam) also tell it to the model, so they are asked once per lambda; the others are asked
# once and scored at every lambda (free).
LAMBDAS = [1.0, 2.0]

SANS_IA = [True]                 # True: rules first, model on the rest. False: model alone

# Rules whose answer is final (the model is not asked), and rules that only suggest: the
# suggestion is scored as the model "rule/<name>" (instant, free) and the models are asked too,
# so cascade.py can combine them (the rule and a model agree, say). On all usable blocks:
# same 96.5 % right, one_side 88.6 %, words 66.2 %. Word merge is off since stage 1: as a final
# answer it lost points against Sonnet at every λ. HINTS = ("words",) scores it again, for free.
RULES = ("same", "one_side")
HINTS = ()

REPOS = "all"                    # "all", or names from dataset/repos.csv
BLOCKS = "all"                   # "all", or block ids from dataset/index.csv
PER_REPO = 6                     # None, or this many random blocks per repository
DEFAULT_BRANCH_ONLY = True       # only merges on the default branch: the most reliable resolutions
MAX_TOKENS = 1500                # None, or skip blocks whose prompt is longer (90 % of blocks fit)
SAMPLE = None                    # None, or the size of a random subset of the selection
SEED = 1                         # with PER_REPO = 6: the blocks of stage 1
# Blocks of earlier stages, left out so each stage is judged on blocks it has not seen:
# the same selection settings as those stages (the filters above apply too).
USED_BEFORE = [
    {"per_repo": 1, "seed": 0},  # stage 0, the pilot
]

# Spending limits. TOTAL_USD is for every run together: a run may only spend what the key has
# not spent yet below it. MAX_USD and MAX_CALLS are per run (solver.py --max-usd / --max-calls
# can lower them, never raise them).
TOTAL_USD = 25.0                 # the whole project, all stages
MAX_USD = 4.0                    # hard cap in $: a request whose worst case does not fit is not sent
MAX_CALLS = 5000                 # hard cap on API calls, retries included
WORKERS = 48                     # requests in flight at once (each model ID paced separately)
REQUESTS_PER_MINUTE = 60         # per model ID


@dataclass(frozen=True)
class Run:
    model: str | None
    prompt: str
    lam: float
    sans_ia: bool


def runs() -> list[Run]:
    pairs = PAIRS if PAIRS is not None else list(product(MODELS, PROMPTS))
    unknown = [p for p in dict.fromkeys(p for _, p in pairs) if p not in KNOWN_PROMPTS]
    if unknown:
        raise SystemExit(f"grid.py: unknown prompt {unknown}: prompt.yaml has {', '.join(KNOWN_PROMPTS)}")
    if not (pairs and LAMBDAS and SANS_IA):
        raise SystemExit("grid.py: MODELS, PROMPTS, LAMBDAS and SANS_IA each need at least one value")
    return [Run(m, p, lam, rules) for (m, p), lam, rules in product(pairs, LAMBDAS, SANS_IA)]


def blocks() -> list[Example]:
    try:
        used = set()
        for earlier in USED_BEFORE:
            settings = {"repos": REPOS, "blocks": BLOCKS, "sample": None, "per_repo": None, **earlier}
            used |= {ex.id for ex in load_blocks(settings["repos"], settings["blocks"], settings["sample"],
                                                 settings["seed"], per_repo=settings["per_repo"],
                                                 default_branch_only=DEFAULT_BRANCH_ONLY, max_tokens=MAX_TOKENS)}
        return load_blocks(REPOS, BLOCKS, SAMPLE, SEED, per_repo=PER_REPO,
                           default_branch_only=DEFAULT_BRANCH_ONLY, max_tokens=MAX_TOKENS, exclude=used)
    except ValueError as exc:
        raise SystemExit(f"grid.py: {exc}") from None
