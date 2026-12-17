#!/usr/bin/env python3
"""Command-line interface for the Front A impact analysis prototype."""
import argparse
import json
import sys
from collections import Counter

from impact import InputError, analyze
from impact.openrouter import OpenRouterError, list_models

SIGNATURE_LABELS = {"incompatible": "INCOMPATIBLE", "compatible": "COMPATIBLE", "inconclusive": "INCONCLUSIVE"}
AI_LABELS = {
    "possible_impact": "POSSIBLE IMPACT", "no_evidence": "NO EVIDENCE",
    "inconclusive": "INCONCLUSIVE",
}


def format_ai_report(ai):
    lines = ["", "BEHAVIOR ANALYSIS · OPENROUTER"]
    if ai.get("resolved_model"):
        lines.append(f"Model: {ai['resolved_model']}")
    for assessment in ai["assessments"]:
        locations = ", ".join(map(str, assessment["lines"]))
        lines.extend([
            "", f"{assessment['caller']} · {assessment['file']}:{locations}",
            f"  {AI_LABELS[assessment['status']]} — {assessment['impact']}",
        ])
        if assessment["evidence"]:
            evidence = assessment["evidence"]
            location = f"caller line {evidence['line']}" if "line" in evidence else "diff of the modified function"
            lines.append(f"  Evidence ({location}): {evidence['snippet']}")
        if assessment["suggested_test"]:
            lines.append(f"  Suggested test: {assessment['suggested_test']}")
    if ai["assessments"]:
        lines.append("Review the hypotheses against the code or run tests to verify them.")
    lines.extend(f"- {warning}" for warning in ai["warnings"])
    return lines


def format_report(r, details=False):
    lines = [f"IMPACT ANALYSIS — {r['source']}", "Scope: " + ", ".join(r["scope"])]
    s = r["summary"]
    if r["status"] == "empty_diff":
        lines.append("Empty diff. There are no changes to analyze.")
        if r["mode"] == "git":
            lines.append("Add new files to Git to include them in the comparison.")
    elif r["status"] == "no_python_changes":
        lines.append("The diff contains no analyzable Python changes in this scope.")
    else:
        lines += [
            f"Graph: {s['indexed_files']} files · {s['definitions']} definitions · "
            f"{s['edges']} internal calls resolved.",
            f"Functions to review: {s['functions_to_review']} · Call sites: {s['call_sites']}",
        ]
        if not r["changes"]:
            lines.append("No function in the updated code could be matched to the changes.")
    for m in r["changes"]:
        lines += ["", f"Modified function: {m['function']}", f"Definition: {m['file']}:{m['line']}",
                   "Change: " + ", ".join(m["change_types"])]
        if m["before_signature"] and m["before_signature"] != m["after_signature"]:
            lines.append(f"Before:  {m['before_signature']}")
            lines.append(f"After: {m['after_signature']}")
        else:
            lines.append("Current signature: " + m["after_signature"])
        if not m["calls"]:
            lines.append("No callers found in the analyzed files.")
        previous_caller = None
        for c in m["calls"]:
            if c["caller"] != previous_caller:
                lines += ["", f"Function to review: {c['caller']}",
                           f"Direct dependency: this function calls the modified function {c['callee']}."]
                previous_caller = c["caller"]
            lines += [
                f"  {c['file']}:{c['line']}  |  {c['snippet']}",
                f"  Signature {SIGNATURE_LABELS[c['compatibility']]} — {c['rationale']}",
            ]
    unresolved = r["graph"]["unresolved_calls"]
    if unresolved:
        lines += ["", f"Graph coverage · {len(unresolved)} calls with no confirmed internal target.",
                   "This count includes external code and built-in functions."]
        if details:
            reasons = Counter(c["reason"] for c in unresolved)
            lines.extend(f"  {n} × {reason}" for reason, n in reasons.most_common())
            for c in unresolved:
                lines.append(f"  {c['file']}:{c['line']} · {c['caller']} → "
                              f"{c['expression']} · {c['reason']}")
        else:
            lines.append("Use --details or --json to inspect these calls.")
    if r["warnings"]:
        lines += ["", "Notes"] + ["- " + a for a in r["warnings"]]
    if "ai" in r:
        lines += format_ai_report(r["ai"])
    return "\n".join(lines)


def parse_arguments(argv):
    p = argparse.ArgumentParser(
        description="Find direct calls to modified Python functions and check their arguments.",
        epilog="Use --repo PATH, --before PATH --after PATH --diff FILE, or --list-models.",
        allow_abbrev=False,
    )
    p.add_argument("--repo", metavar="PATH", help=(
        "Compare HEAD with tracked files saved on disk, including both "
        "staged and unstaged changes. Add new files to Git to include them."))
    p.add_argument("--before", metavar="PATH",
                   help="Exported source code before the change.")
    p.add_argument("--after", metavar="PATH",
                   help="Exported source code after the change.")
    p.add_argument("--diff", metavar="FILE", help="Unified diff between the two exported versions.")
    p.add_argument("--scope", nargs="+", action="extend", metavar="PATH",
                   help="Paths relative to the project root. Include files with potential callers.")
    p.add_argument("--ai", action="store_true",
                   help="Send snippets to OpenRouter. Use public code or authorized unclassified code.")
    p.add_argument("--model", metavar="ID",
                   help="OpenRouter model ID. You can also set OPENROUTER_MODEL.")
    p.add_argument("--list-models", action="store_true",
                   help="List available models for this API key without sending code.")
    output_group = p.add_mutually_exclusive_group()
    output_group.add_argument("--json", action="store_true", help="Return structured output with the full graph for the selected scope.")
    output_group.add_argument("--details", action="store_true",
                       help="List calls with no confirmed target.")
    args = p.parse_args(argv)
    directories = [args.before, args.after, args.diff]
    if args.list_models:
        if args.repo is not None or any(x is not None for x in directories) or any(
            (args.scope, args.ai, args.model, args.details)
        ):
            p.error("--list-models accepts only --json as an additional option.")
        return args
    if args.model is not None and not args.ai:
        p.error("--model requires --ai.")
    if (args.repo is None and not all(directories)) or (args.repo is not None and any(x is not None for x in directories)):
        p.error("Choose --repo or the combination of --before, --after, and --diff.")
    return args


def main(argv=None):
    a = parse_arguments(argv)
    if a.list_models:
        try:
            models = list_models()
        except OpenRouterError as error:
            print(f"Error: {error}", file=sys.stderr)
            return 1
        print(json.dumps(models, ensure_ascii=False, indent=2) if a.json else
              ("\n".join(models) or "The catalog returned no models for this key."))
        return 0
    try:
        r = analyze(repo=a.repo, before=a.before, after=a.after, diff=a.diff, scope=a.scope,
                     ai=a.ai, model=a.model)
    except InputError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    print(json.dumps(r, ensure_ascii=False, indent=2) if a.json else format_report(r, a.details))
    return 1 if r.get("ai", {}).get("status") == "error" else 0


def run():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())


if __name__ == "__main__":
    run()
