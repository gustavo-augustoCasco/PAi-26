"""Tests of the data, the scoring, the architecture and the grid.

    python -m pytest tests -q
"""
import http.server
import json
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import arch
import grid
import solver
from arch import Model, SansIA, Solver, build_prompt, fenced, merge_lines
from data import Example, load_blocks
from scoring import classify, summarize

BEFORE = '''from decimal import Decimal

VAT = Decimal("0.20")


def invoice_total(lines, customer):
    subtotal = sum(l.price * l.qty for l in lines)'''
AFTER = '''    total = subtotal - discount
    return total * (1 + VAT)'''
LEFT = '    discount = subtotal * Decimal("0.05") if customer.loyal else Decimal("0")'
BASE = '    discount = Decimal("0")'
RIGHT = '    discount = customer.coupon.amount if customer.coupon else Decimal("0")'
RESOLUTION = '''    discount = Decimal("0")
    if customer.loyal:
        discount += subtotal * Decimal("0.05")
    if customer.coupon:
        discount += customer.coupon.amount'''


def example(left=LEFT, base=BASE, right=RIGHT, resolution=RESOLUTION):
    return Example.from_record({
        "id": "demo/invoices:0", "repo": "demo/invoices", "resolution_kind": "other",
        "context_before": BEFORE.split("\n"), "left": left.split("\n"), "base": base.split("\n"),
        "right": right.split("\n"), "context_after": AFTER.split("\n"),
        "resolution": resolution.split("\n")})


EX = example()


def answer(resolution):
    return fenced("\n".join([BEFORE, resolution, AFTER]))


def category(response, ex=EX):
    return classify(response, ex).category


# ------------------------------------------------------------------ scoring

def test_categories():
    assert category(answer(RESOLUTION)) == "text_identical"
    assert category("<think>both discounts add up</think>\n" + answer(RESOLUTION)) == "text_identical"
    commented = RESOLUTION.replace('Decimal("0.05")', 'Decimal("0.05")  # loyalty')
    assert category(answer(commented)) == "normalized_identical"
    parenthesised = RESOLUTION.replace("customer.coupon.amount", "(customer.coupon.amount)")
    assert category(answer(parenthesised)) == "ast_identical"
    assert category(fenced(EX.snippet)) == "conflict_kept"
    assert category(answer(RIGHT)) == "different"


def test_invalid_answers():
    assert category("I would keep both discounts.") == "invalid"                    # no code block
    assert category(answer(RESOLUTION) + "\n" + fenced("x = 1")) == "invalid"       # two blocks
    assert category(answer(RESOLUTION).replace("0.20", "0.21")) == "invalid"        # context changed
    assert category(answer("    discount = (")) == "invalid"                        # not valid Python
    assert category(answer("<<<<<<< left\n" + LEFT)) == "invalid"                   # marker left behind
    assert category("<think>never finished") == "invalid"


def test_code_containing_fences_or_think_tags():
    doc = RESOLUTION + '\n    doc = """```\n    <think>x</think>\n    ```"""'
    ex = example(resolution=doc)
    assert category(answer(doc), ex) == "text_identical"
    assert category("ok</think>\n" + answer(doc), ex) == "text_identical"


def test_summary():
    s = summarize(["text_identical", "ast_identical", "conflict_kept", "different"], lam=2.0)
    assert s["correct"] == 0.5 and s["precision"] == 2 / 3 and s["net_score"] == 0.0


# ------------------------------------------------------------------ data

def test_blocks_are_chosen_by_repo_or_id():
    blocks = load_blocks(repos=["httpie/cli"])
    assert len(blocks) == 30 and {ex.repo for ex in blocks} == {"httpie/cli"}
    assert blocks[0].snippet.count("<<<<<<< left") >= 1 and blocks[0].reference is not None
    assert [ex.id for ex in load_blocks(blocks=[blocks[3].id])] == [blocks[3].id]
    assert load_blocks(repos=["httpie/cli"], sample=5, seed=1) == load_blocks(repos=["httpie/cli"], sample=5, seed=1)
    with pytest.raises(ValueError, match="not in the dataset"):
        load_blocks(repos=["no/such-repo"])
    with pytest.raises(ValueError, match="block ids not found"):
        load_blocks(blocks=["httpie/cli:nope"])


# ------------------------------------------------------------------ sans IA

def test_sans_ia_rules():
    s = SansIA()
    assert s.rule(EX) is None and s.solve(EX) is None                       # a real conflict
    assert s.rule(example(right=BASE)) == ("one_side", [LEFT])              # right changed nothing
    assert s.rule(example(left=BASE + "  ")) == ("one_side", [RIGHT])       # left only changed spacing
    assert s.rule(example(right=LEFT.replace(" = ", "  =  ")))[0] == "same"       # same change, other spacing
    solved = example(right=BASE, resolution=LEFT)
    assert category(s.solve(solved), solved) == "text_identical"
    with pytest.raises(ValueError):
        SansIA(rules=("magic",))


def test_merge_rule_is_opt_in():
    base = "a = 1\nb = 2\nc = 3"
    ex = example(left=base.replace("a = 1", "a = 10"), base=base, right=base.replace("c = 3", "c = 30"))
    assert SansIA().rule(ex) is None
    assert SansIA(SansIA.RULES).rule(ex) == ("merge", ["a = 10", "b = 2", "c = 30"])
    assert merge_lines(["a", "b"], ["x", "b"], ["y", "b"]) is None          # same line changed twice
    assert merge_lines(["a"], ["a", "x"], ["a", "y"]) is None               # two insertions, same place


# ------------------------------------------------------------------ prompts

def test_prompts_come_from_prompt_yaml():
    assert arch.DEFAULT_PROMPT == "baseline" and {"baseline", "cost_aware", "short"} <= set(arch.PROMPTS)
    # the baseline is word for word the prompt the dataset was built with
    assert build_prompt("baseline", EX, 2.0) == (
        "You are a merge conflict resolution expert. Below is a code snippet with "
        "surrounding context that contains a merge conflict. Return the entire "
        "snippet, including all context, in a single Markdown code block. Do not "
        "modify the context and keep the spacing exactly as provided. Think about "
        "the intent of both sides of the merge. If you are unsure how to resolve "
        "the conflict, or if the intent is ambiguous, return the snippet "
        "unchanged, with the conflict.\n\nHere is the code snippet:"
        f"\n```python\n{EX.snippet}\n```")
    assert "-3.5 if" in build_prompt("cost_aware", EX, 3.5)
    for name in arch.PROMPTS:
        assert arch.PROMPTS[name].count("{snippet}") == 1
    tricky = example(left="    discount = '{lam} {snippet}'")                 # braces in the code
    assert "'{lam} {snippet}'" in build_prompt("cost_aware", tricky, 2.0)
    with pytest.raises(ValueError, match="unknown prompt"):
        build_prompt("nope", EX, 2.0)


# ------------------------------------------------------------------ model

@pytest.fixture
def fake_openrouter(monkeypatch):
    """A local server standing in for OpenRouter. Yields (url, calls); set calls.replies to script it."""
    calls = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.headers.get("Authorization"), body["model"], body["messages"][0]["content"]))
            status = statuses.pop(0) if statuses else 200
            if status != 200:
                self.send_response(status)
                self.send_header("Retry-After", "0")
                self.send_header("Location", "http://127.0.0.1:9/elsewhere")
                self.end_headers()
                return
            data = json.dumps({"choices": [{"message": {"content": answer(RESOLUTION)}}]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    statuses = []
    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    yield f"http://127.0.0.1:{server.server_port}/v1/chat/completions", calls, statuses
    server.shutdown()


def test_model_retries_and_caches(tmp_path, fake_openrouter):
    url, calls, statuses = fake_openrouter
    statuses.append(429)                                   # first call: rate limited
    cache = tmp_path / "cache.jsonl"
    model = Model(cache=cache, requests_per_minute=0, url=url, key="sk-or-v1-test")
    assert category(model.solve(EX, "some/model")) == "text_identical" and len(calls) == 2
    assert calls[1] == ("Bearer sk-or-v1-test", "some/model", build_prompt("baseline", EX, 2.0))
    again = Model(cache=cache, requests_per_minute=0, url=url, key="sk-or-v1-test")
    assert again.solve(EX, "some/model") == answer(RESOLUTION) and len(calls) == 2    # from the cache
    again.solve(EX, "some/model", prompt="short")                                     # another prompt: asked
    again.solve(EX, "other/model")                                                    # another model: asked
    assert len(calls) == 4 and again.calls == 2
    assert "sk-or-v1-test" not in cache.read_text() and "sk-or-v1-test" not in repr(vars(again)["_cache"])


def test_key_is_not_sent_elsewhere(fake_openrouter):
    url, calls, statuses = fake_openrouter
    statuses.append(302)                                   # a redirect is refused, not followed
    with pytest.raises(RuntimeError, match="OpenRouter error 302") as error:
        Model(requests_per_minute=0, url=url, key="sk-or-v1-test").solve(EX, "some/model")
    assert len(calls) == 1 and "sk-or-v1-test" not in str(error.value)
    with pytest.raises(ValueError, match="https"):
        Model(url="http://example.com/v1/chat/completions")


def test_key_comes_from_env_file(tmp_path, monkeypatch):
    monkeypatch.setattr(arch, "ENV_FILE", tmp_path / ".env")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="OPENROUTER_API_KEY not found"):
        arch.load_key()
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=abf8f8\n")          # prefix cut off
    with pytest.raises(SystemExit, match="looks incomplete") as error:
        arch.load_key()
    assert "abf8f8" not in str(error.value)
    (tmp_path / ".env").write_text("OPENROUTER_API_KEY=sk-or-v1-file\n")
    assert arch.load_key() == "sk-or-v1-file"
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-env")              # a real variable wins
    assert arch.load_key() == "sk-or-v1-env"


# ------------------------------------------------------------------ solver and grid

class FakeModel:
    def __init__(self):
        self.asked = []

    def solve(self, ex, model, prompt, lam):
        self.asked.append((ex.id, model, prompt, lam))
        return answer(RESOLUTION)


def test_solver_asks_the_model_only_when_needed():
    easy, model = example(right=BASE, resolution=LEFT), FakeModel()
    both = Solver(SansIA(), model)
    assert both.solve(easy, "some/model").by == "sans_ia" and not model.asked
    assert both.solve(EX, "some/model", "short", 3.0).by == "model"
    assert model.asked == [(EX.id, "some/model", "short", 3.0)]
    assert Solver(None, model).solve(easy, "some/model").by == "model"     # model alone
    kept = Solver(SansIA(), None).solve(EX)                                # no model: abstain
    assert kept.by == "nobody" and category(kept.text) == "conflict_kept"


def test_grid_runs_every_combination(monkeypatch):
    monkeypatch.setattr(grid, "MODELS", ["a/model", None])
    monkeypatch.setattr(grid, "PROMPTS", ["baseline", "short"])
    monkeypatch.setattr(grid, "LAMBDAS", [1.0, 2.0])
    monkeypatch.setattr(grid, "SANS_IA", [True, False])
    assert len(grid.runs()) == 16 and grid.runs()[0] == grid.Run("a/model", "baseline", 1.0, True)
    monkeypatch.setattr(grid, "PROMPTS", ["nope"])
    with pytest.raises(SystemExit, match="unknown prompt"):
        grid.runs()

    easy, model = example(right=BASE, resolution=LEFT), FakeModel()
    rows = solver.run_one(grid.Run("a/model", "baseline", 2.0, True), [easy, EX], model)
    assert [(r["solved_by"], r["category"]) for r in rows] == [("sans_ia", "text_identical"),
                                                               ("model", "text_identical")]
    line = solver.summary_line(grid.Run(None, "baseline", 2.0, False), solver.run_one(
        grid.Run(None, "baseline", 2.0, False), [easy, EX], model))
    assert line["abstained"] == 1.0 and line["net_score"] == 0.0 and line["by_sans_ia"] == 0
