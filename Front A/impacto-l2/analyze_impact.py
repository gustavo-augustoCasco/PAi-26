#!/usr/bin/env python3
"""Command-line interface for the Front A impact analysis prototype."""
import argparse
import json
import sys
from collections import Counter

from impacto import ErroEntrada, analisar
from impacto.openrouter import ErroOpenRouter, listar_modelos

ROTULOS = {"incompatible": "INCOMPATIBLE", "compatible": "COMPATIBLE", "inconclusive": "INCONCLUSIVE"}
ROTULOS_IA = {
    "possible_impact": "POSSIBLE IMPACT", "no_evidence": "NO EVIDENCE",
    "inconclusive": "INCONCLUSIVE",
}


def formatar_ia(ia):
    linhas = ["", "BEHAVIOR ANALYSIS · OPENROUTER"]
    if ia.get("resolved_model"):
        linhas.append(f"Model: {ia['resolved_model']}")
    for uso in ia["assessments"]:
        locais = ", ".join(map(str, uso["lines"]))
        linhas.extend([
            "", f"{uso['caller']} · {uso['file']}:{locais}",
            f"  {ROTULOS_IA[uso['status']]} — {uso['impact']}",
        ])
        if uso["evidence"]:
            evid = uso["evidence"]
            local = f"caller line {evid['line']}" if "line" in evid else "diff of the modified function"
            linhas.append(f"  Evidence ({local}): {evid['snippet']}")
        if uso["suggested_test"]:
            linhas.append(f"  Suggested test: {uso['suggested_test']}")
    if ia["assessments"]:
        linhas.append("Review the hypotheses against the code or run tests to verify them.")
    linhas.extend(f"- {aviso}" for aviso in ia["warnings"])
    return linhas


def formatar(r, detalhes=False):
    linhas = [f"IMPACT ANALYSIS — {r['source']}", "Scope: " + ", ".join(r["scope"])]
    s = r["summary"]
    if r["status"] == "empty_diff":
        linhas.append("Empty diff. There are no changes to analyze.")
        if r["mode"] == "git":
            linhas.append("Add new files to Git to include them in the comparison.")
    elif r["status"] == "no_python_changes":
        linhas.append("The diff contains no analyzable Python changes in this scope.")
    else:
        linhas += [
            f"Graph: {s['indexed_files']} files · {s['definitions']} definitions · "
            f"{s['edges']} internal calls resolved.",
            f"Functions to review: {s['functions_to_review']} · Call sites: {s['call_sites']}",
        ]
        if not r["changes"]:
            linhas.append("No function in the updated code could be matched to the changes.")
    for m in r["changes"]:
        linhas += ["", f"Modified function: {m['function']}", f"Definition: {m['file']}:{m['line']}",
                   "Change: " + ", ".join(m["change_types"])]
        if m["before_signature"] and m["before_signature"] != m["after_signature"]:
            linhas.append(f"Before:  {m['before_signature']}")
            linhas.append(f"After: {m['after_signature']}")
        else:
            linhas.append("Current signature: " + m["after_signature"])
        if not m["calls"]:
            linhas.append("No callers found in the analyzed files.")
        ultimo = None
        for c in m["calls"]:
            if c["caller"] != ultimo:
                linhas += ["", f"Function to review: {c['caller']}",
                           f"Direct dependency: this function calls the modified function {c['callee']}."]
                ultimo = c["caller"]
            linhas += [
                f"  {c['file']}:{c['line']}  |  {c['snippet']}",
                f"  Signature {ROTULOS[c['compatibility']]} — {c['rationale']}",
            ]
    pendentes = r["graph"]["unresolved_calls"]
    if pendentes:
        linhas += ["", f"Graph coverage · {len(pendentes)} calls with no confirmed internal target.",
                   "This count includes external code and built-in functions."]
        if detalhes:
            motivos = Counter(c["reason"] for c in pendentes)
            linhas.extend(f"  {n} × {motivo}" for motivo, n in motivos.most_common())
            for c in pendentes:
                linhas.append(f"  {c['file']}:{c['line']} · {c['caller']} → "
                              f"{c['expression']} · {c['reason']}")
        else:
            linhas.append("Use --details or --json to inspect these calls.")
    if r["warnings"]:
        linhas += ["", "Notes"] + ["- " + a for a in r["warnings"]]
    if "ai" in r:
        linhas += formatar_ia(r["ai"])
    return "\n".join(linhas)


def argumentos(argv):
    p = argparse.ArgumentParser(
        description="Find direct calls to modified Python functions and check their arguments.",
        epilog="Use --repo PATH, --before PATH --after PATH --diff FILE, or --list-models.",
        allow_abbrev=False,
    )
    p.add_argument("--repo", metavar="PATH", help=(
        "Compare HEAD with tracked files saved on disk, including both "
        "staged and unstaged changes. Add new files to Git to include them."))
    p.add_argument("--before", "--antes", dest="antes", metavar="PATH",
                   help="Exported source code before the change.")
    p.add_argument("--after", "--depois", dest="depois", metavar="PATH",
                   help="Exported source code after the change.")
    p.add_argument("--diff", metavar="FILE", help="Unified diff between the two exported versions.")
    p.add_argument("--scope", "--escopo", dest="escopo", nargs="+", action="extend", metavar="PATH",
                   help="Paths relative to the project root. Include files with potential callers.")
    p.add_argument("--ai", "--ia", dest="ia", action="store_true",
                   help="Send snippets to OpenRouter. Use public code or authorized unclassified code.")
    p.add_argument("--model", "--modelo", dest="modelo", metavar="ID",
                   help="OpenRouter model ID. You can also set OPENROUTER_MODEL.")
    p.add_argument("--list-models", "--listar-modelos", dest="listar_modelos", action="store_true",
                   help="List available models for this API key without sending code.")
    saida = p.add_mutually_exclusive_group()
    saida.add_argument("--json", action="store_true", help="Return structured output with the full graph for the selected scope.")
    saida.add_argument("--details", "--detalhes", dest="detalhes", action="store_true",
                       help="List calls with no confirmed target.")
    args = p.parse_args(argv)
    pastas = [args.antes, args.depois, args.diff]
    if args.listar_modelos:
        if args.repo is not None or any(x is not None for x in pastas) or any(
            (args.escopo, args.ia, args.modelo, args.detalhes)
        ):
            p.error("--list-models accepts only --json as an additional option.")
        return args
    if args.modelo is not None and not args.ia:
        p.error("--model requires --ai.")
    if (args.repo is None and not all(pastas)) or (args.repo is not None and any(x is not None for x in pastas)):
        p.error("Choose --repo or the combination of --before, --after, and --diff.")
    return args


def main(argv=None):
    a = argumentos(argv)
    if a.listar_modelos:
        try:
            modelos = listar_modelos()
        except ErroOpenRouter as erro:
            print(f"Error: {erro}", file=sys.stderr)
            return 1
        print(json.dumps(modelos, ensure_ascii=False, indent=2) if a.json else
              ("\n".join(modelos) or "The catalog returned no models for this key."))
        return 0
    try:
        r = analisar(repo=a.repo, antes=a.antes, depois=a.depois, diff=a.diff, escopo=a.escopo,
                     ia=a.ia, modelo=a.modelo)
    except ErroEntrada as erro:
        print(f"Error: {erro}", file=sys.stderr)
        return 1
    print(json.dumps(r, ensure_ascii=False, indent=2) if a.json else formatar(r, a.detalhes))
    return 1 if r.get("ai", {}).get("status") == "error" else 0


def run():
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())


if __name__ == "__main__":
    run()
