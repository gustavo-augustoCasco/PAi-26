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
import routing
import solver
from arch import Model, SansIA, Solver, as_snippet, build_prompt, fenced, merge_lines, merge_words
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
        "resolution": resolution.split("\n"), "file": "invoices.py"})


EX = example()
BODIES = []          # every request body the fake OpenRouter received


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


def test_word_and_line_merges():
    base = "a = 1\nb = 2\nc = 3"
    ex = example(left=base.replace("a = 1", "a = 10"), base=base, right=base.replace("c = 3", "c = 30"))
    assert SansIA().rule(ex) is None                                       # words is off by default
    assert SansIA(("same", "one_side", "words")).rule(ex) == ("words", ["a = 10", "b = 2", "c = 30"])
    assert SansIA(("same", "one_side", "lines")).rule(ex) == ("lines", ["a = 10", "b = 2", "c = 30"])
    assert SansIA(("same", "one_side")).rule(ex) is None
    # different words of the same line: only the word merge resolves it
    assert merge_words(["f(a, b)"], ["f(x, b)"], ["f(a, y)"]) == ["f(x, y)"]
    assert merge_lines(["f(a, b)"], ["f(x, b)"], ["f(a, y)"]) is None
    assert merge_words(["t = 1e-4"], ["t = 1e-3"], ["t = 2e-4"]) is None    # a number is one word
    assert merge_words(["f(a, b)"], ["f(x, b)"], ["f(y, b)"]) is None       # same word changed twice
    assert merge_lines(["a"], ["a", "x"], ["a", "y"]) is None               # two insertions, same place
    huge = ["x = 1 " * 1000]                                                # generated file: too long
    assert merge_words(huge, ["y = 2"] + huge, huge + ["z = 3"]) is None


# ------------------------------------------------------------------ prompts

def user(name, ex=EX, lam=2.0):
    return build_prompt(name, ex, lam)[-1]["content"]


def test_prompts_come_from_prompt_yaml():
    assert arch.DEFAULT_PROMPT == "baseline"
    assert set(arch.PROMPTS) == {"baseline", "cost_aware", "short", "v2", "v2_lam", "v2plus", "v2plus_ex", "v2plus_lam"}
    # the baseline is word for word the prompt the dataset was built with, in one user message
    assert len(build_prompt("baseline", EX, 2.0)) == 1
    assert user("baseline") == (
        "You are a merge conflict resolution expert. Below is a code snippet with "
        "surrounding context that contains a merge conflict. Return the entire "
        "snippet, including all context, in a single Markdown code block. Do not "
        "modify the context and keep the spacing exactly as provided. Think about "
        "the intent of both sides of the merge. If you are unsure how to resolve "
        "the conflict, or if the intent is ambiguous, return the snippet "
        "unchanged, with the conflict.\n\nHere is the code snippet:"
        f"\n```python\n{EX.snippet}\n```")
    assert "-3.5 if" in user("cost_aware", lam=3.5)
    for name, spec in arch.PROMPTS.items():
        assert spec["user"].count("{snippet}") == 1
    tricky = example(left="    discount = '{lam} {snippet}'")                 # braces in the code
    assert "'{lam} {snippet}'" in user("cost_aware", tricky)
    # v2 family: system message + file path and snippet; the _lam wordings state the cost in numbers
    system, message = build_prompt("v2plus", EX, 2.0)
    assert system["role"] == "system" and "ABSTAIN" in system["content"]
    assert message["content"] == f"File: invoices.py\n\n```python\n{EX.snippet}\n```"
    assert "twice as much" in system["content"]
    lam1 = build_prompt("v2_lam", EX, 1.0)[0]["content"]
    assert "loses 1 point, and returning the snippet unchanged scores 0." in lam1
    assert "loses 1.5 points" in build_prompt("v2plus_lam", EX, 1.5)[0]["content"]
    with pytest.raises(ValueError, match="unknown prompt"):
        build_prompt("nope", EX, 2.0)


def test_lines_answers_get_their_context_back():
    assert category(as_snippet("Both discounts add up.\n" + fenced(RESOLUTION), EX, "v2plus")) == "text_identical"
    assert category(as_snippet(fenced("ABSTAIN"), EX, "v2plus")) == "conflict_kept"
    assert category(as_snippet("ABSTAIN", EX, "v2plus")) == "conflict_kept"
    assert category(as_snippet("no code", EX, "v2plus")) == "invalid"
    assert as_snippet("anything", EX, "baseline") == "anything"           # snippet prompts: unchanged
    real = Example.from_snippet("f.py#1", EX.snippet, file="f.py")
    assert (real.left, real.base, real.right, real.resolution) == (EX.left, EX.base, EX.right, None)


# ------------------------------------------------------------------ model

@pytest.fixture
def fake_openrouter(monkeypatch):
    """A local server standing in for OpenRouter. Yields (url, calls); set calls.replies to script it."""
    calls = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.headers.get("Authorization"), body["model"], body["messages"]))
            BODIES.append(body)
            status = statuses.pop(0) if statuses else 200
            if status != 200:
                self.send_response(status)
                self.send_header("Retry-After", "0")
                self.send_header("Location", "http://127.0.0.1:9/elsewhere")
                self.end_headers()
                return
            data = json.dumps({"choices": [{"message": {"content": answer(RESOLUTION)}}],
                               "usage": {"cost": 0.25}}).encode()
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
    reply = model.solve(EX, "some/model")
    assert category(reply.text) == "text_identical" and reply.cost == 0.25 and len(calls) == 2
    assert calls[1] == ("Bearer sk-or-v1-test", "some/model", build_prompt("baseline", EX, 2.0))
    again = Model(cache=cache, requests_per_minute=0, url=url, key="sk-or-v1-test")
    cached = again.solve(EX, "some/model")
    assert cached.text == answer(RESOLUTION) and cached.cost == 0 and len(calls) == 2   # from the cache
    again.solve(EX, "some/model", prompt="short")                                     # another prompt: asked
    again.solve(EX, "other/model")                                                    # another model: asked
    assert len(calls) == 4 and again.calls == 2 and again.cost == 0.5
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
        return arch.Reply(answer(RESOLUTION), 0.1)


def test_solver_asks_the_model_only_when_needed():
    easy, model = example(right=BASE, resolution=LEFT), FakeModel()
    both = Solver(SansIA(), model)
    assert both.solve(easy, "some/model").by == "sans_ia" and not model.asked
    solved = both.solve(EX, "some/model", "short", 3.0)
    assert solved.by == "model" and solved.cost == 0.1 and solved.reply == answer(RESOLUTION)
    assert model.asked == [(EX.id, "some/model", "short", 3.0)]
    assert Solver(None, model).solve(easy, "some/model").by == "model"     # model alone
    kept = Solver(SansIA(), None).solve(EX)                                # no model: abstain
    assert kept.by == "nobody" and category(kept.text) == "conflict_kept"


def test_grid_runs_every_combination(monkeypatch):
    monkeypatch.setattr(grid, "PAIRS", None)
    monkeypatch.setattr(grid, "MODELS", ["a/model", None])
    monkeypatch.setattr(grid, "PROMPTS", ["baseline", "short"])
    monkeypatch.setattr(grid, "LAMBDAS", [1.0, 2.0])
    monkeypatch.setattr(grid, "SANS_IA", [True, False])
    monkeypatch.setattr(grid, "RULES", arch.SansIA.DEFAULT)
    monkeypatch.setattr(grid, "HINTS", ())
    assert len(grid.runs()) == 16 and grid.runs()[0] == grid.Run("a/model", "baseline", 1.0, True)
    monkeypatch.setattr(grid, "PROMPTS", ["nope"])
    with pytest.raises(SystemExit, match="unknown prompt"):
        grid.runs()

    easy = example(right=BASE, resolution=LEFT)
    model = Model(requests_per_minute=0, key="sk-or-v1-test")
    model._cache[model.key("a/model", build_prompt("baseline", EX, 2.0))] = answer(RESOLUTION)
    with_model = grid.Run("a/model", "baseline", 2.0, True)
    rows = solver.score([with_model], [easy, EX], model)
    assert [(r["solved_by"], r["category"]) for r in rows] == [("sans_ia", "text_identical"),
                                                               ("model", "text_identical")]
    alone = grid.Run(None, "baseline", 2.0, False)
    line = solver.summary_line(alone, solver.score([alone], [easy, EX], model))
    assert line["abstained"] == 1.0 and line["net_score"] == 0.0 and line["by_sans_ia"] == 0


# ------------------------------------------------------------------ budget

from budget import Budget, BudgetExceeded, Price  # noqa: E402


def test_budget_reserves_the_worst_case_first():
    b = Budget(max_usd=1.0, max_calls=10)
    r = b.reserve(0.6)
    with pytest.raises(BudgetExceeded):          # 0.6 in flight + 0.6 could pass 1.0: refused
        b.reserve(0.6)
    b.settle(r, 0.1)                             # it really cost 0.1
    b.reserve(0.6)
    assert b.calls == 2 and b.spent == pytest.approx(0.1)
    capped = Budget(max_usd=100, max_calls=1)
    capped.reserve(0.01)
    with pytest.raises(BudgetExceeded, match="call cap"):
        capped.reserve(0.01)


# the fake server charges $0.25 per answer; with these prices one request's worst case is about $0.41
PRICE = {"some/model": Price(1e-6, 2e-4, can_stop_thinking=True), "plain/model": Price(1e-6, 2e-4)}


def test_model_stops_before_the_budget_and_turns_thinking_off(tmp_path, fake_openrouter):
    url, calls, statuses = fake_openrouter
    budget = Budget(max_usd=0.5, max_calls=100)
    model = Model(requests_per_minute=0, url=url, key="sk-or-v1-test", catalog=PRICE, budget=budget)
    model.solve(EX, "some/model")
    assert budget.spent == pytest.approx(0.25) and budget.reserved == 0   # the real charge, from usage.cost
    with pytest.raises(BudgetExceeded):                                   # 0.25 + 0.41 > 0.5: not sent
        model.solve(EX, "some/model", prompt="short", lam=1.0)
    assert len(calls) == 1 and budget.calls == 1


def test_reasoning_is_turned_off_only_where_allowed(fake_openrouter):
    url, calls, statuses = fake_openrouter
    bodies = []
    model = Model(requests_per_minute=0, url=url, key="sk-or-v1-test", catalog=PRICE)
    import urllib.request as ur
    real = model._opener.open
    model._opener.open = lambda req, timeout: (bodies.append(json.loads(req.data)), real(req, timeout=timeout))[1]
    model.solve(EX, "some/model")
    model.solve(EX, "plain/model")
    assert bodies[0]["reasoning"] == {"effort": "none"} and "reasoning" not in bodies[1]
    with pytest.raises(RuntimeError, match="not in OpenRouter's model list"):
        model.solve(EX, "unknown/model")


def test_unknown_cost_counts_as_the_worst_case():
    price = PRICE["plain/model"]
    assert Model._charged({"cost": 0.002}, price, 0.9) == 0.002
    assert Model._charged({"prompt_tokens": 1000, "completion_tokens": 100}, price, 0.9) == pytest.approx(0.021)
    assert Model._charged({}, price, 0.9) == 0.9


def test_a_grid_stopped_by_the_budget_keeps_what_it_got(fake_openrouter, monkeypatch):
    url, calls, statuses = fake_openrouter
    monkeypatch.setattr(grid, "PAIRS", None)
    monkeypatch.setattr(grid, "MODELS", ["some/model", "plain/model"])
    monkeypatch.setattr(grid, "PROMPTS", ["baseline", "cost_aware"])
    monkeypatch.setattr(grid, "LAMBDAS", [1.0, 2.0])
    monkeypatch.setattr(grid, "SANS_IA", [True])
    runs = grid.runs()
    model = Model(requests_per_minute=0, url=url, key="sk-or-v1-test", catalog=PRICE)
    requests = solver.plan(runs, [EX], model)
    # baseline does not mention lambda: asked once for both lambdas; cost_aware once per lambda
    assert len(requests) == 2 * (1 + 2)
    assert {r["model"] for r in requests.values()} == {"some/model", "plain/model"}
    model.budget = Budget(max_usd=0.8, max_calls=100)      # room for 2 answers at $0.25 (+ a $0.41 worst case)
    status = solver.fetch(requests, model, workers=1, progress=False)
    assert status["stopped_by"] and status["answered"] == 2 and len(calls) == 2
    assert model.calls == 2 and model.budget.spent == pytest.approx(0.5)
    order = solver.interleave(requests)                      # a stop leaves every model some answers
    assert {requests[k]["model"] for k in order[:2]} == {"some/model", "plain/model"}
    rows = solver.score(runs, [EX], model)
    # the two answers are the baseline of each model, used at both lambdas: 4 rows answered of 8
    assert [r["category"] for r in rows].count("not_run") == 4
    line = solver.summary_line(runs[0], [r for r in rows if r["model"] == runs[0].model
                                         and r["prompt"] == runs[0].prompt and r["lam"] == runs[0].lam])
    assert line["not_run"] + line["blocks"] == 1


def _row(model, bid, category, code="", cost=0.01, by="model", lam=2.0):
    return {"model": model, "prompt": "v2plus", "lam": lam, "sans_ia": True, "id": bid,
            "solved_by": by, "category": category, "cost_usd": cost,
            "answer": fenced(code) if code else ""}


def test_cascade_policies_from_paid_answers():
    import cascade
    good, bad = "x = 1\n", "x = 2\n"
    rows = [
        # block 1: A right, B right (same code, other spacing), C wrong
        _row("a", 1, "text_identical", good), _row("b", 1, "normalized_identical", "x  =  1\n"),
        _row("c", 1, "different", bad),
        # block 2: A abstains, B wrong, C right
        _row("a", 2, "conflict_kept", "keep"), _row("b", 2, "different", bad), _row("c", 2, "text_identical", good),
        # block 3: solved by Sans IA for everyone, costs nothing
        *[_row(m, 3, "text_identical", good, cost=0.0, by="sans_ia") for m in "abc"],
    ]
    lines = {l["policy"]: l for l in cascade.analyze(rows)}
    assert lines["a"]["correct"] == pytest.approx(2 / 3) and lines["a"]["abstained"] == pytest.approx(1 / 3)
    # A > C: C is asked only on block 2, where A abstained
    assert lines["a > c"]["correct"] == 1.0 and lines["a > c"]["cost_usd"] == pytest.approx(0.03)
    # A + B agree on block 1 only (spacing ignored); block 2 abstains
    assert lines["a + b"]["correct"] == pytest.approx(2 / 3) and lines["a + b"]["wrong"] == 0
    # A + B > C: disagree on block 2, so C answers it
    assert lines["a + b > c"]["correct"] == 1.0
    # 2 of 3 on block 2: B and C disagree, A abstains: no majority, abstain
    assert lines["2 of 3"]["correct"] == pytest.approx(2 / 3) and lines["2 of 3"]["wrong"] == 0
    assert lines["a"]["net_score"] == pytest.approx(2 / 3)


def test_cascade_skips_blocks_a_model_did_not_answer():
    import cascade
    rows = [_row("a", 1, "text_identical", "x = 1\n"), _row("b", 1, "not_run"),
            _row("a", 2, "text_identical", "x = 1\n"), _row("b", 2, "text_identical", "x = 1\n")]
    assert {l["blocks"] for l in cascade.analyze(rows)} == {1}


def test_hint_rules_are_one_more_free_model(monkeypatch):
    monkeypatch.setattr(grid, "RULES", ("same", "one_side"))
    monkeypatch.setattr(grid, "HINTS", ("words",))
    # the sides change different words of one line: only the word merge resolves it
    words = example(base="    total = price * qty", left="    total = cost * qty", right="    total = price * count",
                    resolution="    total = cost * count")
    easy = example(right=BASE, resolution=LEFT)
    model = Model(requests_per_minute=0, key="sk-or-v1-test")
    run = grid.Run("a/model", "baseline", 2.0, True)
    requests = solver.plan([run], [easy, words, EX], model)
    assert len(requests) == 2                         # the word-merge block goes to the model too
    rows = solver.score([run], [easy, words, EX], model)
    hint = [r for r in rows if r["model"] == "rule/words"]          # same order as the blocks
    assert len(hint) == 3 and all(r["cost_usd"] == 0 and r["seconds"] == 0 for r in hint)
    assert hint[0]["solved_by"] == "sans_ia"
    assert hint[1]["category"] == "text_identical"
    assert hint[2]["category"] == "conflict_kept"     # no suggestion: abstains


def test_variants_ask_the_same_model_another_way(fake_openrouter):
    url, calls, statuses = fake_openrouter
    model = Model(requests_per_minute=0, url=url, key="sk-or-v1-test", catalog=PRICE)
    messages = [{"role": "user", "content": "hi"}]
    # a plain model keeps the key it always had, so answers of earlier stages stay valid
    import hashlib
    assert model.key("some/model", messages) == hashlib.sha256(
        json.dumps(["some/model", messages, 2048]).encode()).hexdigest()
    names = ["some/model", "some/model@think-low", "some/model@think-high", "some/model@s1", "some/model@s2"]
    assert len({model.key(n, messages) for n in names}) == 5
    model.ask("some/model@think-low", messages)
    model.ask("some/model@s1", messages)
    low, sample = BODIES[-2:]
    assert low["model"] == sample["model"] == "some/model"
    assert low["reasoning"] == {"effort": "low"} and low["max_tokens"] == arch.THINKING_TOKENS
    assert sample["reasoning"] == {"effort": "none"} and sample["temperature"] == 0.7
    assert model.worst_case("some/model@think-low", messages) > model.worst_case("some/model", messages)
    with pytest.raises(ValueError, match="unknown variant"):
        arch.split_variant("some/model@nope")


def test_grid_pairs(monkeypatch):
    monkeypatch.setattr(grid, "PAIRS", [("a/model", "v2plus"), ("a/model@s1", "v2plus_ex")])
    monkeypatch.setattr(grid, "LAMBDAS", [1.0, 2.0])
    assert [(r.model, r.prompt) for r in grid.runs()][::2] == [("a/model", "v2plus"), ("a/model@s1", "v2plus_ex")]


def test_answer_shapes():
    shape = lambda lines: routing.shape(answer(lines), EX)
    assert shape(RIGHT) == "right" and shape(LEFT) == "left" and shape(BASE) == "base"
    assert shape(LEFT + "\n" + RIGHT) == shape(RIGHT + "\n" + LEFT) == "both"
    assert shape(RESOLUTION) == "new"
    assert routing.shape(fenced(EX.snippet), EX) == "abstain" and routing.shape("no code", EX) == "invalid"
    assert routing.answer_id(answer(RIGHT), "different") == routing.answer_id(answer(RIGHT + "   # note"), "different")


def test_routing_policies():
    def row(model, bid, category, kind, ident, cost):
        return {"model": model, "prompt": "v2plus", "lam": 1.0, "sans_ia": True, "id": bid, "solved_by": "model",
                "category": category, "shape": kind, "answer_id": ident, "cost_usd": cost, "seconds": 1.0}
    ok, bad = "text_identical", "different"
    rows = [row("d/cheap", 1, ok, "right", "r", 1), row("x/sonnet", 1, bad, "new", "n", 10),
            row("d/cheap", 2, bad, "new", "n", 1), row("x/sonnet", 2, ok, "left", "l", 10)]
    for i, ids in ((1, ("r", "r")), (2, ("n", "z"))):
        rows += [row("d/cheap@s1", i, ok if i == 1 else bad, "new", ids[0], 1),
                 row("d/cheap@s2", i, ok if i == 1 else bad, "new", ids[1], 1)]
    by = {r["policy"]: r for r in routing.analyze(rows)}
    routed = by["cheap if right, else sonnet"]
    assert routed["correct"] == 2 and routed["cost_usd"] == 12 and routed["escalated_pct"] == 50
    assert routed["mean_seconds"] == 1.5
    assert (by["cheap x3 unanimous, else abstain"]["correct"], by["cheap x3 unanimous, else abstain"]["abstained"]) == (1, 1)
    assert by["cheap x3 majority, else abstain"]["wrong"] == 1
    assert by["cheap x3 unanimous, else sonnet"]["correct"] == 2
    assert "cheap if right, else sonnet" in routing.markdown(list(by.values()), routing.shapes(rows))
