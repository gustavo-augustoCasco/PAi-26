"""A hosted model behind an OpenAI-compatible chat API: OpenRouter by default. No PyTorch needed.

Evaluation only (a hosted model gives no weights to train). Settings come from
Front B/.env, the same file the OpenRouter script uses:

    OPENROUTER_API_KEY=sk-or-v1-...
    OPENROUTER_MODEL=<model ID from openrouter.ai/models>

    python -m merge_resolver.evaluate --model api --data "dataset_B.part*.jsonl.gz" \
           --partition validation --sample 200 --cache runs/api_cache.jsonl --out runs/api_report.json

`--model api:<model ID>` picks another model for one run. Another OpenAI-compatible
provider or a local server (vLLM, Ollama) still works with `--api-base <URL>`; its key
goes in LLM_API_KEY.

Only send public data (sources A, B, D) to an external provider, never the client's code.
Every answer is written to the cache file at once: a run stopped by a rate
limit or an error resumes where it stopped.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

OPENROUTER_BASE = "https://openrouter.ai/api/v1"
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"   # Front B/.env


def load_env_file() -> None:
    """Read Front B/.env into the environment. Variables already set win."""
    try:
        from dotenv import load_dotenv
    except ImportError:  # python-dotenv missing: rely on real environment variables
        return
    load_dotenv(ENV_FILE)


class Answer:
    def __init__(self, text: str):
        self.text, self.token_ids = text, []


class APIResolver:
    def __init__(self, model: str, base_url: str = OPENROUTER_BASE, api_key: str | None = None,
                 requests_per_minute: float = 20, cache: str | None = None,
                 max_retries: int = 6, timeout: float = 120):
        self.model = model
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.is_openrouter = "openrouter.ai" in base_url
        self.provider = "OpenRouter" if self.is_openrouter else "API"
        if api_key is None:
            api_key = os.environ.get("OPENROUTER_API_KEY" if self.is_openrouter else "LLM_API_KEY", "")
        self.api_key = api_key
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

    @classmethod
    def from_env(cls, model: str | None = None, base_url: str | None = None, **options) -> "APIResolver":
        """Build from Front B/.env, with clear messages when something is missing.

        model: a model ID, or None to use OPENROUTER_MODEL.
        base_url: None for OpenRouter (or OPENROUTER_BASE_URL if set).
        """
        load_env_file()
        base_url = base_url or os.environ.get("OPENROUTER_BASE_URL") or OPENROUTER_BASE
        model = model or os.environ.get("OPENROUTER_MODEL")
        if not model:
            raise SystemExit("No model chosen. Set OPENROUTER_MODEL in Front B/.env "
                             "or pass --model api:<model ID> (IDs at https://openrouter.ai/models).")
        if "openrouter.ai" in base_url:
            key = os.environ.get("OPENROUTER_API_KEY", "")
            if not key:
                raise SystemExit(f"OPENROUTER_API_KEY not found. Copy Front B/.env.example to {ENV_FILE} "
                                 "and paste your key from https://openrouter.ai/keys after the = sign.")
            if not key.startswith("sk-or-"):
                raise SystemExit("OPENROUTER_API_KEY looks incomplete: it should start with 'sk-or-v1-'. "
                                 "Copy the whole key into Front B/.env.")
        return cls(model, base_url, **options)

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
        if self.is_openrouter:
            headers["X-Title"] = "PAi-26 MergeSolver"   # names the app in the OpenRouter activity page
        for attempt in range(self.max_retries + 1):
            wait = self._last_call + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            try:
                request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                retryable = exc.code == 429 or exc.code >= 500
                if not retryable or attempt == self.max_retries:
                    detail = exc.read().decode("utf-8", "replace")[:300]
                    raise RuntimeError(f"{self.provider} error {exc.code}: {detail}") from exc
                pause = exc.headers.get("Retry-After")
                time.sleep(float(pause) if pause and pause.replace(".", "", 1).isdigit()
                           else min(60.0, 2.0 ** attempt))
                continue
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt == self.max_retries:
                    raise RuntimeError(f"{self.provider} unreachable: {exc}") from exc
                time.sleep(min(60.0, 2.0 ** attempt))
                continue
            # OpenRouter can answer 200 with an error inside (e.g. the upstream provider failed).
            if "error" in data or not data.get("choices"):
                error = data.get("error") or {}
                code = error.get("code") if isinstance(error, dict) else None
                retryable = code == 429 or (isinstance(code, int) and code >= 500)
                if not retryable or attempt == self.max_retries:
                    raise RuntimeError(f"{self.provider} error {code}: {json.dumps(data)[:300]}")
                time.sleep(min(60.0, 2.0 ** attempt))
                continue
            return data["choices"][0]["message"].get("content") or ""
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
