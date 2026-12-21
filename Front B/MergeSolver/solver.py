"""Runs the grid of grid.py: solve every block in every run, score, report.

    python solver.py --dry-run      what the grid would send and cost (free, no key needed)
    python solver.py                the paid run, within grid.MAX_USD and grid.MAX_CALLS

Three steps:
    1. plan   the unique requests the grid needs. A prompt that does not mention lambda is the
              same request at every lambda: asked once. Answers already in the cache are not asked.
    2. fetch  the requests, in parallel, each one's worst case reserved against the budget first.
              When the next request might not fit, the run stops cleanly.
    3. score  every run from the cache. A block whose answer never came is "not_run" and left out
              of the metrics, never counted as wrong.

Writes to runs/<NAME>/ (never committed):
    estimate.csv    per model: requests, expected and worst-case cost
    summary.csv     one line per run: the metrics
    results.csv     one line per run and block: who solved it, how it was judged
    answers.jsonl   the same with the full answers (and the model's own reply, explanation included)
    status.json     spent, calls, whether the run is complete, errors per model
    cascade.csv     combinations of models (fallback, agreement, escalation, vote) scored from
                    the same answers, at no extra cost (cascade.py)
    routing.csv     a cheap model first, a stronger one only where its answer looks unsafe (routing.py)
    summary.md      the main tables, readable on a phone (also shown on the GitHub Actions run page)
API answers are kept in runs/cache.jsonl: a stopped run resumes without paying twice.
"""
from __future__ import annotations

import argparse
import csv
import json
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from pathlib import Path

import cascade
import grid
import routing
from arch import PROMPTS, Model, SansIA, as_snippet, build_prompt, fenced, load_key, split_variant
from budget import Budget, BudgetExceeded, approx_tokens, fetch_catalog, key_status
from scoring import classify, summarize

RUNS = Path(__file__).resolve().parent / "runs"
SAFETY_USD = 0.25          # kept unused on the key, for requests OpenRouter is still counting


# --------------------------------------------------------------------------
# 1. plan
# --------------------------------------------------------------------------

def final_rules() -> SansIA:
    """The rules whose answer is final: the model is not asked."""
    return SansIA(getattr(grid, "RULES", SansIA.DEFAULT))


def hint_model() -> str | None:
    """The rules that only suggest, scored as one more (free, instant) model."""
    hints = getattr(grid, "HINTS", ())
    return "rule/" + "+".join(hints) if hints else None


def hint_runs(runs: list[grid.Run]) -> list[grid.Run]:
    name = hint_model()
    if name is None:
        return []
    combos = sorted({(r.prompt, r.lam) for r in runs if r.model and r.sans_ia})
    return [grid.Run(name, prompt, lam, True) for prompt, lam in combos]


def plan(runs: list[grid.Run], examples, model: Model) -> dict[str, dict]:
    """The unique requests the grid needs: {cache key: request}."""
    sans_ia = final_rules()
    needs_model = [ex for ex in examples if not sans_ia.rule(ex)]
    requests = {}
    for run in runs:
        if run.model is None:
            continue
        for ex in (needs_model if run.sans_ia else examples):
            messages = build_prompt(run.prompt, ex, run.lam)
            requests.setdefault(model.key(run.model, messages),
                                {"model": run.model, "messages": messages, "ex": ex, "prompt": run.prompt})
    return requests


THINKING_GUESS = {"low": 800, "high": 3000}      # tokens, before any measurement


def expected_answer_tokens(request: dict) -> int:
    """A guess of the answer's length: the snippet back, or only the lines that replace the
    conflict (`answer: lines`), plus the explanation the v2 prompts ask for."""
    ex, prompt = request["ex"], request["prompt"]
    if PROMPTS[prompt]["answer"] == "lines":
        tokens = approx_tokens("\n".join(ex.left + ex.right)) // 2
    else:
        tokens = approx_tokens(ex.snippet)
    if PROMPTS[prompt]["system"]:
        tokens += 100
    return tokens


def estimate(requests: dict[str, dict], model: Model) -> list[dict]:
    """Per model: requests to send, expected cost, and the cost if every answer were as long as allowed."""
    table = defaultdict(lambda: {"requests": 0, "expected_usd": 0.0, "worst_case_usd": 0.0})
    for request in requests.values():
        model_id, options = split_variant(request["model"])
        price = model.catalog[model_id]
        prompt_tokens = sum(approx_tokens(m["content"]) for m in request["messages"])
        answer = min(expected_answer_tokens(request), model.max_tokens) + THINKING_GUESS.get(options.get("effort"), 0)
        line = table[request["model"]]
        line["requests"] += 1
        line["expected_usd"] += price.cost(prompt_tokens, answer)
        line["worst_case_usd"] += model.worst_case(request["model"], request["messages"])
    return [{"model": m, **{k: round(v, 4) if isinstance(v, float) else v for k, v in t.items()}}
            for m, t in table.items()]


# --------------------------------------------------------------------------
# 2. fetch
# --------------------------------------------------------------------------

def interleave(requests: dict[str, dict]) -> list[str]:
    """Request keys taking each model in turn, so a stop leaves every model with some answers."""
    by_model = defaultdict(list)
    for key, request in requests.items():
        by_model[request["model"]].append(key)
    order, queues = [], list(by_model.values())
    while any(queues):
        for queue in queues:
            if queue:
                order.append(queue.pop(0))
    return order


def fetch(requests: dict[str, dict], model: Model, workers: int, progress: bool = True) -> dict:
    """Ask every request not yet in the cache. Returns the status of the fetch."""
    stop = threading.Event()
    lock = threading.Lock()
    status = {"stopped_by": None, "model_errors": {}, "answered": 0}
    order = interleave(requests)

    def one(key: str) -> None:
        request = requests[key]
        if stop.is_set() or request["model"] in status["model_errors"]:
            return
        try:
            model.ask(request["model"], request["messages"])
        except BudgetExceeded as exc:
            with lock:
                status["stopped_by"] = status["stopped_by"] or str(exc)
            stop.set()
            return
        except RuntimeError as exc:     # this model refuses (unknown ID, no credits for it...): skip it
            with lock:
                status["model_errors"].setdefault(request["model"], str(exc)[:300])
            return
        with lock:
            status["answered"] += 1
            done = status["answered"]
        if progress and (done % 100 == 0 or done == len(order)):
            spent = model.budget.spent if model.budget else model.cost
            print(f"  {done}/{len(order)} answers, ${spent:.4f} spent", flush=True)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(one, order))
    return status


# --------------------------------------------------------------------------
# 3. score
# --------------------------------------------------------------------------

def score(runs: list[grid.Run], examples, model: Model) -> list[dict]:
    """One line per run and block, from SansIA and the cache only: nothing is sent here.

    With grid.HINTS, one more run per prompt and lambda: the model "rule/<hints>", whose answer
    is the hint rule's where it applies, an abstention elsewhere. It costs nothing and takes no time.
    """
    sans_ia = final_rules()
    rules = [sans_ia.rule(ex) for ex in examples]
    hints = SansIA(getattr(grid, "HINTS", ()))
    hinted = [hints.rule(ex) if found is None else None for ex, found in zip(examples, rules)]
    rows = []
    for run in runs + hint_runs(runs):
        for ex, rule_found, hint in zip(examples, rules, hinted):
            found = rule_found if run.sans_ia else None
            reply, paid, seconds = "", 0.0, 0.0
            if found is not None:
                by, rule, answer = "sans_ia", found[0], fenced(ex.resolved(found[1]))
            elif run.model == hint_model():
                by, rule = "hint", hint[0] if hint else ""
                answer = fenced(ex.resolved(hint[1])) if hint else fenced(ex.snippet)
            elif run.model is None:
                by, rule, answer = "nobody", "", fenced(ex.snippet)
            else:
                messages = build_prompt(run.prompt, ex, run.lam)
                reply, paid = model.cached(run.model, messages), model.paid(run.model, messages)
                seconds = model.seconds(run.model, messages)
                by, rule = ("model", "") if reply is not None else ("not_run", "")
                answer = as_snippet(reply, ex, run.prompt) if reply is not None else ""
                reply = reply or ""
            category = classify(answer, ex).category if by != "not_run" else "not_run"
            rows.append({**asdict(run), "id": ex.id, "repo": ex.repo, "resolution_kind": ex.resolution_kind,
                         "solved_by": by, "rule": rule, "category": category, "cost_usd": paid,
                         "seconds": seconds,
                         "shape": routing.shape(answer, ex) if by != "not_run" else "",
                         "answer_id": routing.answer_id(answer, category),
                         "answer": answer, "reply": reply})
    return rows


def summary_line(run: grid.Run, rows: list[dict]) -> dict:
    scored = [r for r in rows if r["category"] != "not_run"]
    s = summarize([r["category"] for r in scored], run.lam)
    return {**asdict(run), "blocks": s["n"], "not_run": len(rows) - len(scored),
            "by_sans_ia": sum(r["solved_by"] == "sans_ia" for r in scored),
            "correct": s["correct"], "abstained": s["abstained"],
            "wrong": 1 - s["correct"] - s["abstained"] if s["n"] else 0.0,
            "precision": s["precision"], "net_score": s["net_score"],
            "cost_usd": round(sum(r.get("cost_usd", 0.0) for r in scored), 6),
            "mean_seconds": _mean([r.get("seconds") for r in scored if r["solved_by"] == "model"]),
            "p90_seconds": _quantile([r.get("seconds") for r in scored if r["solved_by"] == "model"], 0.9)}


def _known(values) -> list[float]:
    return sorted(v for v in values if v is not None)


def _mean(values) -> float | None:
    known = _known(values)
    return round(sum(known) / len(known), 3) if known else None


def _quantile(values, q: float) -> float | None:
    known = _known(values)
    return round(known[min(len(known) - 1, int(q * len(known)))], 3) if known else None


# --------------------------------------------------------------------------
# reports
# --------------------------------------------------------------------------

def write_csv(path: Path, rows: list[dict], columns: list[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def _pct(x) -> str:
    return "" if x is None else f"{x:.1%}"


def _sec(x) -> str:
    return "-" if x is None else f"{x:.1f}"


def _num(x) -> str:
    return "n/a" if x is None else f"{x:+.3f}"


def markdown(status: dict, estimate_rows: list[dict], summary: list[dict]) -> str:
    out = [f"## Merge grid `{grid.NAME}`", ""]
    if status.get("dry_run"):
        out += ["**Dry run**: nothing was sent, no key was used.", ""]
    else:
        state = "complete" if status["complete"] else "**incomplete**"
        out += [f"Run {state}: ${status['spent_usd']:.4f} spent of ${status['max_usd']:.2f}, "
                f"{status['calls']} calls (cap {status['max_calls']}). "
                f"All the answers in the cache cost ${status['cache_paid_usd']:.4f} in total.", ""]
        if status.get("stopped_by"):
            out += [f"Stopped: {status['stopped_by']}. Blocks without an answer are `not_run`, "
                    "left out of the metrics. Run again to continue from the cache.", ""]
        for m, err in status.get("model_errors", {}).items():
            out += [f"- `{m}` failed and was skipped: {err}"]
        if status.get("model_errors"):
            out += [""]
    out += [f"{status['blocks']} blocks, {status['runs']} runs, {status['requests_total']} distinct requests "
            f"({status['requests_cached']} already in the cache).", "",
            "| Model | Requests | Expected $ | Worst case $ |", "| --- | ---: | ---: | ---: |"]
    for e in estimate_rows:
        out += [f"| `{e['model']}` | {e['requests']} | {e['expected_usd']:.2f} | {e['worst_case_usd']:.2f} |"]
    total_e = sum(e["expected_usd"] for e in estimate_rows)
    total_w = sum(e["worst_case_usd"] for e in estimate_rows)
    out += [f"| **Total** | {sum(e['requests'] for e in estimate_rows)} | **{total_e:.2f}** | {total_w:.2f} |", ""]
    if summary and not status.get("dry_run"):
        scored = [s for s in summary if s["blocks"]]
        out += ["### Best prompt per model and λ (net score)", "",
                "| Model | " + " | ".join(f"λ={lam:g}" for lam in grid.LAMBDAS) + " |",
                "| --- |" + " ---: |" * len(grid.LAMBDAS)]
        for m in dict.fromkeys(s["model"] for s in scored):
            cells = []
            for lam in grid.LAMBDAS:
                cands = [s for s in scored if s["model"] == m and s["lam"] == lam]
                best = max(cands, key=lambda s: s["net_score"], default=None)
                cells.append(f"{_num(best['net_score'])} `{best['prompt']}`" if best else "")
            out += [f"| `{m}` | " + " | ".join(cells) + " |"]
        out += ["", "### Top 15 runs", "",
                "| Model | Prompt | λ | Correct | Abstained | Wrong | Precision | Net | Mean s | p90 s |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for s in sorted(scored, key=lambda s: s["net_score"], reverse=True)[:15]:
            out += [f"| `{s['model']}` | {s['prompt']} | {s['lam']:g} | {_pct(s['correct'])} | "
                    f"{_pct(s['abstained'])} | {_pct(s['wrong'])} | {_pct(s['precision'])} | {_num(s['net_score'])} | "
                    f"{_sec(s['mean_seconds'])} | {_sec(s['p90_seconds'])} |"]
        out += ["", "Every run is in `summary.csv`, every answer in `answers.jsonl`."]
    return "\n".join(out) + "\n"


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Run the grid of grid.py.")
    ap.add_argument("--dry-run", action="store_true", help="estimate only: nothing is sent, no key needed")
    ap.add_argument("--max-usd", type=float, default=grid.MAX_USD,
                    help=f"hard cap in $ for this run (at most grid.MAX_USD = {grid.MAX_USD:g})")
    ap.add_argument("--max-calls", type=int, default=grid.MAX_CALLS,
                    help=f"hard cap on API calls (at most grid.MAX_CALLS = {grid.MAX_CALLS})")
    ap.add_argument("--workers", type=int, default=grid.WORKERS)
    args = ap.parse_args(argv)
    if not 0 < args.max_usd <= grid.MAX_USD:
        ap.error(f"--max-usd must be above 0 and at most {grid.MAX_USD:g} (grid.MAX_USD)")
    if not 0 < args.max_calls <= grid.MAX_CALLS:
        ap.error(f"--max-calls must be above 0 and at most {grid.MAX_CALLS} (grid.MAX_CALLS)")

    runs, examples = grid.runs(), grid.blocks()
    model_ids = sorted({run.model for run in runs if run.model})
    catalog = fetch_catalog() if model_ids else {}
    unknown = [m for m in model_ids if split_variant(m)[0] not in catalog]
    if unknown:
        raise SystemExit(f"grid.py: not on OpenRouter (or with variable pricing): {', '.join(unknown)}")
    model = Model(cache=RUNS / "cache.jsonl", requests_per_minute=grid.REQUESTS_PER_MINUTE, catalog=catalog)

    requests = plan(runs, examples, model)
    todo = {k: r for k, r in requests.items() if model.cached(r["model"], r["messages"]) is None}
    estimate_rows = estimate(todo, model)
    expected = sum(e["expected_usd"] for e in estimate_rows)
    print(f"{len(runs)} run(s) x {len(examples)} block(s): {len(requests)} distinct requests, "
          f"{len(todo)} not in the cache yet")
    for e in estimate_rows:
        print(f"  {e['model']:44} {e['requests']:6} requests  expected ${e['expected_usd']:7.2f}  "
              f"worst case ${e['worst_case_usd']:7.2f}")
    print(f"  {'total':44} {len(todo):6} requests  expected ${expected:7.2f}")

    out = RUNS / grid.NAME
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "estimate.csv", estimate_rows, ["model", "requests", "expected_usd", "worst_case_usd"])
    status = {"name": grid.NAME, "runs": len(runs), "blocks": len(examples), "requests_total": len(requests),
              "requests_cached": len(requests) - len(todo), "expected_usd": round(expected, 4)}

    if args.dry_run:
        status["dry_run"] = True
        (out / "status.json").write_text(json.dumps(status, indent=2))
        (out / "summary.md").write_text(markdown(status, estimate_rows, []), encoding="utf-8")
        print(f"\nDry run: nothing sent. Details in {out}")
        return 0

    max_usd = args.max_usd
    if expected > max_usd:
        raise SystemExit(f"The grid is expected to cost ${expected:.2f}, above the cap of ${max_usd:.2f}: "
                         "make it smaller in grid.py (models, prompts, PER_REPO, MAX_TOKENS).")
    key = load_key()
    try:
        remaining, used = key_status(key)
    except Exception as exc:                         # the run is still capped by max_usd
        print(f"Could not read the key's limit and spending ({type(exc).__name__})")
        remaining, used = None, None
    if remaining is not None:
        print(f"The key has ${remaining:.2f} left on its limit")
        max_usd = min(max_usd, remaining - SAFETY_USD)
    # every run together stays under grid.TOTAL_USD: what the key has spent, or at least what
    # the answers in the cache cost when OpenRouter cannot say
    spent_before = max(used or 0.0, model.cache_paid)
    print(f"${spent_before:.2f} spent so far, of the ${grid.TOTAL_USD:.2f} for every run together")
    max_usd = min(max_usd, grid.TOTAL_USD - spent_before - SAFETY_USD)
    if max_usd <= 0:
        raise SystemExit(f"No budget left: ${spent_before:.2f} spent of the ${grid.TOTAL_USD:.2f} for every run.")
    if expected > max_usd:
        raise SystemExit(f"The grid is expected to cost ${expected:.2f}, above the ${max_usd:.2f} left: "
                         "make it smaller in grid.py.")
    model.budget = Budget(max_usd, args.max_calls)
    print(f"Hard caps: ${max_usd:.2f}, {args.max_calls} calls, {args.workers} requests at once\n")

    fetched = fetch(todo, model, args.workers)
    rows = score(runs, examples, model)
    summary = [summary_line(run, [r for r in rows if r["model"] == run.model and r["prompt"] == run.prompt
                                  and r["lam"] == run.lam and r["sans_ia"] == run.sans_ia])
               for run in runs + hint_runs(runs)]
    not_run = sum(r["category"] == "not_run" for r in rows)
    status.update({"dry_run": False, "complete": not_run == 0, "not_run_rows": not_run,
                   "spent_usd": round(model.budget.spent, 4), "calls": model.budget.calls,
                   "cache_paid_usd": round(model.cache_paid, 4),
                   "max_usd": round(max_usd, 2), "max_calls": args.max_calls,
                   "stopped_by": fetched["stopped_by"], "model_errors": fetched["model_errors"]})

    write_csv(out / "summary.csv", summary, list(summary[0]))
    write_csv(out / "results.csv", rows, [c for c in rows[0] if c not in ("answer", "reply")])
    with open(out / "answers.jsonl", "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    (out / "status.json").write_text(json.dumps(status, indent=2))
    combos = cascade.analyze(rows)
    cascade.write(combos, out)
    report = markdown(status, estimate_rows, summary)
    if combos:
        report += "\n" + cascade.markdown(combos)
    routes = routing.analyze(rows)
    if routes:
        write_csv(out / "routing.csv", routes, list(routes[0]))
        report += "\n" + routing.markdown(routes, routing.shapes(rows))
    (out / "summary.md").write_text(report, encoding="utf-8")
    print(f"\n${model.budget.spent:.4f} spent in {model.budget.calls} call(s); "
          f"{'complete' if status['complete'] else f'{not_run} run x block results missing'}. Details in {out}")
    return 0 if status["complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
