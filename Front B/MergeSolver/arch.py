"""Architecture of the solver.

    SansIA   rules without AI: resolve the conflicts that need no judgement
    Model    an OpenRouter model, asked with a prompt of prompt.yaml
    Solver   both together: SansIA first, the model on what is left
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

import yaml
from dotenv import dotenv_values

HERE = Path(__file__).resolve().parent
ENV_FILE = HERE.parent / ".env"            # Front B/.env, never committed
PROMPT_FILE = HERE / "prompt.yaml"
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def fenced(snippet: str) -> str:
    """A snippet as an answer: one Markdown code block."""
    return f"```python\n{snippet}\n```"


# --------------------------------------------------------------------------
# Sans IA
# --------------------------------------------------------------------------

def _edits(base: list[str], side: list[str]) -> list[tuple[int, int, list[str]]]:
    """What one side did to the base: (start, end, new items) for each changed range."""
    ops = difflib.SequenceMatcher(None, base, side, autojunk=False).get_opcodes()
    return [(i1, i2, list(side[j1:j2])) for tag, i1, i2, j1, j2 in ops if tag != "equal"]


def merge_lines(base: list[str], left: list[str], right: list[str]) -> list[str] | None:
    """Three-way merge, line by line. None when both sides touch the same lines."""
    edits = sorted(set((a, b, tuple(new)) for a, b, new in _edits(base, left) + _edits(base, right)))
    out, pos = [], 0
    for i, (a, b, new) in enumerate(edits):
        if i and (a < edits[i - 1][1] or a == edits[i - 1][0]):
            return None                    # overlap, or two insertions at the same place
        out += base[pos:a] + list(new)
        pos = b
    return out + base[pos:]


# Numbers (1e-4, 0x1F as one token), words, runs of spaces/newlines, single punctuation
# characters: joining the tokens gives the text back exactly. A number is one token so that
# 1e-4 -> 1e-3 on one side and 1e-4 -> 2e-4 on the other is a conflict, not a made-up 2e-3.
_TOKEN = re.compile(r"(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?\w*|\w+|\s+|[^\w\s]")


MAX_WORDS = 3000   # longer versions (generated files...) are left to the model: diffing them is too slow


def merge_words(base: list[str], left: list[str], right: list[str]) -> list[str] | None:
    """Three-way merge, word by word. None when both sides touch the same or adjacent words,
    or when a version is longer than MAX_WORDS tokens."""
    tb, tl, tr = (_TOKEN.findall("\n".join(v)) for v in (base, left, right))
    if max(len(tb), len(tl), len(tr)) > MAX_WORDS:
        return None
    changes = sorted([(a, b, new, "left") for a, b, new in _edits(tb, tl)]
                     + [(a, b, new, "right") for a, b, new in _edits(tb, tr)],
                     key=lambda c: (c[0], c[1]))
    out, pos, last = [], 0, None
    for start, end, new, side in changes:
        if last is not None and start <= last[1]:              # touches the previous change
            if (start, end, new) == last[:3]:
                continue                                       # both sides made the same change
            if side != last[3]:
                return None                                    # a real conflict at word level
        out += tb[pos:start] + new
        pos, last = end, (start, end, new, side)
    return "".join(out + tb[pos:]).split("\n")


def _plain(lines: list[str]) -> list[str]:
    """Lines without indentation, repeated spaces or blank lines, to compare versions."""
    return [" ".join(line.split()) for line in lines if line.strip()]


class SansIA:
    """Resolves a conflict when the answer follows from the three versions alone.

        same        both sides made the same change       -> that change (left's spacing)
        one_side    one side left the base as it was      -> the other side
        words       the sides changed different words     -> both changes (word-level merge)
        lines       the sides changed different lines     -> both changes (line-level merge)

    same and one_side compare the versions ignoring indentation, repeated spaces
    and blank lines. `rules` picks which rules apply, tried in that order;
    anything else is left to the model. Figures for each rule in the README.
    """

    RULES = ("same", "one_side", "words", "lines")
    DEFAULT = ("same", "one_side")     # words: off since stage 1 (README, Sans IA)

    def __init__(self, rules=DEFAULT):
        unknown = set(rules) - set(self.RULES)
        if unknown:
            raise ValueError(f"unknown rules {sorted(unknown)}: choose among {self.RULES}")
        self.rules = tuple(rules)

    def rule(self, ex) -> tuple[str, list[str]] | None:
        """(rule name, lines replacing the conflict), or None when no rule applies."""
        left, base, right = _plain(ex.left), _plain(ex.base), _plain(ex.right)
        if "same" in self.rules and left == right:
            return "same", ex.left
        if "one_side" in self.rules and left == base:
            return "one_side", ex.right
        if "one_side" in self.rules and right == base:
            return "one_side", ex.left
        if "words" in self.rules:
            merged = merge_words(ex.base, ex.left, ex.right)
            if merged is not None:
                return "words", merged
        if "lines" in self.rules:
            merged = merge_lines(ex.base, ex.left, ex.right)
            if merged is not None:
                return "lines", merged
        return None

    def solve(self, ex) -> str | None:
        """The answer (snippet in a code block), or None when no rule applies."""
        found = self.rule(ex)
        return None if found is None else fenced(ex.resolved(found[1]))


# --------------------------------------------------------------------------
# Model
# --------------------------------------------------------------------------

ABSTAIN = "ABSTAIN"     # what a prompt with `answer: lines` returns to abstain


def load_prompts() -> tuple[dict[str, dict], str]:
    """(prompts by name, name of the default one) from prompt.yaml.

    Each prompt comes back as {"system": str | None, "user": str, "answer": "snippet" | "lines"}.
    """
    spec = yaml.safe_load(PROMPT_FILE.read_text(encoding="utf-8"))
    prompts = {}
    for name, value in spec["prompts"].items():
        value = {"user": value} if isinstance(value, str) else dict(value)
        prompts[name] = {"system": value.get("system"), "user": value["user"],
                         "answer": value.get("answer", "snippet")}
        if prompts[name]["answer"] not in ("snippet", "lines"):
            raise ValueError(f"prompt.yaml, {name}: answer must be snippet or lines")
    if spec["default"] not in prompts:
        raise ValueError(f"prompt.yaml: default prompt {spec['default']!r} is not defined")
    return prompts, spec["default"]


PROMPTS, DEFAULT_PROMPT = load_prompts()


def _fill(template: str, ex, lam: float) -> str:
    points = f"{lam:g} point" + ("" if lam == 1 else "s")
    text = template.replace("{lam}", f"{lam:g}").replace("{points}", points).replace("{file}", ex.file)
    return text.replace("{snippet}", ex.snippet)     # last, so braces in the code are never placeholders


def build_prompt(name: str, ex, lam: float) -> list[dict]:
    """The chat messages the model receives for this block."""
    if name not in PROMPTS:
        raise ValueError(f"unknown prompt {name!r}: prompt.yaml has {', '.join(PROMPTS)}")
    spec = PROMPTS[name]
    messages = [{"role": "system", "content": _fill(spec["system"], ex, lam)}] if spec["system"] else []
    return messages + [{"role": "user", "content": _fill(spec["user"], ex, lam)}]


def as_snippet(text: str, ex, prompt: str) -> str:
    """The answer as a whole snippet in a code block, the form scoring.classify() reads.

    Only prompts with `answer: lines` need it: their code block holds the resolution alone
    (or ABSTAIN), so the context is put back. Any other answer is returned as it is.
    """
    from scoring import code_block
    if PROMPTS[prompt]["answer"] != "lines":
        return text
    block = code_block(text)
    if block is None and text.strip().strip("`").strip() == ABSTAIN:
        block = ABSTAIN                                    # the bare word, without a code block
    if block is None:
        return text                                        # no code block: judged invalid
    if block.strip() == ABSTAIN:
        return fenced(ex.snippet)                          # abstention = conflict unchanged
    return fenced(ex.resolved(block.split("\n") if block.strip() else []))


def load_key() -> str:
    """The OpenRouter key: environment variable, else Front B/.env. It is never printed."""
    key = os.environ.get("OPENROUTER_API_KEY") or dotenv_values(ENV_FILE).get("OPENROUTER_API_KEY") or ""
    if not key:
        raise SystemExit(f"OPENROUTER_API_KEY not found. Copy Front B/.env.example to {ENV_FILE} "
                         "and paste your key from https://openrouter.ai/keys after the = sign.")
    if not key.startswith("sk-or-"):
        raise SystemExit("OPENROUTER_API_KEY looks incomplete: it should start with 'sk-or-v1-'. "
                         "Copy the whole key into Front B/.env.")
    return key


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would carry the key to another address: refuse it."""

    def redirect_request(self, *args, **kwargs):
        return None


@dataclass
class Reply:
    text: str             # the model's answer, as sent
    cost: float = 0.0     # in $, as reported by OpenRouter (0 when it came from the cache)


# "model@variant": the same OpenRouter model asked another way. Its answers are cached apart.
THINKING_TOKENS = 16000          # answer limit when the model thinks: thinking counts inside it
VARIANTS = {
    "think-low": {"effort": "low", "max_tokens": THINKING_TOKENS, "timeout": 400},
    "think-high": {"effort": "high", "max_tokens": THINKING_TOKENS, "timeout": 400},
    "s1": {"temperature": 0.7},  # more samples of the same question, to see if the answers agree
    "s2": {"temperature": 0.7},
}


def split_variant(model: str) -> tuple[str, dict]:
    """("deepseek/x", {options}) for "deepseek/x@think-low"; no options without a variant."""
    model_id, _, variant = model.partition("@")
    if variant and variant not in VARIANTS:
        raise ValueError(f"unknown variant {variant!r}: choose among {', '.join(VARIANTS)}")
    return model_id, VARIANTS.get(variant, {})


class Model:
    """OpenRouter. One instance serves every model ID, prompt and lambda of a run, and can be
    used from several threads at once.

    cache:   file where every answer is kept as soon as it arrives, so a run stopped by an
             error resumes without paying twice. Temperature is 0.
    catalog: prices and abilities of the models (budget.fetch_catalog()). With it, models
             that can answer without thinking are asked to (thinking tokens are paid as answer
             tokens), and a request's worst-case cost is known before it is sent.
    budget:  budget.Budget. Every attempt, retries included, is reserved against it first.
             Needs the catalog.
    Only public code may be sent (the dataset is), never the client's.
    """

    def __init__(self, cache: str | Path | None = None, requests_per_minute: float = 20,
                 max_tokens: int = 2048, max_retries: int = 6, timeout: float = 120,
                 url: str = OPENROUTER_URL, key: str | None = None,
                 catalog: dict | None = None, budget=None):
        target = urllib.parse.urlsplit(url)
        if target.scheme != "https" and target.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("the key is only sent over https")
        if budget is not None and catalog is None:
            raise ValueError("a budget needs the catalog, to know what a request can cost")
        self.url, self._key = url, key
        self.catalog, self.budget = catalog, budget
        self.min_interval = 60.0 / requests_per_minute if requests_per_minute else 0.0   # per model ID
        self.max_tokens, self.max_retries, self.timeout = max_tokens, max_retries, timeout
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._lock = threading.Lock()
        self._next_slot: dict[str, float] = {}
        self.calls = 0                     # requests really sent (cache hits not counted)
        self.cost = 0.0                    # $ spent by this instance
        self.cache_path = Path(cache) if cache else None
        self._cache: dict[str, str] = {}
        self._paid: dict[str, float] = {}  # $ paid for each cached answer
        self._seconds: dict[str, float] = {}   # how long each cached answer took to arrive
        self.cache_paid = 0.0              # $ paid for the answers in the cache, over every run
        if self.cache_path and self.cache_path.exists():
            for line in self.cache_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    self._cache[rec["key"]] = rec["text"]
                    self._paid[rec["key"]] = float(rec.get("cost") or 0)
                    if rec.get("seconds") is not None:
                        self._seconds[rec["key"]] = float(rec["seconds"])
                    self.cache_paid += self._paid[rec["key"]]

    def solve(self, ex, model: str, prompt: str = DEFAULT_PROMPT, lam: float = 2.0) -> Reply:
        """The model's answer for this block, as sent (see as_snippet to score it)."""
        return self.ask(model, build_prompt(prompt, ex, lam))

    def _limit(self, model: str) -> int:
        return split_variant(model)[1].get("max_tokens", self.max_tokens)

    def key(self, model: str, messages: list[dict]) -> str:
        """Identifies a request in the cache: same model, messages and answer limit, same answer."""
        return hashlib.sha256(json.dumps([model, messages, self._limit(model)]).encode("utf-8")).hexdigest()

    def cached(self, model: str, messages: list[dict]) -> str | None:
        return self._cache.get(self.key(model, messages))

    def paid(self, model: str, messages: list[dict]) -> float:
        """What the cached answer to this request cost ($0 if it is not cached)."""
        return self._paid.get(self.key(model, messages), 0.0)

    def seconds(self, model: str, messages: list[dict]) -> float | None:
        """How long the cached answer took to arrive (None if unknown or not cached)."""
        return self._seconds.get(self.key(model, messages))

    def ask(self, model: str, messages: list[dict]) -> Reply:
        cache_key = self.key(model, messages)
        if cache_key in self._cache:
            return Reply(self._cache[cache_key])
        text, cost, seconds = self._call(model, messages)
        with self._lock:
            self._cache[cache_key] = text
            self._paid[cache_key] = cost
            self._seconds[cache_key] = seconds
            self.cost += cost
            self.cache_paid += cost
            if self.cache_path:
                self.cache_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.cache_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"key": cache_key, "model": model, "text": text, "cost": cost,
                                        "seconds": round(seconds, 3)},
                                       ensure_ascii=False) + "\n")
        return Reply(text, cost)

    def worst_case(self, model: str, messages: list[dict]) -> float:
        """The most one attempt can cost: the whole prompt plus the longest answer allowed
        (thinking tokens count inside that limit)."""
        from budget import approx_tokens
        price = self.catalog[split_variant(model)[0]]
        return price.cost(sum(approx_tokens(m["content"]) for m in messages) + 20, self._limit(model))

    def _wait_turn(self, model: str) -> None:
        """Paces the requests to each model ID."""
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot.get(model, 0.0))
            self._next_slot[model] = slot + self.min_interval
        if slot > now:
            time.sleep(slot - now)

    def _call(self, model: str, messages: list[dict]) -> tuple[str, float, float]:
        """(answer, $ charged, seconds the successful attempt took, pacing and retries excluded)."""
        if self._key is None:
            self._key = load_key()
        model_id, options = split_variant(model)
        payload = {"model": model_id, "messages": messages, "max_tokens": self._limit(model),
                   "temperature": options.get("temperature", 0.0), "usage": {"include": True}}
        price = self.catalog.get(model_id) if self.catalog is not None else None
        if self.catalog is not None and price is None:
            raise RuntimeError(f"{model} is not in OpenRouter's model list (check the ID)")
        if "effort" in options:
            payload["reasoning"] = {"effort": options["effort"]}
        elif price is not None and price.can_stop_thinking:
            payload["reasoning"] = {"effort": "none"}
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self._key}",
                   "X-Title": "PAi-26 MergeSolver"}     # names the app on OpenRouter's activity page
        worst = self.worst_case(model, messages) if price is not None else 0.0
        for attempt in range(self.max_retries + 1):
            last = attempt == self.max_retries
            self._wait_turn(model)
            reservation = self.budget.reserve(worst) if self.budget is not None else 0.0
            charged = worst          # what is counted if OpenRouter cannot tell: the worst case
            with self._lock:
                self.calls += 1
            try:
                request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
                started = time.monotonic()
                with self._opener.open(request, timeout=options.get("timeout", self.timeout)) as response:
                    data = json.loads(response.read().decode("utf-8"))
                seconds = time.monotonic() - started
            except urllib.error.HTTPError as exc:
                charged = 0.0        # refused requests are not billed
                if last or not (exc.code == 429 or exc.code >= 500):
                    detail = exc.read().decode("utf-8", "replace")[:300]
                    raise RuntimeError(f"OpenRouter error {exc.code}: {detail}") from None
                pause = exc.headers.get("Retry-After") or ""
                time.sleep(float(pause) if pause.replace(".", "", 1).isdigit() else min(60.0, 2.0 ** attempt))
                continue
            except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
                # the request may have been processed and billed: the worst case stays counted
                if last:
                    raise RuntimeError(f"OpenRouter unreachable: {exc}") from None
                time.sleep(min(60.0, 2.0 ** attempt))
                continue
            finally:
                if self.budget is not None:
                    self.budget.settle(reservation, charged)
                    reservation = 0.0
            usage = data.get("usage") or {}
            if "error" in data or not data.get("choices"):
                # OpenRouter can answer 200 with an error inside (the upstream provider failed)
                error = data.get("error")
                code = error.get("code") if isinstance(error, dict) else None
                if last or not (isinstance(code, int) and (code == 429 or code >= 500)):
                    raise RuntimeError(f"OpenRouter error {code}: {json.dumps(data)[:300]}")
                time.sleep(min(60.0, 2.0 ** attempt))
                continue
            cost = self._charged(usage, price, worst)
            if self.budget is not None:              # replace the worst case by the real charge
                self.budget.settle(0.0, cost - worst)
            return data["choices"][0]["message"].get("content") or "", cost, seconds
        raise AssertionError("unreachable")

    @staticmethod
    def _charged(usage: dict, price, worst: float) -> float:
        """What OpenRouter charged; from the token counts if it gave no cost; else the worst case."""
        if usage.get("cost") is not None:
            return float(usage["cost"])
        if price is not None and "prompt_tokens" in usage and "completion_tokens" in usage:
            return price.cost(int(usage["prompt_tokens"]), int(usage["completion_tokens"]))
        return worst if price is not None else 0.0


# --------------------------------------------------------------------------
# Solver
# --------------------------------------------------------------------------

@dataclass
class Solution:
    text: str          # the answer as a snippet in a code block, resolved or unchanged (scorable)
    by: str            # "sans_ia", "model" or "nobody" (conflict returned unchanged)
    rule: str = ""     # the SansIA rule that resolved it
    reply: str = ""    # the model's answer as sent (with its explanation, for v2 and v2+)
    cost: float = 0.0  # $ paid for this block


class Solver:
    """SansIA first; the model on the conflicts no rule resolves.

    Either part can be None: Solver(None, model) is the model alone,
    Solver(sans_ia, None) never calls an API and abstains on the rest.
    """

    def __init__(self, sans_ia: SansIA | None = None, model: Model | None = None):
        self.sans_ia, self.model = sans_ia, model

    def solve(self, ex, model: str | None = None, prompt: str = DEFAULT_PROMPT, lam: float = 2.0) -> Solution:
        """model: an OpenRouter model ID, or None to stop after SansIA."""
        if self.sans_ia:
            found = self.sans_ia.rule(ex)
            if found is not None:
                return Solution(fenced(ex.resolved(found[1])), "sans_ia", rule=found[0])
        if self.model and model:
            reply = self.model.solve(ex, model, prompt, lam)
            return Solution(as_snippet(reply.text, ex, prompt), "model", reply=reply.text, cost=reply.cost)
        return Solution(fenced(ex.snippet), "nobody")
