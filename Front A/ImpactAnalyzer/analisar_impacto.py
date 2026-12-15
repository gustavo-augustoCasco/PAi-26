#!/usr/bin/env python3
"""Interface de terminal do protótipo de análise de impacto da frente A."""
import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

from impacto import ErroEntrada, analisar
from impacto.openrouter import ErroOpenRouter, listar_modelos

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"   # Front A/.env


def carregar_env(arquivo=ENV_FILE):
    """Lê Front A/.env (CHAVE=valor por linha). Variáveis já definidas no terminal prevalecem."""
    if not arquivo.is_file():
        return
    for linha in arquivo.read_text(encoding="utf-8-sig").splitlines():
        linha = linha.strip()
        if not linha or linha.startswith("#") or "=" not in linha:
            continue
        chave, valor = (parte.strip() for parte in linha.split("=", 1))
        valor = valor.strip("\"'")
        if chave and valor and not os.environ.get(chave):
            os.environ[chave] = valor


ROTULOS = {"incompativel": "INCOMPATÍVEL", "compativel": "COMPATÍVEL", "inconclusiva": "INCONCLUSIVA"}
ROTULOS_IA = {
    "impacto_possivel": "POSSÍVEL IMPACTO", "sem_evidencia": "SEM EVIDÊNCIA",
    "inconclusivo": "INCONCLUSIVO",
}


def formatar_ia(ia):
    linhas = ["", "ANÁLISE DE COMPORTAMENTO · OPENROUTER"]
    if ia.get("modelo_usado"):
        linhas.append(f"Modelo: {ia['modelo_usado']}")
    for uso in ia["avaliacoes"]:
        locais = ", ".join(map(str, uso["linhas"]))
        linhas.extend([
            "", f"{uso['chamador']} · {uso['arquivo']}:{locais}",
            f"  {ROTULOS_IA[uso['estado']]} — {uso['impacto']}",
        ])
        if uso["evidencia"]:
            evid = uso["evidencia"]
            local = f"linha {evid['linha']} do chamador" if "linha" in evid else "diff da função alterada"
            linhas.append(f"  Evidência ({local}): {evid['trecho']}")
        if uso["teste_sugerido"]:
            linhas.append(f"  Teste sugerido: {uso['teste_sugerido']}")
    if ia["avaliacoes"]:
        linhas.append("Confira as hipóteses no código ou com testes.")
    linhas.extend(f"- {aviso}" for aviso in ia["avisos"])
    return linhas


def formatar(r, detalhes=False):
    linhas = [f"ANÁLISE DE IMPACTO — {r['origem']}", "Escopo: " + ", ".join(r["escopo"])]
    s = r["resumo"]
    if r["estado"] == "diff_vazio":
        linhas.append("Diff vazio. Nenhuma alteração para analisar.")
        if r["modo"] == "git":
            linhas.append("Arquivos novos ainda não adicionados ao Git ficam fora da comparação.")
    elif r["estado"] == "sem_trechos_python":
        linhas.append("Nenhum trecho Python analisável no diff para este escopo.")
    else:
        linhas += [
            f"Grafo: {s['arquivos_indexados']} arquivos · {s['definicoes']} definições · "
            f"{s['ligacoes']} chamadas internas identificadas.",
            f"Funções a revisar: {s['funcoes_a_revisar']} · Locais de chamada: {s['locais_de_chamada']}",
        ]
        if not r["alteracoes"]:
            linhas.append("Nenhuma função posterior pôde ser associada às alterações.")
    for m in r["alteracoes"]:
        linhas += ["", f"Função alterada: {m['funcao']}", f"Definição: {m['arquivo']}:{m['linha']}",
                   "Mudança: " + ", ".join(m["mudancas"])]
        if m["assinatura_antes"] and m["assinatura_antes"] != m["assinatura_depois"]:
            linhas.append(f"Antes:  {m['assinatura_antes']}")
            linhas.append(f"Depois: {m['assinatura_depois']}")
        else:
            linhas.append("Assinatura atual: " + m["assinatura_depois"])
        if not m["chamadas"]:
            linhas.append("Nenhum chamador identificado nos arquivos analisados.")
        ultimo = None
        for c in m["chamadas"]:
            if c["chamador"] != ultimo:
                linhas += ["", f"Função a revisar: {c['chamador']}",
                           f"Dependência direta: sim. Chama {c['chamado']}, que foi alterada."]
                ultimo = c["chamador"]
            linhas += [
                f"  {c['arquivo']}:{c['linha']}  |  {c['trecho']}",
                f"  Assinatura {ROTULOS[c['compatibilidade']]} — {c['justificativa']}",
            ]
    pendentes = r["grafo"]["nao_resolvidas"]
    if pendentes:
        linhas += ["", f"Limites do grafo · {len(pendentes)} chamadas sem destino interno confirmado.",
                   "A contagem inclui código externo e funções nativas. Não representa erros."]
        if detalhes:
            motivos = Counter(c["motivo"] for c in pendentes)
            linhas.extend(f"  {n} × {motivo}" for motivo, n in motivos.most_common())
            for c in pendentes:
                linhas.append(f"  {c['arquivo']}:{c['linha']} · {c['chamador']} → "
                              f"{c['expressao']} · {c['motivo']}")
        else:
            linhas.append("Consulte --detalhes ou --json para ver essas chamadas.")
    if r["avisos"]:
        linhas += ["", "Observações"] + ["- " + a for a in r["avisos"]]
    if "ia" in r:
        linhas += formatar_ia(r["ia"])
    return "\n".join(linhas)


def argumentos(argv):
    p = argparse.ArgumentParser(
        description="Localiza chamadas diretas a funções Python alteradas e confere seus argumentos.",
        epilog="Use --repo PASTA, --antes PASTA --depois PASTA --diff ARQUIVO ou --listar-modelos.",
        allow_abbrev=False,
    )
    p.add_argument("--repo", metavar="PASTA", help=(
        "Compara HEAD com arquivos salvos e acompanhados pelo Git, incluindo alterações "
        "preparadas e não preparadas. Arquivos novos não adicionados ao Git ficam de fora."))
    p.add_argument("--antes", metavar="PASTA", help="Código anterior exportado.")
    p.add_argument("--depois", metavar="PASTA", help="Código posterior exportado.")
    p.add_argument("--diff", metavar="ARQUIVO", help="Diff unificado das duas versões exportadas.")
    p.add_argument("--escopo", nargs="+", action="extend", metavar="CAMINHO",
                   help="Pastas ou arquivos relativos à raiz. Inclua também os possíveis chamadores.")
    p.add_argument("--ia", action="store_true",
                   help="Envia trechos de código ao OpenRouter. Use com código público ou não classificado autorizado.")
    p.add_argument("--modelo", metavar="ID", help="Modelo do OpenRouter. Também aceita OPENROUTER_MODEL.")
    p.add_argument("--listar-modelos", action="store_true",
                   help="Consulta os modelos disponíveis para a chave de API, sem enviar código.")
    saida = p.add_mutually_exclusive_group()
    saida.add_argument("--json", action="store_true", help="Resultado estruturado com o grafo completo do escopo.")
    saida.add_argument("--detalhes", action="store_true", help="Lista também as chamadas sem destino confirmado.")
    args = p.parse_args(argv)
    pastas = [args.antes, args.depois, args.diff]
    if args.listar_modelos:
        if args.repo is not None or any(x is not None for x in pastas) or any(
            (args.escopo, args.ia, args.modelo, args.detalhes)
        ):
            p.error("--listar-modelos aceita apenas --json como opção adicional.")
        return args
    if args.modelo is not None and not args.ia:
        p.error("--modelo exige --ia.")
    if (args.repo is None and not all(pastas)) or (args.repo is not None and any(x is not None for x in pastas)):
        p.error("Escolha apenas --repo ou o conjunto --antes, --depois e --diff.")
    return args


def main(argv=None):
    a = argumentos(argv)
    if a.listar_modelos or a.ia:
        carregar_env()
    if a.listar_modelos:
        try:
            modelos = listar_modelos()
        except ErroOpenRouter as erro:
            print(f"Erro: {erro}", file=sys.stderr)
            return 1
        print(json.dumps(modelos, ensure_ascii=False, indent=2) if a.json else
              ("\n".join(modelos) or "Nenhum modelo retornado para esta chave."))
        return 0
    try:
        r = analisar(repo=a.repo, antes=a.antes, depois=a.depois, diff=a.diff, escopo=a.escopo,
                     ia=a.ia, modelo=a.modelo)
    except ErroEntrada as erro:
        print(f"Erro: {erro}", file=sys.stderr)
        return 1
    print(json.dumps(r, ensure_ascii=False, indent=2) if a.json else formatar(r, a.detalhes))
    return 1 if r.get("ia", {}).get("estado") == "erro" else 0


if __name__ == "__main__":
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
