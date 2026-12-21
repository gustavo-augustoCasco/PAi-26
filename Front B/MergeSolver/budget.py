"""Spending limits for paid runs.

    Catalog   OpenRouter's public list of models: prices, and whether a model can stop thinking.
              Read without any key.
    Budget    a hard cap in $ and in API calls, safe with requests running in parallel: before a
              request is sent, its worst possible cost (whole prompt + the longest answer allowed)
              is reserved; when it returns, the reservation becomes what OpenRouter charged. A
              request whose worst case does not fit is never sent.
"""
from __future__ import annotations

import json
import re
import threading
import urllib.parse
import urllib.request
from dataclasses import dataclass

MODELS_URL = "https://openrouter.ai/api/v1/models"
KEY_URL = "https://openrouter.ai/api/v1/key"

# Real tokenizers count about a third more than this regex on code; rounded up for safety.
_WORD = re.compile(r"\w+|[^\w\s]")
TOKEN_FACTOR = 1.5


def approx_tokens(text: str) -> int:
    return int(len(_WORD.findall(text)) * TOKEN_FACTOR) + 8


class BudgetExceeded(RuntimeError):
    """The next request could cost more than what is left of the budget: nothing more is sent."""


@dataclass(frozen=True)
class Price:
    prompt: float                     # $ per prompt token
    completion: float                 # $ per answer token (reasoning tokens included)
    can_stop_thinking: bool = False   # accepts reasoning effort "none"

    def cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        return prompt_tokens * self.prompt + completion_tokens * self.completion


def _get_json(url: str, key: str | None = None, timeout: float = 30) -> dict:
    if urllib.parse.urlsplit(url).scheme != "https":
        raise ValueError("only https")
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_catalog(url: str = MODELS_URL) -> dict[str, Price]:
    """Every OpenRouter model with its current prices (public, no key)."""
    catalog = {}
    for m in _get_json(url)["data"]:
        try:
            prompt, completion = float(m["pricing"]["prompt"]), float(m["pricing"]["completion"])
        except (KeyError, TypeError, ValueError):
            continue
        if prompt < 0 or completion < 0:          # "-1": variable pricing, cannot be capped
            continue
        reasoning = m.get("reasoning") or {}
        efforts = reasoning.get("supported_efforts")
        can_stop = bool(reasoning) and not reasoning.get("mandatory") and (efforts is None or "none" in efforts)
        catalog[m["id"]] = Price(prompt, completion, can_stop)
    return catalog


def key_status(key: str, url: str = KEY_URL) -> tuple[float | None, float | None]:
    """($ left on this key's own limit, $ this key has spent so far), None where OpenRouter does
    not say. Costs nothing."""
    data = _get_json(url, key).get("data") or {}
    remaining, usage = data.get("limit_remaining"), data.get("usage")
    return (None if remaining is None else float(remaining), None if usage is None else float(usage))


class Budget:
    def __init__(self, max_usd: float, max_calls: int):
        self.max_usd, self.max_calls = max_usd, max_calls
        self.spent = 0.0          # $ charged by OpenRouter (or assumed, when it could not say)
        self.reserved = 0.0       # worst-case $ of the requests in flight
        self.calls = 0            # HTTP requests sent, retries included
        self._lock = threading.Lock()

    def reserve(self, worst_case: float) -> float:
        """Before sending one request. Raises BudgetExceeded rather than risk going over."""
        with self._lock:
            if self.calls >= self.max_calls:
                raise BudgetExceeded(f"call cap reached ({self.max_calls} calls)")
            if self.spent + self.reserved + worst_case > self.max_usd:
                raise BudgetExceeded(f"budget reached: ${self.spent:.4f} spent of ${self.max_usd:.2f}")
            self.calls += 1
            self.reserved += worst_case
            return worst_case

    def settle(self, reservation: float, charged: float) -> None:
        """After the request: release its reservation and count what it really cost."""
        with self._lock:
            self.reserved -= reservation
            self.spent += charged
