"""Combinations of models, from answers already paid for: nothing is sent here.

Every model of the grid answered the same blocks with the same prompt. This file asks what
several of them would score together, without a single extra request:

    single     A              A's answer

A model can also be "rule/words": the word-merge rule's suggestion, free and instant, an
abstention where it does not apply (grid.HINTS). Times: requests sent together take as long as the
slowest; a request sent after another (B in A>B, C in A+B>C) adds its time.
    fallback   A>B            A's answer; if A abstains (or gives no usable answer), B is asked
    agree      A+B            answer only when A and B give the same resolution, else abstain
    escalate   A+B>C          A and B agree: their answer; they do not: C is asked
    vote       k/N            answer when at least k of the N models give the same resolution

The decision only looks at the answers, never at the reference, so each policy could really
be run this way. Its cost counts only the requests it would make (B in A>B only on A's
abstentions). Resolutions are the same when they match once comments, blank lines and spaces
are removed (scoring.normalized_equal).

Picking the best of hundreds of policies on the same blocks flatters the winner: confirm it
on blocks it has not seen before trusting the number.

    python cascade.py               runs/<grid.NAME>/answers.jsonl -> cascade.csv, cascade.md
"""
from __future__ import annotations

import csv
import json
import sys
from collections import Counter, defaultdict
from itertools import combinations, permutations
from pathlib import Path

from scoring import CORRECT, ERRORS, _plain_lines, _tokens, code_block

ABSTAIN, NO_VOTE = "abstain", None


def resolution_key(row: dict):
    """What a model proposed, comparable across models: ABSTAIN, a normalized resolution,
    or NO_VOTE (no usable answer)."""
    if row["category"] == "conflict_kept":
        return ABSTAIN
    if row["category"] == "invalid":
        return NO_VOTE
    code = code_block(row["answer"]) or ""
    tokens = _tokens(code)
    return ("tok", tuple(tokens)) if tokens is not None else ("txt", tuple(_plain_lines(code)))


class Cell:
    """One model's answer on one block: its category, proposal and cost."""
    __slots__ = ("category", "key", "cost", "seconds")

    def __init__(self, row: dict):
        self.category, self.key, self.cost = row["category"], resolution_key(row), float(row.get("cost_usd") or 0)
        seconds = row.get("seconds")
        self.seconds = None if seconds in (None, "") else float(seconds)


def _then(*steps):
    """Time of steps run one after the other (None if one is unknown)."""
    return None if any(s is None for s in steps) else sum(steps)


def _together(*cells):
    """Time of requests sent at once: the slowest."""
    times = [c.seconds for c in cells]
    return None if any(t is None for t in times) else max(times)


# Each policy returns (category, $ paid, seconds until the answer).

def single(a: Cell):
    return a.category, a.cost, a.seconds


def fallback(a: Cell, b: Cell):
    if a.key in (ABSTAIN, NO_VOTE):          # abstained, or no usable answer: both visible without the reference
        return b.category, a.cost + b.cost, _then(a.seconds, b.seconds)
    return a.category, a.cost, a.seconds


def agree(a: Cell, b: Cell):
    if a.key not in (ABSTAIN, NO_VOTE) and a.key == b.key:
        return a.category, a.cost + b.cost, _together(a, b)
    return "conflict_kept", a.cost + b.cost, _together(a, b)


def escalate(a: Cell, b: Cell, c: Cell):
    if a.key not in (ABSTAIN, NO_VOTE) and a.key == b.key:
        return a.category, a.cost + b.cost, _together(a, b)
    return c.category, a.cost + b.cost + c.cost, _then(_together(a, b), c.seconds)


def vote(cells: list[Cell], k: int):
    cost, seconds = sum(c.cost for c in cells), _together(*cells)
    votes = Counter(c.key for c in cells if c.key not in (ABSTAIN, NO_VOTE))
    if votes:
        key, n = votes.most_common(1)[0]
        if n >= k:
            return next(c.category for c in cells if c.key == key), cost, seconds
    return "conflict_kept", cost, seconds


def policies(models: list[str]):
    """(kind, name, models used, function taking {model: Cell}) for every policy."""
    for a in models:
        yield "single", a, (a,), lambda c, a=a: single(c[a])
    for a, b in permutations(models, 2):
        yield "fallback", f"{a} > {b}", (a, b), lambda c, a=a, b=b: fallback(c[a], c[b])
    for a, b in combinations(models, 2):
        yield "agree", f"{a} + {b}", (a, b), lambda c, a=a, b=b: agree(c[a], c[b])
    for a, b in combinations(models, 2):
        for x in models:
            if x not in (a, b):
                yield "escalate", f"{a} + {b} > {x}", (a, b, x), \
                    lambda c, a=a, b=b, x=x: escalate(c[a], c[b], c[x])
    if len(models) >= 3:
        for k in range(2, len(models) + 1):
            yield "vote", f"{k} of {len(models)}", tuple(models), \
                lambda c, k=k: vote([c[m] for m in models], k)


def analyze(rows: list[dict]) -> list[dict]:
    """One line per prompt, λ, Sans IA setting and policy, scored at that λ."""
    groups: dict[tuple, dict[str, dict[str, dict]]] = defaultdict(lambda: defaultdict(dict))
    for r in rows:
        if r["model"]:
            groups[(r["prompt"], r["lam"], r["sans_ia"])][r["id"]][r["model"]] = r
    out = []
    for (prompt, lam, sans_ia), blocks in groups.items():
        models = sorted({m for by_model in blocks.values() for m in by_model})
        # only blocks every model answered (or Sans IA solved), so policies compare on the same blocks
        complete = {bid: {m: Cell(r) for m, r in by_model.items()} for bid, by_model in blocks.items()
                    if len(by_model) == len(models) and all(r["category"] != "not_run" for r in by_model.values())}
        if not complete:
            continue
        sans = {bid for bid, by_model in blocks.items() if bid in complete
                and next(iter(by_model.values()))["solved_by"] == "sans_ia"}
        for kind, name, used, fn in policies(models):
            counts, cost, times = Counter(), 0.0, []
            for bid, cells in complete.items():
                if bid in sans:      # solved by the rules: same answer for every policy, no request
                    category = cells[models[0]].category
                else:
                    category, paid, seconds = fn(cells)
                    cost += paid
                    times.append(seconds)
                counts[category] += 1
            known = sorted(t for t in times if t is not None)
            complete_times = bool(times) and len(known) == len(times)
            n = len(complete)
            right = sum(counts[c] for c in CORRECT)
            wrong = sum(counts[c] for c in ERRORS)
            out.append({"prompt": prompt, "lam": lam, "sans_ia": sans_ia, "kind": kind, "policy": name,
                        "models": len(used), "blocks": n, "by_sans_ia": len(sans),
                        "correct": right / n, "abstained": counts["conflict_kept"] / n, "wrong": wrong / n,
                        "precision": right / (right + wrong) if right + wrong else None,
                        "net_score": (right - lam * wrong) / n, "cost_usd": cost,
                        "usd_per_1000_blocks": 1000 * cost / n,
                        "mean_seconds": sum(known) / len(known) if complete_times else None,
                        "p90_seconds": known[min(len(known) - 1, int(0.9 * len(known)))] if complete_times else None})
    return out


def _sec(x) -> str:
    return "-" if x is None else f"{x:.1f}"


def _short(policy: str) -> str:
    return " ".join(p.split("/")[-1] if "/" in p else p for p in policy.split(" "))


def markdown(lines: list[dict], top: int = 10) -> str:
    """Per prompt and λ: the best policies, and the best single model to compare with."""
    out = ["### Model combinations (cascade.csv)", "",
           "From the answers already paid for. The best of many policies on the same blocks is "
           "flattered: confirm it on new blocks.", ""]
    by_group = defaultdict(list)
    for line in lines:
        by_group[(line["prompt"], line["lam"], line["sans_ia"])].append(line)
    for (prompt, lam, sans_ia), group in sorted(by_group.items(), key=lambda kv: (kv[0][1], kv[0][0])):
        best_single = max((g for g in group if g["kind"] == "single"), key=lambda g: g["net_score"])
        ranked = sorted(group, key=lambda g: g["net_score"], reverse=True)[:top]
        if best_single not in ranked:
            ranked.append(best_single)
        out += [f"#### `{prompt}`, λ = {lam:g}" + ("" if sans_ia else ", without Sans IA") +
                f" ({group[0]['blocks']} blocks)", "",
                "| Policy | Kind | Correct | Abstained | Wrong | Precision | Net | $ / 1000 blocks | Mean s | p90 s |",
                "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for g in ranked:
            prec = f"{100 * g['precision']:.1f} %" if g["precision"] is not None else "-"
            out += [f"| {_short(g['policy'])} | {g['kind']} | {100 * g['correct']:.1f} % | "
                    f"{100 * g['abstained']:.1f} % | {100 * g['wrong']:.1f} % | {prec} | "
                    f"{g['net_score']:+.3f} | {g['usd_per_1000_blocks']:.2f} | "
                    f"{_sec(g['mean_seconds'])} | {_sec(g['p90_seconds'])} |"]
        out += [""]
    return "\n".join(out) + "\n"


def write(lines: list[dict], out: Path) -> None:
    if not lines:
        return
    with open(out / "cascade.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(lines[0]))
        w.writeheader()
        w.writerows(lines)
    (out / "cascade.md").write_text(markdown(lines), encoding="utf-8")


def main(argv=None) -> int:
    import grid
    out = Path(__file__).resolve().parent / "runs" / grid.NAME
    answers = out / "answers.jsonl"
    if not answers.exists():
        raise SystemExit(f"No {answers}: run solver.py first.")
    rows = [json.loads(l) for l in answers.read_text(encoding="utf-8").splitlines() if l.strip()]
    lines = analyze(rows)
    write(lines, out)
    print(f"{len(lines)} policies scored. Details in {out / 'cascade.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
