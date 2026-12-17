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
    DEFAULT = ("same", "one_side", "words")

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


class Model:
    """OpenRouter. One instance serves every model ID, prompt and lambda of a run.

    cache: file where every answer is kept as soon as it arrives, so a run
    stopped by an error resumes without paying twice. Temperature is 0.
    Only public code may be sent (the dataset is), never the client's.
    """

    def __init__(self, cache: str | Path | None = None, requests_per_minute: float = 20,
                 max_tokens: int = 2048, max_retries: int = 6, timeout: float = 120,
                 url: str = OPENROUTER_URL, key: str | None = None):
        target = urllib.parse.urlsplit(url)
        if target.scheme != "https" and target.hostname not in ("127.0.0.1", "localhost"):
            raise ValueError("the key is only sent over https")
        self.url, self._key = url, key
        self.min_interval = 60.0 / requests_per_minute if requests_per_minute else 0.0
        self.max_tokens, self.max_retries, self.timeout = max_tokens, max_retries, timeout
        self._opener = urllib.request.build_opener(_NoRedirect)
        self._last_call = 0.0
        self.calls = 0                     # requests really sent (cache hits not counted)
        self.cost = 0.0                    # $ spent by this instance
        self.cache_path = Path(cache) if cache else None
        self._cache: dict[str, str] = {}
        if self.cache_path and self.cache_path.exists():
            for line in self.cache_path.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    rec = json.loads(line)
                    self._cache[rec["key"]] = rec["text"]

    def solve(self, ex, model: str, prompt: str = DEFAULT_PROMPT, lam: float = 2.0) -> Reply:
        """The model's answer for this block, as sent (see as_snippet to score it)."""
        return self.ask(model, build_prompt(prompt, ex, lam))

    def ask(self, model: str, messages: list[dict]) -> Reply:
        cache_key = hashlib.sha256(json.dumps([model, messages, self.max_tokens]).encode("utf-8")).hexdigest()
        if cache_key in self._cache:
            return Reply(self._cache[cache_key])
        text, cost = self._call(model, messages)
        self._cache[cache_key] = text
        self.cost += cost
        if self.cache_path:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.cache_path, "a", encoding="utf-8") as f:
                f.write(json.dumps({"key": cache_key, "model": model, "text": text, "cost": cost},
                                   ensure_ascii=False) + "\n")
        return Reply(text, cost)

    def _call(self, model: str, messages: list[dict]) -> tuple[str, float]:
        if self._key is None:
            self._key = load_key()
        body = json.dumps({"model": model, "messages": messages, "max_tokens": self.max_tokens,
                           "temperature": 0.0, "usage": {"include": True}}).encode("utf-8")
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {self._key}",
                   "X-Title": "PAi-26 MergeSolver"}     # names the app on OpenRouter's activity page
        for attempt in range(self.max_retries + 1):
            last = attempt == self.max_retries
            wait = self._last_call + self.min_interval - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            self._last_call = time.monotonic()
            self.calls += 1
            try:
                request = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
                with self._opener.open(request, timeout=self.timeout) as response:
                    data = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if last or not (exc.code == 429 or exc.code >= 500):
                    detail = exc.read().decode("utf-8", "replace")[:300]
                    raise RuntimeError(f"OpenRouter error {exc.code}: {detail}") from None
                pause = exc.headers.get("Retry-After") or ""
                time.sleep(float(pause) if pause.replace(".", "", 1).isdigit() else min(60.0, 2.0 ** attempt))
                continue
            except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as exc:
                if last:
                    raise RuntimeError(f"OpenRouter unreachable: {exc}") from None
                time.sleep(min(60.0, 2.0 ** attempt))
                continue
            if "error" in data or not data.get("choices"):
                # OpenRouter can answer 200 with an error inside (the upstream provider failed)
                error = data.get("error")
                code = error.get("code") if isinstance(error, dict) else None
                if last or not (isinstance(code, int) and (code == 429 or code >= 500)):
                    raise RuntimeError(f"OpenRouter error {code}: {json.dumps(data)[:300]}")
                time.sleep(min(60.0, 2.0 ** attempt))
                continue
            cost = float((data.get("usage") or {}).get("cost") or 0)
            return data["choices"][0]["message"].get("content") or "", cost
        raise AssertionError("unreachable")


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
