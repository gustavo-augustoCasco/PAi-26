"""Local analysis API used by the command-line interface."""
from __future__ import annotations

from collections import Counter

from .assinatura import descrever, diferencas, verificar
from .diferencas import ler_diff
from .entradas import Entrada, ErroEntrada, abrir, dentro
from .grafo import Grafo, Indice


def _indexar(arquivo, dados, versao, avisos):
    try:
        return Indice(arquivo, dados)
    except (SyntaxError, ValueError, UnicodeError, RecursionError, LookupError) as e:
        avisos.append(f"{arquivo} ({versao}) could not be analyzed. {e}")
        return None


def _ler_indices(entrada, pares, avisos):
    antes, depois = {}, {}
    novos = {b.arquivo: b for _, b in pares if b.arquivo}
    for a, _ in pares:
        if not a.arquivo:
            continue
        try:
            dados = entrada.ler_antes(a.arquivo)
        except OSError as e:
            raise ErroEntrada(f"Could not read {a.arquivo} in the before snapshot. {e}") from e
        a.conferir(dados)
        indice = _indexar(a.arquivo, dados, "before", avisos)
        if indice:
            antes[a.arquivo] = indice

    faltantes = novos.keys() - set(entrada.arquivos)
    if faltantes:
        raise ErroEntrada("Files from the diff are missing from the after snapshot: " + ", ".join(sorted(faltantes)))
    for arquivo in entrada.arquivos:
        try:
            dados = entrada.ler_depois(arquivo)
        except (OSError, ErroEntrada) as e:
            avisos.append(f"Could not read {arquivo}. {e}")
            continue
        if arquivo in novos:
            novos[arquivo].conferir(dados)
        indice = _indexar(arquivo, dados, "after", avisos)
        if indice:
            depois[arquivo] = indice
    return antes, depois


def _afetadas(lado, indice, versao, avisos):
    if not lado.arquivo or not indice:
        return set()
    nomes, fora = indice.internas(lado.linhas)
    if fora:
        primeiras = ", ".join(map(str, fora[:8])) + ("…" if len(fora) > 8 else "")
        avisos.append(f"{lado.arquivo} ({versao}) · lines outside function definitions: {primeiras}.")
    return nomes


def _revisar(grafo, nome, alvo):
    for ligacao, chamada in grafo.entradas.get(nome, []):
        estado, motivo = verificar(alvo.no, chamada)
        yield {
            **ligacao, "direct_dependency": True,
            "compatibility": estado, "rationale": motivo,
        }


def _alteracoes(pares, anteriores, posteriores, grafo, avisos):
    saida = []
    for a, b in pares:
        antigo, novo = anteriores.get(a.arquivo), posteriores.get(b.arquivo)
        nomes = _afetadas(a, antigo, "before", avisos) | _afetadas(b, novo, "after", avisos)
        if (a.arquivo and not antigo) or (b.arquivo and not novo):
            avisos.append(f"Incomplete comparison for {b.arquivo or a.arquivo}.")
            continue
        for nome in sorted(nomes):
            anteriores_do_nome = [f for f in antigo.funcoes if f.nome == nome] if antigo else []
            atuais_do_nome = [f for f in novo.funcoes if f.nome == nome] if novo else []
            if len(anteriores_do_nome) > 1 or len(grafo.definicoes.get(nome, [])) > 1:
                avisos.append(f"{nome} has multiple definitions. The match is uncertain.")
                continue
            if not atuais_do_nome:
                avisos.append(f"{nome} was removed or renamed. No reliable match in the updated source.")
                continue
            alvo = atuais_do_nome[0]
            anterior = anteriores_do_nome[0] if anteriores_do_nome else None
            if not anterior:
                avisos.append(f"{nome} is new or was renamed. No reliable match in the previous source.")
            mudancas = diferencas(anterior.no, alvo.no) if anterior else ["new or renamed"]
            saida.append({
                "function": nome, "file": alvo.arquivo, "line": alvo.no.lineno,
                "before_line": anterior.no.lineno if anterior else None,
                "change_types": mudancas,
                "before_signature": descrever(anterior.no) if anterior else None,
                "after_signature": descrever(alvo.no),
                "calls": list(_revisar(grafo, nome, alvo)),
            })
    return sorted(saida, key=lambda a: (a["file"], a["line"]))


def executar(entrada: Entrada, *, ia: bool = False, modelo: str | None = None) -> dict:
    """Analyze code and its diff. The optional model uses the evidence found here."""
    avisos = list(entrada.avisos)
    pares = []
    for a, b in ler_diff(entrada.diff):
        caminhos = [lado.arquivo for lado in (a, b) if lado.arquivo is not None]
        if not any(dentro(p, entrada.escopo) and p.endswith(".py") for p in caminhos):
            continue
        if len(set(caminhos)) > 1:
            avisos.append(f"Different paths in the diff ({a.arquivo} → {b.arquivo}). "
                          "Renamed files require manual matching in this prototype.")
            continue
        pares.append((a, b))

    estado = "analyzed"
    if not entrada.diff.strip():
        estado = "empty_diff"
    elif not pares:
        estado = "no_python_changes"
    # Build the graph only if the diff provides a starting point.
    anteriores, posteriores = _ler_indices(entrada, pares, avisos) if pares else ({}, {})
    if pares and not any(a.arquivo in anteriores or b.arquivo in posteriores for a, b in pares):
        raise ErroEntrada("The analysis could not read any modified file. " + " ".join(avisos))
    grafo = Grafo(posteriores)
    alteracoes = _alteracoes(pares, anteriores, posteriores, grafo, avisos)
    if pares and not alteracoes and any(
        (a.arquivo and a.arquivo not in anteriores) or (b.arquivo and b.arquivo not in posteriores)
        for a, b in pares
    ):
        raise ErroEntrada("Could not compare the modified functions. " + " ".join(avisos))
    chamadas = [c for m in alteracoes for c in m["calls"]]
    contagem = Counter(c["compatibility"] for c in chamadas)
    dados = grafo.dados()
    resultado = {
        "schema_version": 2, "source": entrada.origem, "mode": entrada.modo,
        "scope": list(entrada.escopo), "status": estado,
        "summary": {
            "indexed_files": len(posteriores), "definitions": len(dados["nodes"]),
            "edges": len(grafo.ligacoes), "unresolved_calls": len(grafo.pendentes),
            "modified_functions": len(alteracoes), "functions_to_review": len({c["caller"] for c in chamadas}),
            "call_sites": len(chamadas),
            **{k: contagem[k] for k in ("compatible", "incompatible", "inconclusive")},
        },
        "changes": alteracoes, "warnings": avisos, "graph": dados,
    }
    if ia:
        from .ia import enriquecer

        enriquecer(entrada, resultado, anteriores, posteriores, modelo)
    return resultado


def analisar(*, repo=None, antes=None, depois=None, diff=None, escopo=None,
             ia: bool = False, modelo: str | None = None) -> dict:
    """Return a serializable dictionary independent of the CLI and output files."""
    try:
        entrada = abrir(repo=repo, antes=antes, depois=depois, diff=diff, escopo=escopo)
        return executar(entrada, ia=ia, modelo=modelo)
    except OSError as e:
        raise ErroEntrada(f"Could not access files or run Git. {e}") from e
