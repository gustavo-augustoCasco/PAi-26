"""Checks, comparison with the reference, reward and metrics. No PyTorch needed.

Implements sections 8 and 9 of the project specification:

    response --run_checks--> one code block? context unchanged? valid Python?
             --classify----> text_identical | normalized_identical | ast_identical
                             | conflict_kept | different | invalid
             --reward------> R = R_format + R_syntax + R_resolution   (training)
             --summarize---> shares, precision, net score             (evaluation)

No test is ever executed: a response is judged against the developer's resolution.
"""
from __future__ import annotations

import ast
import io
import math
import re
import textwrap
import tokenize
import warnings
from collections import Counter
from dataclasses import dataclass
from functools import lru_cache

CORRECT = ("text_identical", "normalized_identical", "ast_identical")
ERRORS = ("different", "invalid")
CATEGORIES = CORRECT + ("conflict_kept",) + ERRORS

_MARKER = re.compile(r"^(<{7}|>{7})( |$)")


# --------------------------------------------------------------------------
# Reading the response
# --------------------------------------------------------------------------

def strip_reasoning(text: str) -> str:
    """Drop the reasoning the model writes before its answer (<think> ... </think>).

    Only a reasoning section placed before the code block is removed, so code
    that happens to contain these tags is left alone.
    """
    close = text.find("</think>")
    if text.lstrip().startswith("<think>"):
        return text[close + len("</think>"):] if close >= 0 else ""   # never closed: no answer
    fence = text.find("```")
    if close >= 0 and (fence < 0 or close < fence):   # tag opened by the chat template
        return text[close + len("</think>"):]
    return text


def code_block(response: str) -> str | None:
    """Content of the answer's Markdown code block, or None if there is none.

    The block runs from the first fence line to the last one, so code that
    itself contains ``` (in a docstring, say) is read correctly. An answer with
    several blocks comes back as one block with fences inside: it then fails
    the context check.
    """
    lines = strip_reasoning(response).split("\n")
    fences = [i for i, line in enumerate(lines) if line.lstrip().startswith("```")]
    if len(fences) < 2:
        return None
    return "\n".join(lines[fences[0] + 1:fences[-1]])


def _parse(code: str) -> ast.AST:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")      # e.g. invalid escape sequences in the mined code
        return ast.parse(textwrap.dedent(code))


def parses(code: str) -> bool:
    """Is this fragment syntactically valid Python?

    ast.parse rather than compile(): a fragment cut out of a function may hold
    a bare `return`, which compile() refuses although the syntax is fine.
    """
    try:
        _parse(code)
        return True
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False


@lru_cache(maxsize=8192)
def _syntax_check_applies(left: str, right: str, reference: str | None) -> bool:
    if reference is not None:
        return parses(reference)
    return parses(left) or parses(right)


def syntax_check_applies(ex) -> bool:
    """The syntax check only makes sense when the fragment can be parsed on its
    own (a fragment cut in the middle of a block cannot). With a reference:
    when the reference parses. Without one: when the left or right version does."""
    return _syntax_check_applies(ex.with_side("left"), ex.with_side("right"), ex.reference)


# --------------------------------------------------------------------------
# The three automatic checks
# --------------------------------------------------------------------------

@dataclass
class Checks:
    one_block: bool                 # 1. the answer is one Markdown code block
    context_ok: bool                # 2. context lines returned unchanged
    syntax_ok: bool | None          # 3. valid Python (None: check not applicable)
    kept: bool = False              # the conflict was returned unchanged (abstention)
    snippet: str | None = None      # content of the code block
    resolution: list[str] | None = None   # what replaced the conflict

    @property
    def passed(self) -> bool:
        return self.one_block and self.context_ok and self.syntax_ok is not False


def run_checks(response: str, ex) -> Checks:
    snippet = code_block(response)
    if snippet is None:
        return Checks(one_block=False, context_ok=False, syntax_ok=None)
    lines = snippet.split("\n")
    if [l.rstrip() for l in lines] == [l.rstrip() for l in ex.snippet.split("\n")]:
        return Checks(True, True, None, kept=True, snippet=snippet)
    nb, na = len(ex.before), len(ex.after)
    context_ok = (len(lines) >= nb + na and lines[:nb] == ex.before
                  and (na == 0 or lines[-na:] == ex.after))
    if not context_ok:
        return Checks(True, False, None, snippet=snippet)
    syntax_ok = parses(snippet) if syntax_check_applies(ex) else None
    return Checks(True, True, syntax_ok, snippet=snippet, resolution=lines[nb:len(lines) - na])


# --------------------------------------------------------------------------
# Comparison with the reference
# --------------------------------------------------------------------------

def _tokens(code: str):
    """Python tokens without comments and blank lines; None if it cannot be tokenized."""
    out = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(textwrap.dedent(code) + "\n").readline):
            if tok.type in (tokenize.COMMENT, tokenize.NL, tokenize.ENDMARKER):
                continue
            out.append((tok.type, "" if tok.type == tokenize.NEWLINE else tok.string))
    except (tokenize.TokenError, SyntaxError, ValueError):
        return None
    return out


def _plain_lines(code: str) -> list[str]:
    """Fallback normalisation for fragments Python cannot tokenize."""
    lines = [re.sub(r"(?<=\S)[ \t]+", " ", l.rstrip()) for l in code.split("\n")]
    return [l for l in lines if l.strip() and not l.lstrip().startswith("#")]


def normalized_equal(a: str, b: str) -> bool:
    """Same code once comments, blank lines and extra spaces are removed.
    Indentation is kept: it carries meaning in Python."""
    ta, tb = _tokens(a), _tokens(b)
    if ta is not None and tb is not None:
        return ta == tb
    return _plain_lines(a) == _plain_lines(b)


def _strip_docstrings(tree: ast.AST) -> ast.AST:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            body = node.body
            if (body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                    and isinstance(body[0].value.value, str)):
                node.body = body[1:]
    return tree


def ast_equal(a: str, b: str) -> bool:
    """Same syntax tree (docstrings ignored), when both fragments parse."""
    try:
        ta = _strip_docstrings(_parse(a))
        tb = _strip_docstrings(_parse(b))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    return ast.dump(ta) == ast.dump(tb)


@dataclass
class Outcome:
    category: str       # one of CATEGORIES, or "unscored" when there is no reference
    checks: Checks


def classify(response: str, ex) -> Outcome:
    """Put a response in one category, from the strictest to the most tolerant."""
    c = run_checks(response, ex)
    if not c.one_block:
        return Outcome("invalid", c)
    if c.kept:
        return Outcome("conflict_kept", c)
    if not c.passed or any(_MARKER.match(l) for l in c.resolution):
        return Outcome("invalid", c)
    reference = ex.reference
    if reference is None:
        return Outcome("unscored", c)
    if c.snippet == reference:
        return Outcome("text_identical", c)
    if normalized_equal(c.snippet, reference):
        return Outcome("normalized_identical", c)
    if ast_equal(c.snippet, reference):
        return Outcome("ast_identical", c)
    return Outcome("different", c)


# --------------------------------------------------------------------------
# Reward (training) and metrics (evaluation)
# --------------------------------------------------------------------------

@dataclass
class RewardConfig:
    format: float = 1.0           # one code block and context unchanged
    syntax_penalty: float = 0.0   # subtracted when the snippet is not valid Python
    identical: float = 1.0        # text identical to the reference
    equivalent: float = 0.5       # normalized code or AST identical
    kept: float = 0.1             # conflict returned unchanged
    wrong: float = 0.0            # any other answer; set to -mu to make the model more careful


def reward(outcome: Outcome, cfg: RewardConfig = RewardConfig()) -> float:
    """R = R_format + R_syntax + R_resolution."""
    c = outcome.checks
    r = cfg.format if (c.one_block and c.context_ok) else 0.0
    if c.syntax_ok is False:
        r -= cfg.syntax_penalty
    r += {
        "text_identical": cfg.identical,
        "normalized_identical": cfg.equivalent,
        "ast_identical": cfg.equivalent,
        "conflict_kept": cfg.kept,
    }.get(outcome.category, cfg.wrong)
    return r


def summarize(categories: list[str], lam: float) -> dict:
    """Shares per category, precision and net score.

        precision = correct / (correct + errors)
        net score = (correct - lam * errors) / total
    """
    n = len(categories)
    counts = Counter(categories)
    correct = sum(counts[c] for c in CORRECT)
    errors = sum(counts[c] for c in ERRORS)
    p = correct / n if n else 0.0
    return {
        "n": n,
        "counts": {c: counts[c] for c in CATEGORIES},
        "shares": {c: (counts[c] / n if n else 0.0) for c in CATEGORIES},
        "correct": p,
        "correct_ci95": 1.96 * math.sqrt(p * (1 - p) / n) if n else None,
        "abstained": counts["conflict_kept"] / n if n else 0.0,
        "precision": correct / (correct + errors) if correct + errors else None,
        "net_score": (correct - lam * errors) / n if n else None,
        "lambda": lam,
    }
