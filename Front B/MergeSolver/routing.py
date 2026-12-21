"""A cheap model first, a stronger one only where the cheap answer looks unsafe. Nothing is sent
here: the answers were already paid for.

"Looks unsafe" may only use what is known when the tool runs, never the developer's resolution:

    shape     what the answer is, compared with the two sides: exactly the right side, exactly the
              left side, both sides one after the other, the base, or new code
    samples   whether the same model, asked three times, gives the same answer
    agree     whether two ways of asking give the same answer

    python routing.py results.csv        the same analysis from a downloaded results.csv
"""
from __future__ import annotations

import csv
import hashlib
import sys
from collections import Counter, defaultdict
from itertools import combinations

from arch import _plain
from scoring import CORRECT, _plain_lines, _tokens, code_block, run_checks

SHAPES = ("right", "left", "both", "base", "new", "abstain", "invalid")


def shape(answer: str, ex) -> str:
    """What the answer is, compared with the sides (indentation and spacing ignored)."""
    checks = run_checks(answer, ex)
    if checks.one_block and checks.kept:
        return "abstain"
    if not checks.one_block or not checks.passed:
        return "invalid"
    got, left, right = _plain(checks.resolution), _plain(ex.left), _plain(ex.right)
    for name, lines in (("right", right), ("left", left), ("both", left + right), ("both", right + left),
                        ("base", _plain(ex.base))):
        if got == lines:
            return name
    return "new"


def answer_id(answer: str, category: str) -> str:
    """Same id, same resolution once comments, blank lines and spaces are removed."""
    if category in ("conflict_kept", "invalid", "not_run"):
        return ""
    code = code_block(answer) or ""
    tokens = _tokens(code)
    return hashlib.sha256(repr(tokens if tokens is not None else _plain_lines(code)).encode()).hexdigest()[:12]


def _label(row: dict) -> str:
    name = row["model"].split("/")[-1]
    return name if row["prompt"] == "v2plus" else f"{name} [{row['prompt']}]"


def _table(rows: list[dict]) -> tuple[dict, list[str]]:
    """{block id: {label: row}} at one lambda, blocks every setup answered; and the labels."""
    lam = min((float(r["lam"]) for r in rows), default=None)
    blocks = defaultdict(dict)
    for r in rows:
        if r["model"] and float(r["lam"]) == lam and str(r["sans_ia"]) == "True":
            blocks[r["id"]][_label(r)] = r
    labels = list(dict.fromkeys(label for b in blocks.values() for label in b))
    return {i: b for i, b in blocks.items()
            if len(b) == len(labels) and all(r["category"] != "not_run" for r in b.values())}, labels


def _verdict(row: dict | None) -> str:
    if row is None or row["category"] == "conflict_kept":
        return "abstained"
    return "correct" if row["category"] in CORRECT else "wrong"


def _seconds(*rows):
    times = [r["seconds"] for r in rows]
    return None if any(t in (None, "") for t in times) else max(float(t) for t in times)


def policies(labels: list[str]):
    """(name, function from {label: row} to (answer used or None, steps of rows asked together))."""
    strong = next((x for x in labels if "sonnet" in x), None)
    cheap = [x for x in labels if x != strong and "@s" not in x]
    for x in labels:
        yield x, lambda b, x=x: (b[x], [[b[x]]])
    if strong:
        for x in cheap:
            for keep in (("right",), ("right", "both"), ("right", "both", "left")):
                def route(b, x=x, keep=keep):
                    return (b[x], [[b[x]]]) if b[x]["shape"] in keep else (b[strong], [[b[x]], [b[strong]]])
                yield f"{x} if {'/'.join(keep)}, else {strong}", route
    for x, y in combinations(cheap, 2):
        def agree(b, x=x, y=y, other=None):
            asked = [[b[x], b[y]]]
            if b[x]["answer_id"] and b[x]["answer_id"] == b[y]["answer_id"]:
                return b[x], asked
            return (b[other], asked + [[b[other]]]) if other else (None, asked)
        yield f"{x} + {y} agree, else abstain", agree
        if strong:
            yield f"{x} + {y} agree, else {strong}", lambda b, f=agree: f(b, other=strong)
    samples = [x for x in labels if "@s" in x]
    base = samples[0].split("@")[0] if samples else None
    if base in labels and len(samples) == 2:
        trio = [base] + samples
        def unanimous(b, need=3, other=None):
            asked = [[b[x] for x in trio]]
            votes = Counter(b[x]["answer_id"] for x in trio if b[x]["answer_id"])
            best, n = votes.most_common(1)[0] if votes else ("", 0)
            if n >= need:
                return next(b[x] for x in trio if b[x]["answer_id"] == best), asked
            return (b[other], asked + [[b[other]]]) if other else (None, asked)
        yield f"{base} x3 unanimous, else abstain", unanimous
        yield f"{base} x3 majority, else abstain", lambda b: unanimous(b, need=2)
        for other in ([strong] if strong else []) + [x for x in cheap if "think" in x]:
            yield f"{base} x3 unanimous, else {other}", lambda b, o=other: unanimous(b, other=o)


def analyze(rows: list[dict]) -> list[dict]:
    blocks, labels = _table(rows)
    out = []
    for name, policy in policies(labels) if blocks else ():
        counts, cost, times, second = Counter(), 0.0, [], 0
        for b in blocks.values():
            first = next(iter(b.values()))
            if first["solved_by"] == "sans_ia":
                counts[_verdict(first)] += 1
                continue
            used, steps = policy(b)
            counts[_verdict(used)] += 1
            cost += sum(float(r["cost_usd"] or 0) for step in steps for r in step)
            waits = [_seconds(*step) for step in steps]
            times.append(None if None in waits else sum(waits))
            second += len(steps) > 1
        n = len(blocks)
        known = sorted(t for t in times if t is not None)
        out.append({"policy": name, "blocks": n, "correct": counts["correct"], "wrong": counts["wrong"],
                    "abstained": counts["abstained"], "correct_pct": 100 * counts["correct"] / n,
                    "wrong_pct": 100 * counts["wrong"] / n, "abstained_pct": 100 * counts["abstained"] / n,
                    "escalated_pct": 100 * second / max(1, len(times)), "cost_usd": cost,
                    "usd_per_1000_blocks": 1000 * cost / n,
                    "mean_seconds": sum(known) / len(known) if known and len(known) == len(times) else None})
    return sorted(out, key=lambda r: -r["correct"])


def shapes(rows: list[dict]) -> list[dict]:
    """How often each setup is right, by the shape of its own answer."""
    blocks, labels = _table(rows)
    out = []
    for label in labels:
        for kind in SHAPES:
            mine = [b[label] for b in blocks.values()
                    if b[label]["solved_by"] != "sans_ia" and b[label]["shape"] == kind]
            if mine:
                out.append({"setup": label, "shape": kind, "blocks": len(mine),
                            "correct": sum(_verdict(r) == "correct" for r in mine)})
    return out


def markdown(lines: list[dict], by_shape: list[dict]) -> str:
    out = ["### Routing (routing.csv)", "", f"{lines[0]['blocks']} blocks, sorted by correct answers. The best of "
           "many policies on the same blocks is flattered: confirm it on new ones.", "",
           "| Setup | Correct | Wrong | Abstained | Asked twice | $ / 1000 blocks | Mean s |",
           "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for r in lines:
        wait = "-" if r["mean_seconds"] is None else f"{r['mean_seconds']:.1f}"
        out += [f"| {r['policy']} | {r['correct_pct']:.1f} % | {r['wrong_pct']:.1f} % | {r['abstained_pct']:.1f} % | "
                f"{r['escalated_pct']:.0f} % | {r['usd_per_1000_blocks']:.2f} | {wait} |"]
    out += ["", "#### How often an answer is right, by what it is", "",
            "| Setup | The answer is | Blocks | Right |", "| --- | --- | ---: | ---: |"]
    out += [f"| {r['setup']} | {r['shape']} | {r['blocks']} | {100 * r['correct'] / r['blocks']:.0f} % |"
            for r in by_shape]
    return "\n".join(out) + "\n"


if __name__ == "__main__":
    with open(sys.argv[1], encoding="utf-8", newline="") as f:
        data = list(csv.DictReader(f))
    print(markdown(analyze(data), shapes(data)))
