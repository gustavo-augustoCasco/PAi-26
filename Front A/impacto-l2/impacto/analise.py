"""API de análise local. A interface de terminal é um consumidor deste resultado."""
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
        avisos.append(f"{arquivo} ({versao}) não pôde ser analisado. {e}")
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
            raise ErroEntrada(f"Falha ao ler {a.arquivo} na versão anterior. {e}") from e
        a.conferir(dados)
        indice = _indexar(a.arquivo, dados, "antes", avisos)
        if indice:
            antes[a.arquivo] = indice

    faltantes = novos.keys() - set(entrada.arquivos)
    if faltantes:
        raise ErroEntrada("Arquivos do diff ausentes na versão posterior: " + ", ".join(sorted(faltantes)))
    for arquivo in entrada.arquivos:
        try:
            dados = entrada.ler_depois(arquivo)
        except (OSError, ErroEntrada) as e:
            avisos.append(f"Não foi possível ler {arquivo}. {e}")
            continue
        if arquivo in novos:
            novos[arquivo].conferir(dados)
        indice = _indexar(arquivo, dados, "depois", avisos)
        if indice:
            depois[arquivo] = indice
    return antes, depois


def _afetadas(lado, indice, versao, avisos):
    if not lado.arquivo or not indice:
        return set()
    nomes, fora = indice.internas(lado.linhas)
    if fora:
        primeiras = ", ".join(map(str, fora[:8])) + ("…" if len(fora) > 8 else "")
        avisos.append(f"{lado.arquivo} ({versao}) · linhas fora de funções: {primeiras}.")
    return nomes


def _revisar(grafo, nome, alvo):
    for ligacao, chamada in grafo.entradas.get(nome, []):
        estado, motivo = verificar(alvo.no, chamada)
        yield {
            **ligacao, "dependencia_direta": True,
            "compatibilidade": estado, "justificativa": motivo,
        }


def _alteracoes(pares, anteriores, posteriores, grafo, avisos):
    saida = []
    for a, b in pares:
        antigo, novo = anteriores.get(a.arquivo), posteriores.get(b.arquivo)
        nomes = _afetadas(a, antigo, "antes", avisos) | _afetadas(b, novo, "depois", avisos)
        if (a.arquivo and not antigo) or (b.arquivo and not novo):
            avisos.append(f"Comparação incompleta em {b.arquivo or a.arquivo}.")
            continue
        for nome in sorted(nomes):
            anteriores_do_nome = [f for f in antigo.funcoes if f.nome == nome] if antigo else []
            atuais_do_nome = [f for f in novo.funcoes if f.nome == nome] if novo else []
            if len(anteriores_do_nome) > 1 or len(grafo.definicoes.get(nome, [])) > 1:
                avisos.append(f"{nome} tem mais de uma definição. Correspondência incerta.")
                continue
            if not atuais_do_nome:
                avisos.append(f"{nome} foi removida ou renomeada. Não há correspondência posterior segura.")
                continue
            alvo = atuais_do_nome[0]
            anterior = anteriores_do_nome[0] if anteriores_do_nome else None
            if not anterior:
                avisos.append(f"{nome} é nova ou foi renomeada. Sem correspondência anterior segura.")
            mudancas = diferencas(anterior.no, alvo.no) if anterior else ["nova ou renomeada"]
            saida.append({
                "funcao": nome, "arquivo": alvo.arquivo, "linha": alvo.no.lineno,
                "linha_antes": anterior.no.lineno if anterior else None,
                "mudancas": mudancas,
                "assinatura_antes": descrever(anterior.no) if anterior else None,
                "assinatura_depois": descrever(alvo.no),
                "chamadas": list(_revisar(grafo, nome, alvo)),
            })
    return sorted(saida, key=lambda a: (a["arquivo"], a["linha"]))


def executar(entrada: Entrada, *, ia: bool = False, modelo: str | None = None) -> dict:
    """Analisa código e diff. A consulta opcional ao modelo usa as evidências encontradas."""
    avisos = list(entrada.avisos)
    pares = []
    for a, b in ler_diff(entrada.diff):
        caminhos = [lado.arquivo for lado in (a, b) if lado.arquivo is not None]
        if not any(dentro(p, entrada.escopo) and p.endswith(".py") for p in caminhos):
            continue
        if len(set(caminhos)) > 1:
            avisos.append(f"Caminhos diferentes no diff ({a.arquivo} → {b.arquivo}). "
                          "O piloto não presume equivalência entre arquivos renomeados.")
            continue
        pares.append((a, b))

    estado = "analisado"
    if not entrada.diff.strip():
        estado = "diff_vazio"
    elif not pares:
        estado = "sem_trechos_python"
    # Sem um ponto de partida no diff, construir o grafo não traria candidatos.
    anteriores, posteriores = _ler_indices(entrada, pares, avisos) if pares else ({}, {})
    if pares and not any(a.arquivo in anteriores or b.arquivo in posteriores for a, b in pares):
        raise ErroEntrada("Nenhum arquivo alterado pôde ser analisado. " + " ".join(avisos))
    grafo = Grafo(posteriores)
    alteracoes = _alteracoes(pares, anteriores, posteriores, grafo, avisos)
    if pares and not alteracoes and any(
        (a.arquivo and a.arquivo not in anteriores) or (b.arquivo and b.arquivo not in posteriores)
        for a, b in pares
    ):
        raise ErroEntrada("Não foi possível comparar as funções alteradas. " + " ".join(avisos))
    chamadas = [c for m in alteracoes for c in m["chamadas"]]
    contagem = Counter(c["compatibilidade"] for c in chamadas)
    dados = grafo.dados()
    resultado = {
        "versao_formato": 1, "origem": entrada.origem, "modo": entrada.modo,
        "escopo": list(entrada.escopo), "estado": estado,
        "resumo": {
            "arquivos_indexados": len(posteriores), "definicoes": len(dados["nos"]),
            "ligacoes": len(grafo.ligacoes), "nao_resolvidas": len(grafo.pendentes),
            "funcoes_alteradas": len(alteracoes), "funcoes_a_revisar": len({c["chamador"] for c in chamadas}),
            "locais_de_chamada": len(chamadas),
            **{k: contagem[k] for k in ("compativel", "incompativel", "inconclusiva")},
        },
        "alteracoes": alteracoes, "avisos": avisos, "grafo": dados,
    }
    if ia:
        from .ia import enriquecer

        enriquecer(entrada, resultado, anteriores, posteriores, modelo)
    return resultado


def analisar(*, repo=None, antes=None, depois=None, diff=None, escopo=None,
             ia: bool = False, modelo: str | None = None) -> dict:
    """Retorna um dicionário serializável, independente de terminal e de arquivos de saída."""
    try:
        entrada = abrir(repo=repo, antes=antes, depois=depois, diff=diff, escopo=escopo)
        return executar(entrada, ia=ia, modelo=modelo)
    except OSError as e:
        raise ErroEntrada(f"Falha ao acessar arquivos ou executar o Git. {e}") from e
