"""A model served behind an OpenAI-compatible chat API. No PyTorch needed.

For testing a hosted model without any training: free tiers (Groq, OpenRouter,
Google AI Studio...) or a local server (vLLM, Ollama). Evaluation only.

    export LLM_API_KEY=...
    python -m merge_resolver.evaluate --model api:<model name> \
           --api-base https://api.groq.com/openai/v1 \
           --data "dataset_B.part*.jsonl.gz" --partition validation --sample 200 \
           --requests-per-minute 20 --cache runs/api_cache.jsonl --out runs/api_report.json

Only send public data (sources A, B, D) to an external provider, never the client's code.
Every answer is written to the cache file at once: a run stopped by a rate
limit resumes where it stopped.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path


class Answer:
    def __init__(self, text: str):
        self.text, self.token_ids = text, []


class APIResolver:
    def __init__(self, model: str, base_url: str, api_key: str | None = None,
                 requests_per_minute: float = 20, cache: str | None = None,
                 max_retries: int = 6, timeout: float = 120):
        self.model = model
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key if api_key is not None else os.environ.get("LLM_API_KEY", "")
        self.min_interval = 60.0 / requests_per_minute if requests_per_minute else 0.0
        self.max_retries, self.timeout = max_retries, timeout
        self._last_call = 0.0
        self.cache_path = Path(cache) if cache else None
        self._cache: dict[str, str] = {}
        if self.cache_path and self.cache_path.exists():
            for line in self.cache_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    self._cache[rec["key"]] = rec["text"]

    def _key(self, prompt: str, max_new_tokens: int, temperature: float, sample: int) -> str:
        raw = json.dumps([self.model, prompt, max_new_tokens, temperature, sample])
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()

    def _call(self, prompt: str, max_new_tokens: int, temperature: float) -> str:
        body = json.dumps({
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": max_new_tokens,
            "temperature": temperature,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        for attempt in range(self.max_retries + 1):
            wait = self._last_call + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            try:
                request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = json.loads(response.read().decode("utf-8"))
                return data["choices"][0]["message"].get("content") or ""
            except urllib.error.HTTPError as exc:
                retryable = exc.code == 429 or exc.code >= 500
                if not retryable or attempt == self.max_retries:
                    detail = exc.read().decode("utf-8", "replace")[:300]
                    raise RuntimeError(f"API error {exc.code}: {detail}") from exc
                pause = exc.headers.get("Retry-After")
                time.sleep(float(pause) if pause and pause.replace(".", "", 1).isdigit()
                           else min(60.0, 2.0 ** attempt))
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt == self.max_retries:
                    raise RuntimeError(f"API unreachable: {exc}") from exc
                time.sleep(min(60.0, 2.0 ** attempt))
        raise RuntimeError("unreachable")

    def generate(self, prompts, num_samples=1, max_new_tokens=2048, temperature=0.0):
        results = []
        for prompt in prompts:
            answers = []
            for sample in range(num_samples):
                key = self._key(prompt, max_new_tokens, temperature, sample)
                if key not in self._cache:
                    self._cache[key] = self._call(prompt, max_new_tokens, temperature)
                    if self.cache_path:
                        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                        with open(self.cache_path, "a", encoding="utf-8") as f:
                            f.write(json.dumps({"key": key, "model": self.model,
                                                "text": self._cache[key]}, ensure_ascii=False) + "\n")
                answers.append(Answer(self._cache[key]))
            results.append(answers)
        return results
