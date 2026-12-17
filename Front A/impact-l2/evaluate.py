#!/usr/bin/env python3
"""Reproducible demo. Expected results are checked after the CLI has run."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CASES = ROOT / "cases"
OUTPUTS = ROOT / "results"
CHECK_LABELS = {
    "function_and_definition": "Modified function, source file, and definition line",
    "caller_file_and_line": "Caller, source file, and call line",
    "compatibility": "Argument compatibility with the current signature",
}


def run_case(case):
    files = case["input_files"]
    args = [sys.executable, "analyze_impact.py"]
    for key in ("before", "after", "diff"):
        args.extend(["--" + key, str(CASES / files[key])])
    args += ["--scope", case["source_directory"]]

    def run_cli(*extras):
        p = subprocess.run(args + list(extras), cwd=ROOT, capture_output=True,
                           encoding="utf-8", check=False)
        if p.returncode:
            raise RuntimeError(p.stderr.strip() or f"The CLI exited with code {p.returncode}.")
        return p.stdout

    return run_cli(), json.loads(run_cli("--json"))


def compare(case, report):
    target = case["modified_function"]
    call = case["expected_caller"]
    ref = case["expected_result"]
    changes = [a for a in report["changes"]
                  if (a["function"], a["file"], a["line"]) ==
                  (target["name"], target["file"], target["after_line"])]
    calls = [c for m in changes for c in m["calls"]]
    examples = [c for c in calls
                if (c["caller"], c["file"], c["line"], c["callee"]) ==
                (call["name"], call["file"], call["after_line"], target["name"])]
    observed = examples[0] if len(examples) == 1 else None
    classification = observed["compatibility"] if observed else None
    expected = ref["call_compatibility"]
    checks = {
        "function_and_definition": len(changes) == 1,
        "caller_file_and_line": bool(observed and observed["direct_dependency"]),
        "compatibility": classification == expected and (
            (classification == "incompatible") == ref["should_warn_about_incompatibility"]
        ),
    }
    return {
        "case": case["id"], "scope": report["scope"],
        "before_commit": case["before_commit"], "after_commit": case["after_commit"],
        "expected": {"function": target["name"], "file": target["file"], "line": target["after_line"],
                     "caller": call["name"], "location": f"{call['file']}:{call['after_line']}",
                     "compatibility": expected},
        "observed": {"function": changes[0]["function"] if changes else None,
                   "labeled_call": observed, "summary": report["summary"]},
        "checks": checks, "passed": all(checks.values()),
        "other_unlabeled_calls": [c for c in calls if c not in examples],
    }


def main():
    parser = argparse.ArgumentParser(description="Run both Requests cases through the CLI and check the expected results.")
    parser.add_argument("--save", action="store_true",
                        help="Update the reports in results/.")
    args = parser.parse_args()
    data = json.loads((CASES / "requests-evaluation.json").read_text(encoding="utf-8"))
    results = []
    if args.save:
        OUTPUTS.mkdir(exist_ok=True)
    for case in data["cases"]:
        text, report = run_case(case)
        comp = compare(case, report)
        results.append(comp)
        print(text)
        print("CHECK AGAINST EXPECTED RESULTS")
        for key, ok in comp["checks"].items():
            print(f"  [{'OK' if ok else 'FAIL'}] {CHECK_LABELS[key]}")
        print(f"  Additional unlabeled call sites: {len(comp['other_unlabeled_calls'])}\n")
        if args.save:
            (OUTPUTS / f"{case['id']}.txt").write_text(text, encoding="utf-8")
    n = sum(r["passed"] for r in results)
    print(f"Result: {n}/{len(results)} reference cases passed.")
    print("The dataset evaluates one call site per case. Graph-wide precision remains unmeasured.")
    if args.save:
        (OUTPUTS / "comparison.json").write_text(
            json.dumps(results, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return 0 if results and n == len(results) else 1


def run():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, KeyError) as e:
        print(f"Evaluation failed: {e}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    run()
