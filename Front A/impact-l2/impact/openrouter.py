"""OpenRouter inference client. The process reads its API key from the environment."""
import json
import os
from http.client import HTTPException
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

BASE = "https://openrouter.ai/api/v1"
HTTP_ERROR_MESSAGES = {
    400: "The request was rejected. Check the configured model.",
    401: "The key was rejected. Check the workspace API key.",
    402: "Credits or budget are unavailable for this key.",
    403: "The workspace does not permit this key, model, or request.",
    404: "The requested resource or model is unavailable for this key.",
    429: "The temporary rate limit was reached.",
}


class OpenRouterError(RuntimeError):
    pass


class NoRedirectHandler(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _request(path, data=None):
    key = os.environ.get("OPENROUTER_API_KEY", "").strip()
    if not key or any(not c.isascii() or not c.isprintable() or c.isspace() for c in key):
        raise OpenRouterError("Set OPENROUTER_API_KEY to the workspace API key.")
    body = json.dumps(data, ensure_ascii=False).encode("utf-8") if data is not None else None
    request = Request(BASE + path, data=body, headers={
        "Authorization": "Bearer " + key,
        "Content-Type": "application/json",
        "Accept": "application/json",
    })
    size_limit = 8 * 1024 * 1024
    try:
        with build_opener(NoRedirectHandler()).open(request, timeout=45) as response:
            raw = response.read(size_limit + 1)
    except HTTPError as error:
        with error:
            reason = HTTP_ERROR_MESSAGES.get(error.code, "Unexpected HTTP response from OpenRouter.")
        # The error body may contain parts of the submitted context.
        raise OpenRouterError(f"HTTP {error.code}. {reason}") from None
    except (URLError, OSError, HTTPException) as error:
        raise OpenRouterError("The OpenRouter connection failed or timed out.") from error
    if len(raw) > size_limit:
        raise OpenRouterError("The OpenRouter response exceeded the size limit.")
    try:
        content = json.loads(raw)
    except (ValueError, RecursionError):
        raise OpenRouterError("OpenRouter returned invalid JSON.") from None
    if not isinstance(content, dict) or "error" in content:
        raise OpenRouterError("OpenRouter did not complete the request.")
    return content


def list_models():
    """Get the model catalog for the API key without sending code."""
    data = _request("/models/user").get("data")
    if not isinstance(data, list):
        raise OpenRouterError("The model catalog returned an unexpected format.")
    return sorted({m["id"] for m in data if isinstance(m, dict)
                   and isinstance(m.get("id"), str) and m["id"].isprintable()})


def complete(model, messages):
    response = _request("/chat/completions", {
        "model": model, "messages": messages, "stream": False, "max_tokens": 3000,
    })
    try:
        choice = response["choices"][0]
        message = choice["message"]["content"]
    except (KeyError, IndexError, TypeError):
        raise OpenRouterError("OpenRouter returned no model content.") from None
    if choice.get("finish_reason") in ("length", "content_filter", "error"):
        raise OpenRouterError("The model response was incomplete or blocked.")
    if not isinstance(message, str) or not message.strip():
        raise OpenRouterError("The model returned no text.")
    returned_model = response.get("model")
    return message, returned_model if isinstance(returned_model, str) and returned_model.isprintable() else model
