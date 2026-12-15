#!/usr/bin/env python3
"""plot_dataset.py - one-page overview of Front B/dataset.

Reads only index.csv and repos.csv (fast, no need to open the JSONL shards) and
draws six panels into one PNG:

  1. blocks per repository, sorted  -> how even the dataset is, how many hit the cap
  2. how the developer resolved it  -> share of "easy" (kept one side) vs rewritten
  3. resolution kind by file type   -> are tests, production code and metadata different?
  4. merge year                     -> how recent the conflicts are
  5. prompt size (estimated tokens) -> API cost and context length
  6. default branch or not          -> how many resolutions are the most reliable

  python plot_dataset.py                       # writes ../figures/overview.png
  python plot_dataset.py --show                # also opens a window
  python plot_dataset.py --repos scipy/scipy,httpie/cli --out ../figures/two_repos.png

Needs matplotlib (pip install matplotlib).
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path

import matplotlib

HERE = Path(__file__).resolve().parent
DATASET = HERE.parent

# Colours: one hue for single-series panels, fixed order for categories.
BLUE, ORANGE, AQUA, YELLOW, MAGENTA = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
KINDS = [("left", "kept left"), ("right", "kept right"), ("both", "both sides"),
         ("base", "kept base"), ("other", "rewritten / combined")]
KIND_COLOURS = {"left": BLUE, "right": ORANGE, "both": AQUA, "base": YELLOW, "other": MAGENTA}


def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def style(ax, title: str, subtitle: str = "") -> None:
    ax.set_title(title, loc="left", fontsize=11, color=INK, fontweight="bold", pad=18 if subtitle else 6)
    if subtitle:
        ax.text(0, 1.02, subtitle, transform=ax.transAxes, fontsize=8.5, color=MUTED, va="bottom")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=8.5, length=0)
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def thousands(x, _pos=None) -> str:
    return f"{int(x):,}".replace(",", " ")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=str(DATASET), help="folder with index.csv and repos.csv")
    ap.add_argument("--out", default=str(DATASET / "figures" / "overview.png"))
    ap.add_argument("--repos", help="only these repositories, comma-separated")
    ap.add_argument("--cap", type=int, default=200, help="cap line drawn on panel 1")
    ap.add_argument("--show", action="store_true", help="also open the figure in a window")
    args = ap.parse_args()
    if not args.show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, PercentFormatter

    data = Path(args.dataset)
    blocks = read_csv(data / "index.csv")
    if args.repos:
        keep = {r.strip() for r in args.repos.split(",") if r.strip()}
        blocks = [b for b in blocks if b["repo"] in keep]
    if not blocks:
        raise SystemExit("no block to plot")
    n = len(blocks)
    per_repo = Counter(b["repo"] for b in blocks)

    fig, axes = plt.subplots(3, 2, figsize=(13, 13.5))
    fig.patch.set_facecolor("white")
    fig.suptitle(f"Dataset B: {thousands(n)} conflict blocks from {len(per_repo)} repositories",
                 x=0.06, y=0.995, ha="left", fontsize=15, color=INK, fontweight="bold")

    # 1. blocks per repository, sorted
    ax = axes[0, 0]
    counts = sorted(per_repo.values(), reverse=True)
    ax.bar(range(len(counts)), counts, width=1.0, color=BLUE, edgecolor="white", linewidth=0.3)
    at_cap = sum(c >= args.cap for c in counts)
    if not args.repos:
        ax.axhline(args.cap, color=MUTED, linewidth=1, linestyle="--")
        ax.text(len(counts) - 1, args.cap + 4, f"cap {args.cap}: {at_cap} repositories reach it",
                ha="right", va="bottom", fontsize=8.5, color=MUTED)
    ax.set_xlabel("repositories, most blocks first", color=MUTED, fontsize=9)
    ax.set_xlim(-0.5, len(counts) - 0.5)
    ax.set_xticks([])
    style(ax, "Blocks per repository",
          f"median {sorted(counts)[len(counts) // 2]}, {sum(c < 50 for c in counts)} repositories under 50")

    # 2. resolution kind
    ax = axes[0, 1]
    kinds = Counter(b["resolution_kind"] for b in blocks)
    labels = [label for k, label in KINDS]
    values = [kinds[k] for k, _ in KINDS]
    bars = ax.barh(labels[::-1], values[::-1], color=[KIND_COLOURS[k] for k, _ in KINDS][::-1], height=0.6)
    for bar, v in zip(bars, values[::-1]):
        ax.text(bar.get_width() + n * 0.005, bar.get_y() + bar.get_height() / 2,
                f"{thousands(v)}  ({v / n:.0%})", va="center", fontsize=8.5, color=INK)
    ax.set_xlim(0, max(values) * 1.3)
    ax.xaxis.set_major_formatter(FuncFormatter(thousands))
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    style(ax, "How the developer resolved it",
          "kept one side = a simple strategy can get it; rewritten = the hard cases")
    ax.grid(axis="y", visible=False)

    # 3. resolution kind by file type (100 % stacked)
    ax = axes[1, 0]
    types = ["production", "tests", "metadata"]
    by_type = {t: Counter(b["resolution_kind"] for b in blocks if b["file_type"] == t) for t in types}
    totals = {t: sum(by_type[t].values()) for t in types}
    left = [0.0] * len(types)
    for k, label in KINDS:
        shares = [by_type[t][k] / totals[t] if totals[t] else 0 for t in types]
        ax.barh(types[::-1], shares[::-1], left=left[::-1], color=KIND_COLOURS[k], height=0.55,
                edgecolor="white", linewidth=1.5, label=label)
        left = [a + b for a, b in zip(left, shares)]
    ax.set_yticks(range(len(types)), [f"{t}\n{thousands(totals[t])} blocks" for t in types[::-1]])
    ax.xaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    ax.set_xlim(0, 1)
    ax.legend(ncol=3, fontsize=8, frameon=False, loc="upper left", bbox_to_anchor=(0, -0.08))
    style(ax, "Resolution by kind of file", "share of each file type's blocks")
    ax.grid(axis="y", visible=False)

    # 4. merge year
    ax = axes[1, 1]
    years = Counter(int(b["merge_date"][:4]) for b in blocks if b["merge_date"])
    span = range(min(years), max(years) + 1)
    ax.bar([str(y) for y in span], [years[y] for y in span], color=BLUE, width=0.8)
    ax.yaxis.set_major_formatter(FuncFormatter(thousands))
    ax.tick_params(axis="x", rotation=90)
    recent = sum(v for y, v in years.items() if y >= max(years) - 2)
    style(ax, "Year of the merge", f"{recent / n:.0%} from the last three years")

    # 5. prompt size
    ax = axes[2, 0]
    tokens = sorted(int(b["n_tokens"]) for b in blocks)
    edges = list(range(0, 2001, 50))
    ax.hist([min(t, 2000) for t in tokens], bins=edges, color=BLUE, edgecolor="white", linewidth=0.5)
    median = tokens[len(tokens) // 2]
    ax.axvline(median, color=INK, linewidth=1)
    ax.text(median + 20, ax.get_ylim()[1] * 0.92, f"median {median}", fontsize=8.5, color=INK)
    ax.set_xlabel("estimated prompt tokens (last bar: 2 000 or more)", color=MUTED, fontsize=9)
    ax.yaxis.set_major_formatter(FuncFormatter(thousands))
    style(ax, "Prompt size", f"{thousands(sum(tokens))} tokens in total, before the model's answers")

    # 6. default branch
    ax = axes[2, 1]
    on = [b for b in blocks if b["on_default_branch"] == "True"]
    off = n - len(on)
    bars = ax.bar(["on the default branch", "other branches\n(mostly pull requests)"], [len(on), off],
                  color=[BLUE, "#9bbfe9"], width=0.5)
    for bar, v in zip(bars, [len(on), off]):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + n * 0.01,
                f"{thousands(v)}  ({v / n:.0%})", ha="center", fontsize=9, color=INK)
    ax.set_ylim(0, max(len(on), off) * 1.15)
    ax.yaxis.set_major_formatter(FuncFormatter(thousands))
    style(ax, "Where the merge happened", "default-branch resolutions are the most reliable")

    fig.tight_layout(rect=(0, 0, 1, 0.975), h_pad=3.0, w_pad=3.0)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out, dpi=130)
    print(f"wrote {out}")
    if args.show:
        plt.show()


if __name__ == "__main__":
    main()
