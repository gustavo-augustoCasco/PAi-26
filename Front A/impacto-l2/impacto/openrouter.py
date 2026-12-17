"""OpenRouter inference client. The process reads its API key from the environment."""
import json
import os
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE = "https://openrouter.ai/api/v1"
ERROS_HTTP = {
    400: "The request was rejected. Check the configured model.",
    401: "The key was rejected. Check the workspace API key.",
    402: "Credits or budget are unavailable for this key.",
    403: "The workspace does not permit this key, model, or request.",
    404: "The requested resource or model is unavailable for this key.",
    429: "The temporary rate limit was reached.",
}


class ErroOpenRouter(RuntimeError):
    pass


class SemRedirecionamento(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _requisitar(caminho, dados=None):
    chave = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not chave or any(not c.isascii() or not c.isprintable() or c.isspace() for c in chave):
        raise ErroOpenRouter("Set OPENROUTER_API_KEY to the workspace API key.")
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
            motivo = ERROS_HTTP.get(erro.code, "Unexpected HTTP response from OpenRouter.")
        # The error body may contain parts of the submitted context.
        raise ErroOpenRouter(f"HTTP {erro.code}. {motivo}") from None
    except (URLError, OSError, HTTPException) as erro:
        raise ErroOpenRouter("The OpenRouter connection failed or timed out.") from erro
    if len(bruto) > limite:
        raise ErroOpenRouter("The OpenRouter response exceeded the size limit.")
    try:
        conteudo = json.loads(bruto)
    except (ValueError, RecursionError):
        raise ErroOpenRouter("OpenRouter returned invalid JSON.") from None
    if not isinstance(conteudo, dict) or "error" in conteudo:
        raise ErroOpenRouter("OpenRouter did not complete the request.")
    return conteudo


def listar_modelos():
    """Get the model catalog for the API key without sending code."""
    dados = _requisitar("/models/user").get("data")
    if not isinstance(dados, list):
        raise ErroOpenRouter("The model catalog returned an unexpected format.")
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
        raise ErroOpenRouter("OpenRouter returned no model content.") from None
    if escolha.get("finish_reason") in ("length", "content_filter", "error"):
        raise ErroOpenRouter("The model response was incomplete or blocked.")
    if not isinstance(mensagem, str) or not mensagem.strip():
        raise ErroOpenRouter("The model returned no text.")
    modelo_usado = resposta.get("model")
    return mensagem, modelo_usado if isinstance(modelo_usado, str) and modelo_usado.isprintable() else modelo
