"""Cliente de inferência do OpenRouter. A chave fica no ambiente do processo."""
import json
import os
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE = "https://openrouter.ai/api/v1"
ERROS_HTTP = {
    400: "Requisição rejeitada. Confira o modelo configurado.",
    401: "Chave recusada. Confira a chave de API do workspace.",
    402: "Créditos ou orçamento indisponíveis para esta chave.",
    403: "A chave, o modelo ou a requisição não tem permissão no workspace.",
    404: "O recurso ou modelo solicitado não está disponível para esta chave.",
    429: "Limite temporário de requisições atingido.",
}


class ErroOpenRouter(RuntimeError):
    pass


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _requisitar(caminho, dados=None):
    chave = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not chave or any(not c.isascii() or not c.isprintable() or c.isspace() for c in chave):
        raise ErroOpenRouter("Configure OPENROUTER_API_KEY com a chave de API do workspace.")
    corpo = json.dumps(dados, ensure_ascii=False).encode("utf-8") if dados is not None else None
    pedido = Request(BASE + caminho, data=corpo, headers={
        "Authorization": "Bearer " + chave,
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    limite = 8 * 1024 * 1024
    try:
        with build_opener(SemRedirecionamento()).open(pedido, timeout=45) as resposta:
            bruto = resposta.read(limite + 1)
    except HTTPError as erro:
        with erro:
            motivo = ERROS_HTTP.get(erro.code, "Resposta HTTP inesperada do OpenRouter.")
        # O corpo do erro pode repetir partes do contexto enviado.
        raise ErroOpenRouter(f"HTTP {erro.code}. {motivo}") from None
    except (URLError, OSError, HTTPException) as erro:
        raise ErroOpenRouter("Falha de conexão ou tempo limite do OpenRouter.") from erro
    if len(bruto) > limite:
        raise ErroOpenRouter("A resposta do OpenRouter excedeu o limite de leitura.")
    try:
        conteudo = json.loads(bruto)
    except (ValueError, RecursionError):
        raise ErroOpenRouter("O OpenRouter devolveu uma resposta JSON inválida.") from None
    if not isinstance(conteudo, dict) or "error" in conteudo:
        raise ErroOpenRouter("O OpenRouter não concluiu a requisição.")
    return conteudo


def listar_modelos():
    """Consulta o catálogo filtrado pela chave, sem enviar código ao OpenRouter."""
    dados = _requisitar("/models/user").get("data")
    if not isinstance(dados, list):
        raise ErroOpenRouter("O catálogo retornou um formato inesperado.")
    return sorted({m["id"] for m in dados if isinstance(m, dict)
                   and isinstance(m.get("id"), str) and m["id"].isprintable()})


def completar(modelo, mensagens):
    resposta = _requisitar("/chat/completions", {
        "model": modelo, "messages": mensagens, "stream": False, "max_tokens": 3000,
    })
    try:
        escolha = resposta["choices"][0]
        mensagem = escolha["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise ErroOpenRouter("O OpenRouter não retornou conteúdo do modelo.") from None
    if escolha.get("finish_reason") in ("length", "content_filter", "error"):
        raise ErroOpenRouter("A resposta do modelo ficou incompleta ou foi bloqueada.")
    if not isinstance(mensagem, str) or not mensagem.strip():
        raise ErroOpenRouter("O modelo não retornou texto.")
    modelo_usado = resposta.get("model")
    return mensagem, modelo_usado if isinstance(modelo_usado, str) and modelo_usado.isprintable() else modelo
