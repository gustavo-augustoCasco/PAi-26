"""Runs the grid of grid.py: solve every block in every run, score, report.

    python solver.py

Writes to runs/<NAME>/ (never committed):
    summary.csv     one line per run: the metrics
    results.csv     one line per run and block: who solved it, how it was judged
    answers.jsonl   the same with the full answers (and the model's own reply, explanation included)
API answers are kept in runs/cache.jsonl: a stopped run resumes without paying twice.
"""
from __future__ import annotations

import csv
import json
from dataclasses import asdict
from pathlib import Path

import grid
from arch import Model, SansIA, Solver, load_key
from scoring import classify, summarize

RUNS = Path(__file__).resolve().parent / "runs"


def run_one(run: grid.Run, examples, model: Model, progress: bool = False) -> list[dict]:
    """One line per block: the solver's answer and its category."""
    solver = Solver(SansIA() if run.sans_ia else None, model)
    rows = []
    for i, ex in enumerate(examples, 1):
        solution = solver.solve(ex, run.model, run.prompt, run.lam)
        rows.append({**asdict(run), "id": ex.id, "repo": ex.repo, "resolution_kind": ex.resolution_kind,
                     "solved_by": solution.by, "rule": solution.rule,
                     "category": classify(solution.text, ex).category, "cost_usd": solution.cost,
                     "answer": solution.text, "reply": solution.reply})
        if progress:
            print(f"\r  {i}/{len(examples)} blocks", end="", flush=True)
    if progress:
        print()
    return rows


def summary_line(run: grid.Run, rows: list[dict]) -> dict:
    s = summarize([r["category"] for r in rows], run.lam)
    return {**asdict(run), "blocks": s["n"],
            "by_sans_ia": sum(r["solved_by"] == "sans_ia" for r in rows),
            "correct": s["correct"], "abstained": s["abstained"],
            "wrong": 1 - s["correct"] - s["abstained"] if s["n"] else 0.0,
            "precision": s["precision"], "net_score": s["net_score"],
            "cost_usd": round(sum(r["cost_usd"] for r in rows), 4)}


def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    runs = grid.runs()
    if any(run.model for run in runs):
        load_key()                           # stop now, not mid-run, if the key is missing
    examples = grid.blocks()
    print(f"{len(runs)} run(s) x {len(examples)} block(s)")
    out = RUNS / grid.NAME
    out.mkdir(parents=True, exist_ok=True)
    model = Model(cache=RUNS / "cache.jsonl")

    summary, rows = [], []
    try:
        for run in runs:
            print(f"model={run.model} prompt={run.prompt} lam={run.lam:g} sans_ia={run.sans_ia}")
            run_rows = run_one(run, examples, model, progress=True)
            rows += run_rows
            summary.append(summary_line(run, run_rows))
    except RuntimeError as exc:              # bad or expired key, no credits, unknown model...
        raise SystemExit(f"\n{exc}\nAnswers already received are in runs/cache.jsonl: "
                         "run again to resume.") from None

    write_csv(out / "summary.csv", summary, list(summary[0]))
    write_csv(out / "results.csv", rows, [c for c in rows[0] if c not in ("answer", "reply")])
    with open(out / "answers.jsonl", "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")

    def show(x):
        return "n/a" if x is None else f"{x:.3f}"
    print(f"\n{'model':34} {'prompt':11} {'lam':>4} {'sans_ia':>7} {'correct':>8} {'abstain':>8} "
          f"{'wrong':>6} {'precision':>9} {'net':>7}")
    for s in summary:
        print(f"{str(s['model']):34} {s['prompt']:11} {s['lam']:>4g} {str(s['sans_ia']):>7} "
              f"{s['correct']:>8.1%} {s['abstained']:>8.1%} {s['wrong']:>6.1%} "
              f"{show(s['precision']):>9} {show(s['net_score']):>7}")
    print(f"\n{model.calls} API call(s), ${model.cost:.4f}. Details in {out}")


if __name__ == "__main__":
    main()
