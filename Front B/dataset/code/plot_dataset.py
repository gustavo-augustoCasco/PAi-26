#!/usr/bin/env python3
"""plot_dataset.py - six figures to get a quick grasp of Front B/dataset.

Reads only index.csv and repos.csv (fast, no need to open the JSONL shards) and
writes one PNG per question:

  1_blocks_per_repo.png      how even the dataset is, how many repositories hit the cap
  2_resolution_kind.png      share of "easy" (one side kept) vs rewritten resolutions
  3_kind_by_file_type.png    do tests, production code and metadata differ?
  4_merge_year.png           how recent the conflicts are
  5_prompt_size.png          API cost and context length
  6_default_branch.png       how many resolutions are the most reliable

  python plot_dataset.py                       # writes ../figures/*.png
  python plot_dataset.py --show                # also opens each figure in a window
  python plot_dataset.py --repos scipy/scipy,httpie/cli --out ../figures/two_repos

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

# Colours: one hue for single-series figures, a fixed order for categories.
BLUE, LIGHT_BLUE = "#257de0", "#9bbfe9"
ORANGE, AQUA, YELLOW, MAGENTA = "#f47230", "#00b894", "#f2a600", "#ee7fac"
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"
KINDS = [("left", "kept left"), ("right", "kept right"), ("both", "both sides"),
         ("base", "kept base"), ("other", "rewritten / combined")]
KIND_COLOURS = {"left": BLUE, "right": ORANGE, "both": AQUA, "base": YELLOW, "other": MAGENTA}


def read_csv(path: Path) -> list[dict]:
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def thousands(x, _pos=None) -> str:
    return f"{int(x):,}".replace(",", " ")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset", default=str(DATASET), help="folder with index.csv and repos.csv")
    ap.add_argument("--out", default=str(DATASET / "figures"), help="folder for the PNG files")
    ap.add_argument("--repos", help="only these repositories, comma-separated")
    ap.add_argument("--cap", type=int, default=200, help="cap line drawn on figure 1")
    ap.add_argument("--show", action="store_true", help="also open the figures in windows")
    args = ap.parse_args()
    if not args.show:
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.ticker import FuncFormatter, PercentFormatter

    blocks = read_csv(Path(args.dataset) / "index.csv")
    if args.repos:
        keep = {r.strip() for r in args.repos.split(",") if r.strip()}
        blocks = [b for b in blocks if b["repo"] in keep]
    if not blocks:
        raise SystemExit("no block to plot")
    n = len(blocks)
    per_repo = Counter(b["repo"] for b in blocks)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    blank = Patch(visible=False)   # legend line carrying text only

    def figure(title: str, size=(9, 5.5)):
        fig, ax = plt.subplots(figsize=size)
        fig.patch.set_facecolor("white")
        ax.set_title(title, loc="left", fontsize=14, color=INK, fontweight="bold", pad=12)
        for side in ("top", "right"):
            ax.spines[side].set_visible(False)
        for side in ("left", "bottom"):
            ax.spines[side].set_color(GRID)
        ax.tick_params(colors=MUTED, labelsize=9.5, length=0)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        return fig, ax

    def legend(ax, handles, labels, loc="upper right", **kw):
        leg = ax.legend(handles, labels, loc=loc, fontsize=9.5, frameon=True, framealpha=0.95,
                        edgecolor=GRID, labelcolor=INK, handlelength=1.4, **kw)
        leg.get_frame().set_linewidth(0.8)

    def save(fig, name):
        fig.tight_layout()
        fig.savefig(out / name, dpi=130)
        print(f"wrote {out / name}")
        if not args.show:
            plt.close(fig)

    # 1. blocks per repository, sorted
    fig, ax = figure(f"Blocks per repository ({len(per_repo)} repositories, {thousands(n)} blocks)")
    counts = sorted(per_repo.values(), reverse=True)
    ax.bar(range(len(counts)), counts, width=1.0, color=BLUE, edgecolor="white", linewidth=0.3)
    handles = [Patch(color=BLUE)]
    labels = ["blocks of one repository"]
    if not args.repos:
        ax.axhline(args.cap, color=MUTED, linewidth=1, linestyle="--")
        handles.append(Line2D([], [], color=MUTED, linestyle="--"))
        labels.append(f"cap of {args.cap}: reached by {sum(c >= args.cap for c in counts)} repositories")
    handles += [blank, blank]
    labels += [f"median: {sorted(counts)[len(counts) // 2]} blocks",
               f"under 50 blocks: {sum(c < 50 for c in counts)} repositories"]
    legend(ax, handles, labels)
    ax.set_xlabel("repositories, most blocks first", color=MUTED, fontsize=10)
    ax.set_ylabel("blocks", color=MUTED, fontsize=10)
    ax.set_xlim(-0.5, len(counts) - 0.5)
    ax.set_ylim(0, max(counts) * 1.45)
    ax.set_xticks([])
    save(fig, "1_blocks_per_repo.png")

    # 2. resolution kind
    fig, ax = figure("How the developer resolved the conflict")
    kinds = Counter(b["resolution_kind"] for b in blocks)
    labels_k = [label for _, label in KINDS]
    values = [kinds[k] for k, _ in KINDS]
    bars = ax.barh(labels_k[::-1], values[::-1], color=[KIND_COLOURS[k] for k, _ in KINDS][::-1], height=0.6)
    for bar, v in zip(bars, values[::-1]):
        ax.text(bar.get_width() + n * 0.005, bar.get_y() + bar.get_height() / 2,
                f"{thousands(v)}  ({v / n:.0%})", va="center", fontsize=9.5, color=INK)
    one_side = kinds["left"] + kinds["right"]
    legend(ax, [blank, blank],
           [f"one side kept: {one_side / n:.0%} (a simple strategy can get these)",
            f"rewritten / combined: {kinds['other'] / n:.0%} (the hard cases)"],
           loc="upper center", bbox_to_anchor=(0.4, -0.13), ncol=2)
    ax.set_xlim(0, max(values) * 1.35)
    ax.set_xlabel("blocks", color=MUTED, fontsize=10)
    ax.xaxis.set_major_formatter(FuncFormatter(thousands))
    ax.grid(axis="y", visible=False)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    save(fig, "2_resolution_kind.png")

    # 3. resolution kind by file type (100 % stacked)
    fig, ax = figure("Resolution by kind of file", size=(9, 5))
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
    ax.set_xlabel("share of the file type's blocks", color=MUTED, fontsize=10)
    ax.xaxis.set_major_formatter(PercentFormatter(1.0, decimals=0))
    ax.set_xlim(0, 1)
    ax.legend(ncol=5, fontsize=9, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.14),
              labelcolor=INK, handlelength=1.2, columnspacing=1.2)
    ax.grid(axis="y", visible=False)
    save(fig, "3_kind_by_file_type.png")

    # 4. merge year
    fig, ax = figure("Year of the merge")
    years = Counter(int(b["merge_date"][:4]) for b in blocks if b["merge_date"])
    span = range(min(years), max(years) + 1)
    ax.bar([str(y) for y in span], [years[y] for y in span], color=BLUE, width=0.8)
    last3 = sum(v for y, v in years.items() if y >= max(years) - 2)
    legend(ax, [Patch(color=BLUE), blank, blank],
           ["blocks merged that year",
            f"{max(years) - 2}–{max(years)}: {last3 / n:.0%} of the blocks",
            "newest merges are mined first"], loc="upper left")
    ax.set_ylabel("blocks", color=MUTED, fontsize=10)
    ax.yaxis.set_major_formatter(FuncFormatter(thousands))
    ax.tick_params(axis="x", rotation=90)
    save(fig, "4_merge_year.png")

    # 5. prompt size
    fig, ax = figure("Prompt size (estimated tokens per block)")
    tokens = sorted(int(b["n_tokens"]) for b in blocks)
    ax.hist([min(t, 2000) for t in tokens], bins=range(0, 2051, 50), color=BLUE,
            edgecolor="white", linewidth=0.5)
    median = tokens[len(tokens) // 2]
    ax.axvline(median, color=INK, linewidth=1)
    over = sum(t >= 2000 for t in tokens)
    legend(ax, [Patch(color=BLUE), Line2D([], [], color=INK), blank, blank],
           ["blocks (last bar: 2 000 tokens or more)", f"median: {median} tokens",
            f"2 000 or more: {thousands(over)} blocks",
            f"total: {thousands(sum(tokens))} tokens, before the answers"])
    ax.set_xlabel("estimated prompt tokens", color=MUTED, fontsize=10)
    ax.set_ylabel("blocks", color=MUTED, fontsize=10)
    ax.yaxis.set_major_formatter(FuncFormatter(thousands))
    save(fig, "5_prompt_size.png")

    # 6. default branch
    fig, ax = figure("Where the merge happened")
    on = sum(b["on_default_branch"] == "True" for b in blocks)
    off = n - on
    bars = ax.bar(["default branch", "other branches"], [on, off], color=[BLUE, LIGHT_BLUE], width=0.5)
    for bar, v in zip(bars, [on, off]):
        ax.text(bar.get_x() + bar.get_width() / 2, bar.get_height() + n * 0.01,
                f"{thousands(v)}  ({v / n:.0%})", ha="center", fontsize=10, color=INK)
    legend(ax, [Patch(color=BLUE), Patch(color=LIGHT_BLUE)],
           ["default branch: the most reliable resolutions",
            "other branches: mostly pull requests, may have been reworked"], loc="upper left")
    ax.set_ylabel("blocks", color=MUTED, fontsize=10)
    ax.set_ylim(0, max(on, off) * 1.35)
    ax.yaxis.set_major_formatter(FuncFormatter(thousands))
    save(fig, "6_default_branch.png")

    if args.show:
        plt.show()


if __name__ == "__main__":
    main()
