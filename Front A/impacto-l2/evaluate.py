#!/usr/bin/env python3
"""Reproducible demo. Expected results are checked after the CLI has run."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
CASOS = RAIZ / "casos"
SAIDAS = RAIZ / "resultados"
CRITERIOS = {
    "function_and_definition": "Modified function, source file, and definition line",
    "caller_file_and_line": "Caller, source file, and call line",
    "compatibility": "Argument compatibility with the current signature",
}


def rodar(caso):
    arquivos = caso["input_files"]
    args = [sys.executable, "analyze_impact.py"]
    for chave in ("before", "after", "diff"):
        args.extend(["--" + chave, str(CASOS / arquivos[chave])])
    args += ["--scope", caso["source_directory"]]

    def executar(*extras):
        p = subprocess.run(args + list(extras), cwd=RAIZ, capture_output=True,
                           encoding="utf-8", check=False)
        if p.returncode:
            raise RuntimeError(p.stderr.strip() or f"The CLI exited with code {p.returncode}.")
        return p.stdout

    return executar(), json.loads(executar("--json"))


def comparar(caso, relatorio):
    alvo = caso["modified_function"]
    chamada = caso["expected_caller"]
    ref = caso["expected_result"]
    alteracoes = [a for a in relatorio["changes"]
                  if (a["function"], a["file"], a["line"]) ==
                  (alvo["name"], alvo["file"], alvo["after_line"])]
    chamadas = [c for m in alteracoes for c in m["calls"]]
    exemplos = [c for c in chamadas
                if (c["caller"], c["file"], c["line"], c["callee"]) ==
                (chamada["name"], chamada["file"], chamada["after_line"], alvo["name"])]
    observada = exemplos[0] if len(exemplos) == 1 else None
    classe = observada["compatibility"] if observada else None
    esperado = ref["call_compatibility"]
    testes = {
        "function_and_definition": len(alteracoes) == 1,
        "caller_file_and_line": bool(observada and observada["direct_dependency"]),
        "compatibility": classe == esperado and (
            (classe == "incompatible") == ref["should_warn_about_incompatibility"]
        ),
    }
    return {
        "case": caso["id"], "scope": relatorio["scope"],
        "before_commit": caso["before_commit"], "after_commit": caso["after_commit"],
        "expected": {"function": alvo["name"], "file": alvo["file"], "line": alvo["after_line"],
                     "caller": chamada["name"], "location": f"{chamada['file']}:{chamada['after_line']}",
                     "compatibility": esperado},
        "observed": {"function": alteracoes[0]["function"] if alteracoes else None,
                   "labeled_call": observada, "summary": relatorio["summary"]},
        "checks": testes, "passed": all(testes.values()),
        "other_unlabeled_calls": [c for c in chamadas if c not in exemplos],
    }


def main():
    parser = argparse.ArgumentParser(description="Run both Requests cases through the CLI and check the expected results.")
    parser.add_argument("--save", "--salvar", dest="salvar", action="store_true",
                        help="Update the reports in resultados/.")
    args = parser.parse_args()
    dados = json.loads((CASOS / "requests-jeu-evaluation.json").read_text(encoding="utf-8"))
    resultados = []
    if args.salvar:
        SAIDAS.mkdir(exist_ok=True)
    for caso in dados["cases"]:
        texto, relatorio = rodar(caso)
        comp = comparar(caso, relatorio)
        resultados.append(comp)
        print(texto)
        print("CHECK AGAINST EXPECTED RESULTS")
        for chave, ok in comp["checks"].items():
            print(f"  [{'OK' if ok else 'FAIL'}] {CRITERIOS[chave]}")
        print(f"  Additional unlabeled call sites: {len(comp['other_unlabeled_calls'])}\n")
        if args.salvar:
            (SAIDAS / f"{caso['id']}.txt").write_text(texto, encoding="utf-8")
    n = sum(r["passed"] for r in resultados)
    print(f"Result: {n}/{len(resultados)} reference cases passed.")
    print("The dataset evaluates one call site per case. Graph-wide precision remains unmeasured.")
    if args.salvar:
        (SAIDAS / "comparison.json").write_text(
            json.dumps(resultados, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return 0 if resultados and n == len(resultados) else 1


def run():
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, KeyError) as e:
        print(f"Evaluation failed: {e}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    run()
