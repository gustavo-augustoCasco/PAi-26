"""Figures and walkthrough of the OpenMDAO/OpenMDAO demonstration.

Reads the runs written by evaluate.py into runs/openmdao/ (see demo/README.md) and writes
into demo/openmdao/:

    1_outcomes_baseline.png  how each block was settled, prompt "baseline"
    1_outcomes_v2.png        the same with prompt "v2"
    1_outcomes_v2plus.png    the same with prompt "v2+" (resolution only)
    2_net_score.png          net score of every pipeline vs the strategies without AI
    3_by_kind.png            share correct by what the developer did (kept left, right, both, other)
    4_cost.png               what each run cost on OpenRouter
    5_lambda.png             right / abstained / wrong when the prompt states λ = 2, 1.5, 1
    walkthrough.md           one block followed from the conflict to the verdict
    examples.md              more blocks, by outcome, with every model's answer

    python demo/openmdao_report.py          (from Front B/MergeSolver)
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt                              # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT))

from merge_resolver.data import ConflictDataset              # noqa: E402
from merge_resolver.prompts import build_prompt, full_answer   # noqa: E402
from merge_resolver.scoring import CORRECT, run_checks       # noqa: E402

REPO = "OpenMDAO/OpenMDAO"
RUNS = ROOT / "runs" / "openmdao"
OUT = HERE / "openmdao"
MODELS = [("haiku", "Haiku 5.5"), ("sonnet", "Sonnet 5.5"), ("opus", "Opus 5.5")]
PROMPTS = ["baseline", "v2", "v2plus"]
SHOWN = {"baseline": "baseline", "v2": "v2", "v2plus": "v2+"}           # names in figures and text
PROMPT_COLOURS = {"baseline": "#9dc8f7", "v2": "#257de0", "v2plus": "#0e3d7e"}
NO_AI = [("baseline_left", "keep left"), ("baseline_right", "keep right"),
         ("baseline_both", "keep both"), ("baseline_abstain", "abstain"),
         ("wordmerge_only", "word merge only")]

INK, MUTED, GRID, AXIS = "#191919", "#666666", "#e7e7e7", "#c2c2c2"
# How a block was settled. Right = green, wrong = red, by the word merge lighter and hatched.
OUTCOMES = [  # key, legend label, colour, hatch
    ("wm_ok", "word merge (no AI): right", "#7fd492", "///"),
    ("model_ok", "model: right", "#008a17", None),
    ("kept", "abstained (left to a human)", "#d4d4d4", None),
    ("model_wrong", "model: wrong", "#dc3c3d", None),
    ("wm_wrong", "word merge (no AI): wrong", "#f4a3a3", "///"),
    ("invalid", "model: unusable (invalid Python, context changed, bad format)", "#6a4ce2", None),
    ("cut", "model: answer cut off at the 2048-token limit", "#c5b9f6", "..."),
]
ANSWER_LIMIT = 2048   # --max-new-tokens of the runs
KIND_ORDER = ["left", "right", "both", "other", "base"]



def block_title(ex) -> str:
    """`file` · merge abc1234 · conflict n of the file in that merge (ids count from 0)."""
    _, sha, path, n = ex.id.rsplit(":", 3)
    return f"`{path}` · merge {sha[:7]} · conflict {int(n) + 1} in this file"

def rows_of(name: str) -> list[dict]:
    path = RUNS / f"{name}.rows.jsonl"
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def outcome(r: dict) -> str:
    c, wm = r["category"], r.get("solved_by") == "word_merge"
    if c in CORRECT:
        return "wm_ok" if wm else "model_ok"
    if c == "conflict_kept":
        return "kept"
    if c == "invalid":
        cut = (r.get("usage") or {}).get("completion_tokens", 0) >= ANSWER_LIMIT
        return "cut" if cut else "invalid"
    return "wm_wrong" if wm else "model_wrong"


def style(ax):
    for s in ("top", "right", "left"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(AXIS)
    ax.tick_params(colors=MUTED, length=0)
    ax.grid(axis="x", color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)


def outcome_figure(prompt: str, runs: dict):
    labels = [f"word merge + {label}" for _, label in MODELS]
    names = [f"{m}_{prompt}" for m, _ in MODELS]
    fig, ax = plt.subplots(figsize=(10, 3.4))
    for y, name in enumerate(names):
        counts = {k: 0 for k, *_ in OUTCOMES}
        for r in runs[name]:
            counts[outcome(r)] += 1
        left = 0
        for key, _, colour, hatch in OUTCOMES:
            n = counts[key]
            if not n:
                continue
            ax.barh(y, n, left=left, color=colour, hatch=hatch, edgecolor="white", linewidth=1.5,
                    height=0.7)
            if n >= 8:
                dark = colour in ("#008a17", "#dc3c3d", "#6a4ce2")
                ax.text(left + n / 2, y, str(n), ha="center", va="center", fontsize=9,
                        color="white" if dark else INK)
            left += n
    ax.set_yticks(range(len(names)), labels, fontsize=10, color=INK)
    ax.invert_yaxis()
    ax.set_xlim(0, 200)
    ax.set_xlabel(f"conflict blocks of {REPO} (200)", color=MUTED)
    style(ax)
    handles = [plt.Rectangle((0, 0), 1, 1, facecolor=c, hatch=h, edgecolor="white") for _, _, c, h in OUTCOMES]
    ax.legend(handles, [l for _, l, *_ in OUTCOMES], ncol=2, frameon=False, fontsize=9,
              loc="lower left", bbox_to_anchor=(0, 1.0), labelcolor=INK)
    ax.set_title(f'How each conflict was settled: prompt "{SHOWN[prompt]}"', loc="left", color=INK,
                 fontsize=12, pad=70)
    fig.tight_layout()
    fig.savefig(OUT / f"1_outcomes_{prompt}.png", dpi=150)
    plt.close(fig)


def net_score_figure(reports: dict):
    fig, ax = plt.subplots(figsize=(8, 4.2))
    for i, (m, label) in enumerate(MODELS):
        for j, p in enumerate(PROMPTS):
            v = reports[f"{m}_{p}"]["overall"]["net_score"]
            y = i + (j - 1) * 0.27
            ax.barh(y, v, height=0.25, color=PROMPT_COLOURS[p], label=f'prompt "{SHOWN[p]}"' if i == 0 else None)
            ax.text(v + (0.01 if v >= 0 else -0.01), y, f"{v:+.2f}", va="center",
                    ha="left" if v >= 0 else "right", fontsize=9, color=INK)
    for name, label, ls in [("baseline_left", "keep left", ":"), ("wordmerge_only", "word merge only", "--")]:
        v = reports[name]["overall"]["net_score"]
        ax.axvline(v, color=MUTED, linestyle=ls, linewidth=1)
        ax.text(v, -0.75, f"{label} {v:+.2f}", ha="center", fontsize=8, color=MUTED)
    ax.axvline(0, color=AXIS, linewidth=1)
    ax.set_yticks(range(len(MODELS)), [l for _, l in MODELS], color=INK)
    ax.invert_yaxis()
    ax.set_ylim(len(MODELS) - 0.4, -1.0)
    ax.set_xlabel("net score = (right − 2 × wrong) / 200   ·   abstaining on everything scores 0",
                  color=MUTED, fontsize=9)
    style(ax)
    ax.legend(frameon=False, fontsize=9, loc="lower left", labelcolor=INK)
    ax.set_title("Net score: word merge, then model", loc="left", color=INK, fontsize=12)
    fig.tight_layout()
    fig.savefig(OUT / "2_net_score.png", dpi=150)
    plt.close(fig)


def by_kind_figure(runs: dict):
    kinds = [k for k in KIND_ORDER                      # leave out kinds with too few blocks to show
             if sum(r["resolution_kind"] == k for r in runs["baseline_left"]) >= 5]
    totals = {k: sum(r["resolution_kind"] == k for r in runs["baseline_left"]) for k in kinds}
    fig, axes = plt.subplots(1, len(PROMPTS), figsize=(14, 3.6), sharey=True)
    colours = ["#257de0", "#f47230", "#00b894"]
    for ax, p in zip(axes, PROMPTS):
        for i, (m, label) in enumerate(MODELS):
            share = [sum(r["resolution_kind"] == k and r["category"] in CORRECT for r in runs[f"{m}_{p}"])
                     / totals[k] for k in kinds]
            xs = [x + (i - 1) * 0.26 for x in range(len(kinds))]
            ax.bar(xs, share, width=0.24, color=colours[i], label=label)
        ax.set_xticks(range(len(kinds)), [f"{k}\n({totals[k]} blocks)" for k in kinds], color=INK, fontsize=9)
        ax.set_title(f'prompt "{SHOWN[p]}"', loc="left", color=INK, fontsize=11)
        ax.set_ylim(0, 1)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.spines["left"].set_color(AXIS)
        ax.spines["bottom"].set_color(AXIS)
        ax.tick_params(colors=MUTED, length=0)
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
    axes[0].yaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    axes[0].set_ylabel("right (word merge + model)", color=MUTED)
    axes[-1].legend(frameon=False, fontsize=9, labelcolor=INK)
    fig.suptitle("Share right, by what the developer did", x=0.01, ha="left", color=INK, fontsize=12)
    fig.tight_layout()
    fig.savefig(OUT / "3_by_kind.png", dpi=150)
    plt.close(fig)


def cost_figure(reports: dict):
    fig, ax = plt.subplots(figsize=(8, 3.8))
    for i, (m, label) in enumerate(MODELS):
        for j, p in enumerate(PROMPTS):
            u = reports[f"{m}_{p}"]["usage"]
            y = i + (j - 1) * 0.27
            ax.barh(y, u["cost"], height=0.25, color=PROMPT_COLOURS[p],
                    label=f'prompt "{SHOWN[p]}"' if i == 0 else None)
            ax.text(u["cost"], y, f"  ${u['cost']:.2f}   ({u['prompt_tokens'] / 1000:.0f}k in, "
                    f"{u['completion_tokens'] / 1000:.0f}k out)", va="center", fontsize=8, color=INK)
    ax.set_yticks(range(len(MODELS)), [l for _, l in MODELS], color=INK)
    ax.invert_yaxis()
    ax.set_xlabel("US dollars charged by OpenRouter for the blocks sent to the model", color=MUTED, fontsize=9)
    style(ax)
    ax.set_xlim(0, max(r["usage"]["cost"] for r in reports.values() if "usage" in r) * 1.9)
    ax.legend(frameon=False, fontsize=9, loc="upper right", labelcolor=INK)
    ax.set_title("Cost of each run", loc="left", color=INK, fontsize=12)
    fig.tight_layout()
    fig.savefig(OUT / "4_cost.png", dpi=150)
    plt.close(fig)


LAMBDAS = ["2", "1.5", "1"]


def lambda_figure(runs_dir: Path):
    """Clear-wording runs: does the model answer more when a mistake costs less?"""
    parts = [("right", "#008a17", "right (word merge + model)"), ("abstained", "#d4d4d4", "abstained"),
             ("wrong", "#dc3c3d", "wrong (incl. the 12 of the word merge)"), ("unusable", "#6a4ce2", "unusable")]
    fig, axes = plt.subplots(2, len(MODELS), figsize=(11, 5.4), sharex=True, sharey=True)
    for r_i, p in enumerate(("v2", "v2plus")):
        for c_i, (m, label) in enumerate(MODELS):
            ax = axes[r_i][c_i]
            for y, lam in enumerate(LAMBDAS):         # λ = 2 at the top
                y = len(LAMBDAS) - 1 - y
                path = runs_dir / f"{m}_{p}_clear_lam{lam}.rows.jsonl"
                if not path.exists():
                    continue
                rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
                counts = {"right": sum(r["category"] in CORRECT for r in rows),
                          "abstained": sum(r["category"] == "conflict_kept" for r in rows),
                          "wrong": sum(r["category"] == "different" for r in rows),
                          "unusable": sum(r["category"] == "invalid" for r in rows)}
                left = 0
                for key, colour, _ in parts:
                    n = counts[key]
                    ax.barh(y, n, left=left, color=colour, edgecolor="white", linewidth=1.2, height=0.7)
                    if n >= 14:
                        ax.text(left + n / 2, y, str(n), ha="center", va="center", fontsize=8,
                                color="white" if key in ("right", "wrong", "unusable") else INK)
                    left += n
            ax.set_yticks(range(len(LAMBDAS)), [f"λ = {l}" for l in reversed(LAMBDAS)], color=INK, fontsize=9)
            ax.set_xlim(0, 200)
            style(ax)
            if r_i == 0:
                ax.set_title(label, color=INK, fontsize=11)
            if c_i == 0:
                ax.set_ylabel(f'prompt "{SHOWN[p]}"', color=INK, fontsize=10)
    handles = [plt.Rectangle((0, 0), 1, 1, facecolor=c) for _, c, _ in parts]
    fig.legend(handles, [l for *_, l in parts], ncol=4, frameon=False, fontsize=9,
               loc="upper left", bbox_to_anchor=(0.01, 0.95), labelcolor=INK)
    fig.suptitle("When the prompt says a mistake costs λ points: blocks right, abstained, wrong (of 200)",
                 x=0.01, ha="left", color=INK, fontsize=12)
    fig.supxlabel("word merge + model, clear wording of the cost; λ also used in the score", color=MUTED,
                  fontsize=9)
    fig.tight_layout(rect=(0, 0, 1, 0.9))
    fig.savefig(OUT / "5_lambda.png", dpi=150)
    plt.close(fig)


# --------------------------------------------------------------------------
# Walkthrough and examples
# --------------------------------------------------------------------------

def fence(text: str, lang: str = "python") -> str:
    ticks = "````" if "```" in text else "```"
    return f"{ticks}{lang}\n{text}\n{ticks}"


CATEGORY_TEXT = {
    "text_identical": "right: exactly the developer's text",
    "normalized_identical": "right: same code, only comments or spacing differ",
    "ast_identical": "right: same syntax tree",
    "conflict_kept": "abstained: returned the conflict unchanged",
    "different": "wrong: valid, but not what the developer did",
    "invalid": "unusable: no single code block, context changed, invalid Python or markers left",
}


def verdict(r: dict) -> str:
    if outcome(r) == "cut":
        return f"unusable: the answer was cut off at the {ANSWER_LIMIT}-token limit"
    return CATEGORY_TEXT[r["category"]]


def answer_section(r: dict, ex, prompt: str = "v2") -> list[str]:
    c = run_checks(full_answer(r["response"], ex, prompt), ex)
    checks = (f"one code block: {'yes' if c.one_block else 'no'} · context unchanged: "
              f"{'yes' if c.context_ok else 'no'} · valid Python: "
              f"{'n/a' if c.syntax_ok is None else 'yes' if c.syntax_ok else 'no'}")
    return [f"Checks: {checks}", "", f"Verdict: **{verdict(r)}**", ""]


def walkthrough(ex, runs: dict, model: str, label: str) -> str:
    r = next(r for r in runs[f"{model}_v2"] if r["id"] == ex.id)
    system, user = build_prompt(ex, "v2")
    r2 = next(r for r in runs[f"{model}_v2plus"] if r["id"] == ex.id)
    system2, _ = build_prompt(ex, "v2plus")
    head2 = system2.split("\n\nAnswer format:")[1]
    lines = [
        f"# Walkthrough: one conflict of {REPO}, step by step", "",
        "*Generated by `demo/openmdao_report.py`.*", "",
        f"Block `{ex.id}`, from the merge <{ex.meta.get('merge_url', '')}>.",
        f"The developer's resolution kind: **{ex.resolution_kind}**.", "",
        "## 1. The conflict", "",
        "Git could not merge these lines. Between the markers: the version of the branch being "
        "merged into (left), the common ancestor (base) and the incoming branch (right).", "",
        "| left | base | right |", "| --- | --- | --- |",
        "| " + " | ".join("<br>".join(f"`{l}`" if l.strip() else "" for l in side).replace("|", "\\|")
                         or "*(empty)*" for side in (ex.left, ex.base, ex.right)) + " |", "",
        "## 2. Step 1, without AI: word-level merge", "",
        "Both sides changed the same or adjacent words, so the word-level merge gives up and the "
        "block goes to the model.", "",
        "## 3. What the model receives (prompt v2)", "",
        "System message (the same for every block):", "", fence(system, "text"), "",
        "User message:", "", fence(user, "text"), "",
        f"## 4. What {label} answered", "", r["response"], "",
        "## 5. Automatic checks and comparison with the developer", "",
        *answer_section(r, ex),
        "The developer's committed version of the snippet:", "", fence(ex.reference), "",
        "## 6. The same block with prompt v2+ (resolution only)", "",
        "Prompt v2+ is v2 with a different answer format: the model writes only the lines that "
        "replace the conflict, not the whole snippet. The program puts the context back before "
        "checking, so the verdict is comparable. The system message ends with:", "",
        fence("Answer format:" + head2, "text"), "",
        f"{label} answered:", "", r2["response"], "",
        *answer_section(r2, ex, "v2plus"),
        f"Answer length: {r2['usage'].get('completion_tokens', '?')} tokens with v2+, "
        f"{r['usage'].get('completion_tokens', '?')} with v2.", "",
        "## 7. The same block with the other models and prompts", "",
        "| model | " + " | ".join(f"prompt {SHOWN[p]}" for p in PROMPTS) + " |",
        "| --- |" + " --- |" * len(PROMPTS),
    ]
    for m, lab in MODELS:
        short = {"wm_ok": "right (word merge)", "model_ok": "right", "kept": "abstained", "model_wrong": "wrong",
                 "wm_wrong": "wrong (word merge)", "invalid": "unusable", "cut": "cut off"}
        cells = [short[outcome(next(x for x in runs[f"{m}_{p}"] if x["id"] == ex.id))] for p in PROMPTS]
        lines.append(f"| {lab} | " + " | ".join(cells) + " |")
    return "\n".join(lines) + "\n"


def examples(data: dict, runs: dict, picks: dict[str, list[str]]) -> str:
    out = [f"# More examples from {REPO}", "", "*Generated by `demo/openmdao_report.py`.* "
           "Blocks chosen from the prompt v2 results. For each block: the conflict, the developer's "
           "resolution, then each model's answer and verdict with prompts v2 and v2+.", ""]
    for title, ids in picks.items():
        out += [f"## {title}", ""]
        for i in ids:
            ex = data[i]
            out += [f"### {block_title(ex)}", "",
                    f"Merge <{ex.meta.get('merge_url', '')}> · developer kept: **{ex.resolution_kind}**", "",
                    "Conflict:", "", fence("\n".join(ex.snippet.split("\n"))), "",
                    "Developer's resolution (the lines that replace the conflict):", "",
                    fence("\n".join(ex.resolution) or "# (nothing: the conflict was deleted)"), ""]
            for m, lab in MODELS:
                for p in ("v2", "v2plus"):
                    r = next(x for x in runs[f"{m}_{p}"] if x["id"] == i)
                    out += [f"**{lab}, prompt {SHOWN[p]}**: {verdict(r)}", "",
                            "<details><summary>answer</summary>", "", r["response"], "", "</details>", ""]
    return "\n".join(out)


def results(reports: dict, runs: dict) -> str:
    """One page: what was run, the numbers, the figures."""
    def row(name, label, cost=True):
        o, t, n = (reports[name][k] for k in ("overall", "trivial", "non_trivial"))
        cut = sum(outcome(r) == "cut" for r in runs[name])
        c = f"${reports[name]['usage']['cost']:.2f}" if cost and "usage" in reports[name] else "free"
        return (f"| {label} | {o['correct']:.0%} | {o['abstained']:.0%} | "
                f"{o['precision'] or 0:.0%} | {o['net_score']:+.2f} | "
                f"{t['correct']:.0%} / {n['correct']:.0%} | {cut} | {c} |")
    lines = [f"# Results on {REPO}", "", "*Generated by `demo/openmdao_report.py`.*", "",
             f"200 conflict blocks of {REPO}. Each block goes first through the word-level merge "
             "(no AI); the 158 it cannot merge go to the model. Three prompts: **baseline** (the "
             "original instruction), **v2** (system message explaining diff3, cost of a wrong answer "
             "stated, file path, short explanation before the code) and **v2+** (v2, but the model "
             "returns only the lines that replace the conflict).", "",
             "| method | right | left to a human | precision | net score | right: kept one side / other | cut off | cost |",
             "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for name, label in NO_AI:
        if name != "baseline_abstain":
            lines.append(row(name, f"{label} (no AI)", cost=False))
    for m, lab in MODELS:
        for p in PROMPTS:
            lines.append(row(f"{m}_{p}", f"word merge + {lab}, prompt {SHOWN[p]}"))
    lines += ["", "**Right**: same code as the developer committed. **Left to a human**: the conflict is "
              "returned unchanged (abstention). **Precision**: right among the blocks answered. "
              "**Net score** = (right − 2 × wrong) / 200; abstaining on everything scores 0. "
              "**Kept one side / other**: right among the blocks where the developer kept one side as is "
              "(113) and among the others (87). **Cut off**: answers stopped at the 2048-token limit.", ""]
    lines += [f"![outcomes, prompt {SHOWN[p]}](1_outcomes_{p}.png)" for p in PROMPTS]
    lines += ["", "![net score](2_net_score.png)", "", "![by kind](3_by_kind.png)", "",
              "![cost](4_cost.png)", ""]
    grid = ROOT / "experiments" / "results.csv"
    if grid.exists():
        import csv
        with open(grid, newline="", encoding="utf-8") as f:
            res = [r for r in csv.DictReader(f)]
        pct = lambda x: f"{float(x):.0%}" if x else ""
        lines += ["## The cost of a mistake (λ): grid of experiments", "",
                  "From `experiments/grid.csv` and `experiments/results.csv`. **Wording**: *original* = "
                  "\"a wrong resolution costs twice as much as no resolution\"; *clear* = \"a right resolution "
                  "earns 1 point, a wrong one loses λ points, and returning the snippet unchanged scores 0\". "
                  "The prompt baseline never mentions the cost: only its score changes with λ. Net scores "
                  "are comparable only for the same λ.", "",
                  "| prompt | wording | λ | model | right | abstained | wrong | precision | net score | cost |",
                  "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
        for r in res:
            wording = "—" if r["prompt"] == "baseline" else ("clear" if r["prompt_lambda"] else "original")
            lines.append(f"| {SHOWN[r['prompt']]} | {wording} | {r['score_lambda']} | {r['model']} | "
                         f"{pct(r['right'])} | {pct(r['abstained'])} | {pct(r['wrong'])} | "
                         f"{pct(r['precision'])} | {float(r['net_score']):+.2f} | ${float(r['cost_usd']):.2f} |")
        lines += ["", "![lambda](5_lambda.png)", ""]
    return "\n".join(lines)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    names = [n for n, _ in NO_AI] + [f"{m}_{p}" for m, _ in MODELS for p in PROMPTS]
    runs = {n: rows_of(n) for n in names}
    reports = {n: json.loads((RUNS / f"{n}.json").read_text()) for n in names}
    for p in PROMPTS:
        outcome_figure(p, runs)
    net_score_figure(reports)
    by_kind_figure(runs)
    cost_figure(reports)
    lambda_figure(RUNS)

    (OUT / "results.md").write_text(results(reports, runs), encoding="utf-8")

    data = {e.id: e for e in ConflictDataset(str(ROOT.parent / "dataset" / "blocks_*.jsonl"),
                                             repos={REPO}).examples}
    v2 = {m: {r["id"]: r for r in runs[f"{m}_v2"]} for m, _ in MODELS}
    model_ids = [i for i in data if v2["opus"][i]["solved_by"] == "model"]

    def cats(i):
        return [v2[m][i]["category"] for m, _ in MODELS]

    # Walkthrough: a non-trivial block every model got right with v2, short enough to read.
    size = lambda i: len(data[i].snippet)
    good = [i for i in model_ids if all(c in CORRECT for c in cats(i))]
    good_nt = [i for i in good if data[i].resolution_kind not in ("left", "right")] or good
    pick = min(good_nt, key=size)
    (OUT / "walkthrough.md").write_text(walkthrough(data[pick], runs, "opus", "Opus 5.5"), encoding="utf-8")

    picks = {
        "Every model right": sorted(good_nt, key=size)[1:4],
        "Opus right, Haiku wrong": sorted((i for i in model_ids if cats(i)[2] in CORRECT
                                           and cats(i)[0] in ("different", "invalid")), key=size)[:3],
        "Models abstained": sorted((i for i in model_ids if cats(i).count("conflict_kept") >= 2), key=size)[:3],
        "Every model wrong": sorted((i for i in model_ids if all(c == "different" for c in cats(i))), key=size)[:3],
        "Unusable answers (not cut off)": sorted((i for i in model_ids if any(
            outcome(v2[m][i]) == "invalid" for m, _ in MODELS)), key=size)[:3],
    }
    picks = {k: v for k, v in picks.items() if v}
    (OUT / "examples.md").write_text(examples(data, runs, picks), encoding="utf-8")
    print(f"walkthrough block: {pick}")
    for k, v in picks.items():
        print(f"{k}: {len(v)}")


if __name__ == "__main__":
    main()
