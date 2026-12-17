#!/usr/bin/env python3
"""plot_cost.py - what one evaluation of the whole dataset would cost on OpenRouter.

Takes today's prices from OpenRouter's public model list (no key needed) and the
token counts of index.csv, and draws 7_cost_estimate.png: one bar per model,
split into the cost of the prompts and of the answers.

Assumptions (an estimate, not a quote):
  * prompt tokens = n_tokens of each block (a regex count; real tokenizers differ
    by about +-20 %)
  * answer tokens = the snippet sent back, i.e. the prompt without the instruction
  * no reasoning ("thinking") tokens, no prompt caching, no batch discount

  python plot_cost.py
  python plot_cost.py --models anthropic/claude-haiku-5.5,qwen/qwen4-max
  python plot_cost.py --sample 1000          # cost of a 1 000-block sample instead

Needs matplotlib.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import urllib.request
from datetime import date
from pathlib import Path

import matplotlib

HERE = Path(__file__).resolve().parent
DATASET = HERE.parent
MODELS = [
    "anthropic/claude-fable-5.2", "anthropic/claude-opus-5.5", "anthropic/claude-sonnet-5.5", "anthropic/claude-haiku-5.5",
    "openai/gpt-6.3-astra", "openai/gpt-6.2-sol",
    "google/gemini-4-carbon", "google/gemini-3.8-flash",
    "qwen/qwen4-max", "qwen/qwen4-35b-a3b",
    "deepseek/deepseek-v4.1-flash-1214", "z-ai/glm-5.4", "mistralai/mistral-large-4-0",
    # coding-specialized models
    "openai/gpt-5.3-codex", "moonshotai/kimi-k2.7-code", "qwen/qwen3-coder-next",
    "mistralai/codestral-2508",
]
INSTRUCTION = (  # same as extract_conflicts.py; its tokens are not repeated in the answer
    "You are a merge conflict resolution expert. Below is a code snippet with "
    "surrounding context that contains a merge conflict. Return the entire "
    "snippet, including all context, in a single Markdown code block. Do not "
    "modify the context and keep the spacing exactly as provided. Think about "
    "the intent of both sides of the merge. If you are unsure how to resolve "
    "the conflict, or if the intent is ambiguous, return the snippet "
    "unchanged, with the conflict.\n\nHere is the code snippet:\n```python\n"
)
TOKEN_RE = re.compile(r"\w+|[^\w\s]|\n|[ \t]{2,}")
BLUE, LIGHT_BLUE, INK, MUTED, GRID = "#257de0", "#9bbfe9", "#191919", "#666666", "#e6e6e6"


def prices(models: list[str]) -> dict[str, tuple[str, float, float]]:
    """{id: (display name, $ per prompt token, $ per answer token)} from OpenRouter."""
    req = urllib.request.Request("https://openrouter.ai/api/v1/models",
                                 headers={"User-Agent": "PAi26-merge-resolver"})
    with urllib.request.urlopen(req, timeout=30) as r:
        listing = {m["id"]: m for m in json.load(r)["data"]}
    out = {}
    for mid in models:
        m = listing.get(mid)
        if not m:
            print(f"[skip] {mid}: not on OpenRouter any more")
            continue
        name = m.get("name", mid).split(": ", 1)[-1]
        out[mid] = (name, float(m["pricing"]["prompt"]), float(m["pricing"]["completion"]))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=str(DATASET))
    ap.add_argument("--out", default=str(DATASET / "figures" / "7_cost_estimate.png"))
    ap.add_argument("--models", help="comma-separated OpenRouter model IDs (default: the 17 models in MODELS)")
    ap.add_argument("--sample", type=int, help="cost of this many blocks instead of the whole dataset")
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args()
    if not args.show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    from matplotlib.ticker import FuncFormatter

    with open(Path(args.dataset) / "index.csv", encoding="utf-8", newline="") as f:
        tokens = [int(r["n_tokens"]) for r in csv.DictReader(f)]
    n_blocks = len(tokens)
    instruction = len(TOKEN_RE.findall(INSTRUCTION))
    prompt_tok = sum(tokens)
    answer_tok = sum(max(t - instruction, 0) for t in tokens)
    if args.sample:
        scale = args.sample / n_blocks
        prompt_tok, answer_tok, n_blocks = prompt_tok * scale, answer_tok * scale, args.sample

    models = [m.strip() for m in args.models.split(",")] if args.models else MODELS
    table = prices(models)
    rows = sorted(((name, p * prompt_tok, c * answer_tok) for name, p, c in table.values()),
                  key=lambda r: r[1] + r[2])
    if not rows:
        raise SystemExit("no model to plot")

    fig, ax = plt.subplots(figsize=(9, 0.45 * len(rows) + 1.8))
    fig.patch.set_facecolor("white")
    blocks_label = f"{n_blocks:,}".replace(",", " ")
    ax.set_title(f"Estimated cost of one evaluation of {blocks_label} blocks",
                 loc="left", fontsize=14, color=INK, fontweight="bold", pad=12)
    names = [r[0] for r in rows]
    inp = [r[1] for r in rows]
    outp = [r[2] for r in rows]
    ax.barh(names, inp, color=BLUE, height=0.62)
    ax.barh(names, outp, left=inp, color=LIGHT_BLUE, height=0.62, edgecolor="white", linewidth=1)
    top = max(i + o for i, o in zip(inp, outp))
    for y, (i, o) in enumerate(zip(inp, outp)):
        total = i + o
        ax.text(total + top * 0.01, y, f"${total:,.0f}" if total >= 10 else f"${total:,.2f}",
                va="center", fontsize=9.5, color=INK)
    m = lambda x: f"{x / 1e6:.0f} M"
    ax.legend([Patch(color=BLUE), Patch(color=LIGHT_BLUE)],
              [f"prompts ({m(prompt_tok)} tokens)", f"answers (about {m(answer_tok)} tokens)"],
              loc="lower right", fontsize=9.5, frameon=True, edgecolor=GRID, labelcolor=INK)
    ax.set_xlabel(f"US dollars, OpenRouter prices of {date.today():%d/%m/%Y}", color=MUTED, fontsize=10)
    ax.xaxis.set_major_formatter(FuncFormatter(lambda x, _: f"${x:,.0f}"))
    ax.set_xlim(0, top * 1.15)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=9.5, length=0)
    ax.tick_params(axis="y", colors=INK)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    fig.tight_layout()
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=130)
    print(f"wrote {out}")
    for name, i, o in rows:
        print(f"  {name:35s} ${i + o:10,.2f}")
    if args.show:
        plt.show()


if __name__ == "__main__":
    main()
