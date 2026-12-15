#!/usr/bin/env python3
"""Demonstração reprodutível. Os rótulos são usados apenas depois de executar a CLI."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent
CASOS = RAIZ / "casos"
SAIDAS = RAIZ / "resultados"
CRITERIOS = {
    "funcao_e_definicao": "Função alterada, arquivo e linha da definição",
    "chamador_arquivo_e_linha": "Chamador, arquivo e linha da chamada",
    "compatibilidade": "Compatibilidade dos argumentos com a assinatura",
}


def rodar(caso):
    arquivos = caso["arquivos_de_entrada"]
    args = [sys.executable, "analisar_impacto.py"]
    for chave in ("antes", "depois", "diff"):
        args.extend(["--" + chave, str(CASOS / arquivos[chave])])
    args += ["--escopo", caso["pasta_codigo"]]

    def executar(*extras):
        p = subprocess.run(args + list(extras), cwd=RAIZ, capture_output=True,
                           encoding="utf-8", check=False)
        if p.returncode:
            raise RuntimeError(p.stderr.strip() or f"CLI terminou com código {p.returncode}.")
        return p.stdout

    return executar(), json.loads(executar("--json"))


def comparar(caso, relatorio):
    alvo = caso["funcao_modificada"]
    chamada = caso["chamador_esperado"]
    ref = caso["resultado_esperado"]
    alteracoes = [a for a in relatorio["alteracoes"]
                  if (a["funcao"], a["arquivo"], a["linha"]) ==
                  (alvo["nome"], alvo["arquivo"], alvo["linha_depois"])]
    chamadas = [c for m in alteracoes for c in m["chamadas"]]
    exemplos = [c for c in chamadas
                if (c["chamador"], c["arquivo"], c["linha"], c["chamado"]) ==
                (chamada["nome"], chamada["arquivo"], chamada["linha_depois"], alvo["nome"])]
    observada = exemplos[0] if len(exemplos) == 1 else None
    classe = observada["compatibilidade"] if observada else None
    esperado = ref["compatibilidade_da_chamada"]
    testes = {
        "funcao_e_definicao": len(alteracoes) == 1,
        "chamador_arquivo_e_linha": bool(observada and observada["dependencia_direta"]),
        "compatibilidade": classe == esperado and (
            (classe == "incompativel") == ref["deve_emitir_alerta_de_incompatibilidade"]
        ),
    }
    return {
        "caso": caso["id"], "escopo": relatorio["escopo"],
        "commit_antes": caso["commit_antes"], "commit_depois": caso["commit_depois"],
        "esperado": {"funcao": alvo["nome"], "arquivo": alvo["arquivo"], "linha": alvo["linha_depois"],
                     "chamador": chamada["nome"], "local": f"{chamada['arquivo']}:{chamada['linha_depois']}",
                     "compatibilidade": esperado},
        "obtido": {"funcao": alteracoes[0]["funcao"] if alteracoes else None,
                   "chamada_rotulada": observada, "resumo": relatorio["resumo"]},
        "verificacoes": testes, "aprovado": all(testes.values()),
        "outras_chamadas_sem_rotulo": [c for c in chamadas if c not in exemplos],
    }


def main():
    parser = argparse.ArgumentParser(description="Executa os dois casos do Requests pela CLI e confere a referência.")
    parser.add_argument("--salvar", action="store_true", help="Atualiza os relatórios em resultados/.")
    args = parser.parse_args()
    dados = json.loads((CASOS / "requests-jeu-evaluation.json").read_text(encoding="utf-8"))
    resultados = []
    if args.salvar:
        SAIDAS.mkdir(exist_ok=True)
    for caso in dados["casos"]:
        texto, relatorio = rodar(caso)
        comp = comparar(caso, relatorio)
        resultados.append(comp)
        print(texto)
        print("CONFERÊNCIA COM A REFERÊNCIA")
        for chave, ok in comp["verificacoes"].items():
            print(f"  [{'OK' if ok else 'FALHOU'}] {CRITERIOS[chave]}")
        print(f"  Chamadas adicionais sem rótulo: {len(comp['outras_chamadas_sem_rotulo'])}\n")
        if args.salvar:
            (SAIDAS / f"{caso['id']}.txt").write_text(texto, encoding="utf-8")
    n = sum(r["aprovado"] for r in resultados)
    print(f"Resultado: {n}/{len(resultados)} casos de referência aprovados.")
    print("O conjunto avalia uma chamada por caso. Não mede a precisão global do grafo.")
    if args.salvar:
        (SAIDAS / "comparacao.json").write_text(
            json.dumps(resultados, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    return 0 if resultados and n == len(resultados) else 1


if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, KeyError) as e:
        print(f"Falha na avaliação: {e}", file=sys.stderr)
        raise SystemExit(1)
