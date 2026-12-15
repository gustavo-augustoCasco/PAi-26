"""Run the grid of experiments listed in experiments/grid.csv, then score them all.

grid.csv has one row per configuration (open it in Excel; add rows to test more):

    repos           repositories, comma-separated (as in --repos)
    word_merge      yes / no: word-level merge without AI before the model
    prompt          baseline, v2 or v2plus (v2+)
    prompt_lambda   empty: original wording of the prompt; a number: the prompt states
                    "a wrong answer loses <that many> points" (only v2 and v2plus use it)
    score_lambda    λ of the net score: (right − λ × wrong) / total
    model           short name; model_id: the OpenRouter model ID
    run             name of the answer files in runs/<folder>/ (rows sharing the same prompt,
                    wording and model share it: changing only score_lambda costs nothing)
    status          written by this script: done, or to run

    python experiments/run_grid.py --dry-run     list what would be sent to the API
    python experiments/run_grid.py --jobs 6      run what is missing (6 runs at a time), score all
    python experiments/run_grid.py --match clear only the runs whose name contains "clear"

Scores go to experiments/results.csv, one line per configuration.
"""
from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent                      # Front B/MergeSolver
sys.path.insert(0, str(ROOT))

from merge_resolver.evaluate import TRIVIAL      # noqa: E402
from merge_resolver.scoring import summarize     # noqa: E402

GRID, RESULTS = HERE / "grid.csv", HERE / "results.csv"
RUNS = ROOT / "runs" / "openmdao"


def read_grid() -> list[dict]:
    with open(GRID, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_csv(path: Path, rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def answers(row: dict) -> Path:
    return RUNS / f"{row['run']}.rows.jsonl"


def command(row: dict) -> list[str]:
    cmd = [sys.executable, "-u", "-m", "merge_resolver.evaluate", "--model", f"api:{row['model_id']}",
           "--prompt", row["prompt"], "--repos", row["repos"], "--lam", row["score_lambda"],
           "--cache", str(RUNS / f"cache_{row['run']}.jsonl"), "--out", str(RUNS / f"{row['run']}.json")]
    if row["prompt_lambda"]:
        cmd += ["--prompt-lambda", row["prompt_lambda"]]
    if row["word_merge"] == "yes":
        cmd.append("--word-merge")
    return cmd


def run_one(row: dict) -> str:
    (RUNS / "logs").mkdir(parents=True, exist_ok=True)
    with open(RUNS / "logs" / f"{row['run']}.log", "w", encoding="utf-8") as log:
        done = subprocess.run(command(row), cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
    return f"{row['run']}: {'done' if done.returncode == 0 else 'FAILED, see runs/openmdao/logs'}"


def score(row: dict) -> dict:
    rows = [json.loads(l) for l in answers(row).read_text(encoding="utf-8").splitlines() if l.strip()]
    lam = float(row["score_lambda"])
    o = summarize([r["category"] for r in rows], lam)
    t = summarize([r["category"] for r in rows if r["resolution_kind"] in TRIVIAL], lam)
    n = summarize([r["category"] for r in rows if r["resolution_kind"] not in TRIVIAL], lam)
    usage = [r.get("usage") or {} for r in rows]
    fmt = lambda x: "" if x is None else round(x, 4)
    return {
        "prompt": row["prompt"], "prompt_lambda": row["prompt_lambda"], "score_lambda": row["score_lambda"],
        "model": row["model"], "blocks": o["n"],
        "right": fmt(o["correct"]), "abstained": fmt(o["abstained"]),
        "wrong": fmt(1 - o["correct"] - o["abstained"]), "precision": fmt(o["precision"]),
        "net_score": fmt(o["net_score"]),
        "right_kept_one_side": fmt(t["correct"]), "right_other": fmt(n["correct"]),
        "cut_off": sum(r["category"] == "invalid" and u.get("completion_tokens", 0) >= 2048
                       for r, u in zip(rows, usage)),
        "cost_usd": round(sum(u.get("cost", 0) for u in usage), 4),
        "run": row["run"],
    }


def main():
    ap = argparse.ArgumentParser(description="Run what is missing in experiments/grid.csv, then score it all.")
    ap.add_argument("--jobs", type=int, default=6, help="runs at the same time (default 6)")
    ap.add_argument("--dry-run", action="store_true", help="only list the runs that would call the API")
    ap.add_argument("--rescore", action="store_true",
                    help="redo every finished run from its cache (no API call, free), e.g. after a "
                         "change in the scoring")
    ap.add_argument("--match", help="only start runs whose name contains this text (e.g. clear)")
    args = ap.parse_args()

    grid = read_grid()
    todo = {}
    for row in grid:
        if (args.rescore and answers(row).exists() and row["prompt"] != "baseline"
                and row["run"] not in todo and (not args.match or args.match in row["run"])):
            todo[row["run"]] = row          # every answer is in the cache: nothing is paid again
        if (not answers(row).exists() and row["run"] not in todo
                and (not args.match or args.match in row["run"])):
            todo[row["run"]] = row
    print(f"{len(grid)} configurations, {len(todo)} runs to do")
    for row in todo.values():
        print("  " + " ".join(command(row)[3:]))
    if args.dry_run:
        return
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for message in pool.map(run_one, todo.values()):
            print(message, flush=True)

    for row in grid:
        row["status"] = "done" if answers(row).exists() else "to run"
    write_csv(GRID, grid)
    results = [score(row) for row in grid if row["status"] == "done"]
    if results:
        write_csv(RESULTS, results)
        print(f"scores of {len(results)} configurations in {RESULTS}")


if __name__ == "__main__":
    main()
