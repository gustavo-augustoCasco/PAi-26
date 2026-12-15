"""Tests of data, scoring, evaluation, word-level merge, prompts and the OpenRouter model settings.

    python -m pytest tests -q
"""
import gzip
import json

import http.server
import threading

from merge_resolver.api_model import APIResolver
from merge_resolver.baselines import BaselineResolver
from merge_resolver.data import ConflictDataset, Example
from merge_resolver.evaluate import evaluate
from merge_resolver.prompts import build_prompt, full_answer
from merge_resolver.scoring import classify, summarize
from merge_resolver.wordmerge import word_merge

BEFORE = '''from decimal import Decimal

TAUX_TVA = Decimal("0.20")


def total_facture(lignes, client):
    sous_total = sum(l.prix * l.quantite for l in lignes)'''
AFTER = '''    total = sous_total - remise
    return total * (1 + TAUX_TVA)'''
LEFT = '    remise = sous_total * Decimal("0.05") if client.fidele else Decimal("0")'
BASE = '    remise = Decimal("0")'
RIGHT = '    remise = client.coupon.montant if client.coupon else Decimal("0")'
RESOLUTION = '''    remise = Decimal("0")
    if client.fidele:
        remise += sous_total * Decimal("0.05")
    if client.coupon:
        remise += client.coupon.montant'''
RECORD = {
    "id": "demo:0", "repo": "demo/factures", "source": "D", "resolution_kind": "other",
    "context_before": BEFORE, "left": LEFT, "base": BASE, "right": RIGHT,
    "context_after": AFTER, "resolution": RESOLUTION,
}
EX = Example.from_record(RECORD)


def fenced(code):
    return f"```python\n{code}\n```"


def answer(resolution):
    return fenced("\n".join([BEFORE, resolution, AFTER]))


def category(response):
    return classify(response, EX).category


def test_example_is_built_from_fields():
    assert EX.snippet.count("<<<<<<< left") == 1 and EX.prompt.endswith("```")
    assert Example.from_record({**RECORD, "snippet": EX.snippet}).before == EX.before
    assert EX.reference == "\n".join([BEFORE, RESOLUTION, AFTER])


def test_categories():
    assert category(answer(RESOLUTION)) == "text_identical"
    assert category("<think>both discounts add up</think>\n" + answer(RESOLUTION)) == "text_identical"
    commented = RESOLUTION.replace('Decimal("0.05")', 'Decimal("0.05")  # fidelite')
    assert category(answer(commented)) == "normalized_identical"
    parenthesised = RESOLUTION.replace('client.coupon.montant', '(client.coupon.montant)')
    assert category(answer(parenthesised)) == "ast_identical"
    assert category(fenced(EX.snippet)) == "conflict_kept"
    assert category(answer(RIGHT)) == "different"


def test_invalid_answers():
    assert category("I would keep both discounts.") == "invalid"                    # no code block
    assert category(answer(RESOLUTION) + "\n" + fenced("x = 1")) == "invalid"       # two blocks
    assert category(answer(RESOLUTION).replace("0.20", "0.21")) == "invalid"        # context changed
    assert category(answer("    remise = (")) == "invalid"                          # not valid Python
    assert category(answer("<<<<<<< left\n" + LEFT)) == "invalid"                   # marker left behind
    assert category("<think>never finished") == "invalid"


def test_code_containing_fences_or_think_tags():
    doc = RESOLUTION + '\n    doc = """```\n    <think>x</think>\n    ```"""'
    ex = Example.from_record({**RECORD, "resolution": doc})
    reply = fenced("\n".join([BEFORE, doc, AFTER]))
    assert classify(reply, ex).category == "text_identical"
    assert classify("ok</think>\n" + reply, ex).category == "text_identical"


def test_summary():
    s = summarize(["text_identical", "ast_identical", "conflict_kept", "different"], lam=2.0)
    assert s["correct"] == 0.5 and s["precision"] == 2 / 3 and s["net_score"] == 0.0


class Answer:
    def __init__(self, text):
        self.text, self.token_ids = text, []


class KeepLeft:
    """Stand-in model for the tests: always answers with the left side."""

    def generate(self, prompts, num_samples=1, max_new_tokens=0, temperature=0.0):
        return [[Answer(fenced(EX.with_side("left")))] * num_samples for _ in prompts]


def test_dataset_and_evaluation(tmp_path):
    path = tmp_path / "blocks.jsonl.gz"
    rejected = {"status": "rejected"}
    with gzip.open(path, "wt", encoding="utf-8") as f:
        f.write(json.dumps(RECORD) + "\n")
        # rejected by a filter that only mattered for training: used
        f.write(json.dumps({**RECORD, **rejected, "id": "demo:1", "reject_reason": "over_512_tokens"}) + "\n")
        # no reference, broken reference, duplicate: skipped
        f.write(json.dumps({**RECORD, **rejected, "id": "demo:2", "resolution": None,
                            "reject_reason": "context_after_missing"}) + "\n")
        f.write(json.dumps({**RECORD, **rejected, "id": "demo:3",
                            "reject_reason": "markers_left_in_resolution"}) + "\n")
        f.write(json.dumps({**RECORD, **rejected, "id": "demo:4", "reject_reason": "duplicate"}) + "\n")
    data = ConflictDataset(str(path))
    assert [ex.id for ex in data] == ["demo:0", "demo:1"] and data.skipped == 3
    assert len(ConflictDataset(str(path), repos={"other/repo"})) == 0
    report, rows = evaluate(KeepLeft(), data.examples[:1], lam=2.0)
    assert rows[0]["category"] == "different"
    assert report["overall"]["net_score"] == -2.0 and report["non_trivial"]["n"] == 1
    assert report["by_repo"]["demo/factures"]["n"] == 1


def test_line_lists_keep_empty_lines():
    # current dataset format: code fields as lists of lines; [""] is one empty line, [] is none
    rec = {**RECORD, "context_before": BEFORE.split("\n"), "left": [""], "base": [],
           "right": RIGHT.split("\n"), "context_after": AFTER.split("\n"),
           "resolution": RESOLUTION.split("\n")}
    ex = Example.from_record(rec)
    assert ex.left == [""] and ex.base == [] and ex.reference == EX.reference


def test_reference_strategies():
    answer_of = lambda name: BaselineResolver(name).generate([EX.prompt])[0][0].text
    assert classify(answer_of("abstain"), EX).category == "conflict_kept"
    assert classify(answer_of("left"), EX).category == "different"
    assert answer_of("right") == fenced(EX.with_side("right"))
    assert answer_of("both") == fenced("\n".join([BEFORE, LEFT, RIGHT, AFTER]))
    left_wins = Example.from_record({**RECORD, "resolution": LEFT})
    assert classify(answer_of("left"), left_wins).category == "text_identical"


def test_api_model_retries_and_caches(tmp_path, monkeypatch):
    calls = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.headers.get("Authorization"), body["model"]))
            if len(calls) == 1:                       # first call: rate limited
                self.send_response(429)
                self.send_header("Retry-After", "0")
                self.end_headers()
                return
            reply = {"choices": [{"message": {"content": fenced(EX.reference)}}]}
            data = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("http_proxy", "HTTP_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    base = f"http://127.0.0.1:{server.server_port}/v1"
    cache = tmp_path / "cache.jsonl"
    try:
        model = APIResolver("some-model", base, api_key="k", requests_per_minute=0, cache=str(cache))
        report, rows = evaluate(model, [EX], lam=2.0)
        assert rows[0]["category"] == "text_identical" and len(calls) == 2
        assert calls[1] == ("Bearer k", "some-model")
        again = APIResolver("some-model", base, api_key="k", requests_per_minute=0, cache=str(cache))
        assert again.generate([EX.prompt])[0][0].text == fenced(EX.reference) and len(calls) == 2
    finally:
        server.shutdown()


def test_openrouter_settings_come_from_env(monkeypatch):
    import pytest
    from merge_resolver import api_model

    monkeypatch.setattr(api_model, "load_env_file", lambda: None)   # ignore the real Front B/.env
    monkeypatch.delenv("OPENROUTER_BASE_URL", raising=False)
    monkeypatch.setenv("OPENROUTER_MODEL", "some/model")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(SystemExit, match="OPENROUTER_API_KEY not found"):
        APIResolver.from_env()
    monkeypatch.setenv("OPENROUTER_API_KEY", "abc123")                 # prefix cut off
    with pytest.raises(SystemExit, match="looks incomplete"):
        APIResolver.from_env()
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-v1-test")
    model = APIResolver.from_env()
    assert model.model == "some/model" and model.api_key == "sk-or-v1-test"
    assert model.url == "https://openrouter.ai/api/v1/chat/completions" and model.is_openrouter
    assert APIResolver.from_env("other/model").model == "other/model"   # --model api:<ID>
    monkeypatch.delenv("OPENROUTER_MODEL")
    with pytest.raises(SystemExit, match="No model chosen"):
        APIResolver.from_env()


# --------------------------------------------------------------------------
# Word-level merge and prompts
# --------------------------------------------------------------------------


def test_word_merge_applies_changes_to_different_words():
    base = ["x = compute(a, b, tol=1e-6)"]
    left = ["x = compute(a, c, tol=1e-6)"]     # left changed b -> c
    right = ["x = compute(a, b, tol=1e-9)"]    # right changed the tolerance
    assert word_merge(base, left, right) == ["x = compute(a, c, tol=1e-9)"]


def test_word_merge_gives_up_when_both_sides_change_the_same_words():
    assert word_merge(["remise = 0"], ["remise = 1"], ["remise = 2"]) is None
    # A number is one token: no made-up 2e-3 out of 1e-3 and 2e-4.
    assert word_merge(["f(c, 0.0, 1e-4)"], ["f(c, 0.0, 1e-3)"], ["f(c, 0.0, 2e-4)"]) is None
    assert word_merge(BASE.split("\n"), LEFT.split("\n"), RIGHT.split("\n")) is None


def test_word_merge_in_evaluate_skips_the_model():
    rec = dict(RECORD, left="    remise = Decimal('1')", base="    remise = Decimal('0')",
               right="    remise = Decimal('0')  # TODO", resolution="    remise = Decimal('1')  # TODO")
    ex = Example.from_record(rec)
    report, rows = evaluate(BaselineResolver("abstain"), [ex, EX], use_word_merge=True)
    assert [r["solved_by"] for r in rows] == ["word_merge", "model"]
    assert [r["category"] for r in rows] == ["text_identical", "conflict_kept"]


def test_prompt_v2_is_a_system_and_user_pair_with_the_file_path():
    ex = Example.from_record(dict(RECORD, file="pkg/factures.py"))
    system, user = build_prompt(ex, "v2")
    assert "diff3" in system and user.startswith("File: pkg/factures.py\n")
    assert [m["role"] for m in APIResolver.messages((system, user))] == ["system", "user"]
    assert build_prompt(ex, "baseline") == ex.prompt
    # The baselines read the snippet from the user message: same answer with both prompts.
    left = BaselineResolver("left")
    assert left.resolve((system, user)) == left.resolve(ex.prompt) == ex.with_side("left")


def test_prompt_v2plus_answers_hold_the_resolution_only():
    class Model:   # answers like a model given v2plus: explanation, then the resolution alone
        def __init__(self, block):
            self.block = block

        def generate(self, prompts, num_samples=1, max_new_tokens=0, temperature=0.0):
            assert "only the lines that replace the conflict" in prompts[0][0]
            return [[type("A", (), {"text": f"Both kept.\n```python\n{self.block}\n```"})()]]

    cats = lambda block: evaluate(Model(block), [EX], prompt="v2plus")[1][0]["category"]
    assert cats(RESOLUTION) == "text_identical"
    assert cats("ABSTAIN") == "conflict_kept"
    assert cats(LEFT) == "different"
    assert full_answer("no block", EX, "v2plus") == "no block"
    assert classify(full_answer("ABSTAIN", EX, "v2plus"), EX).category == "conflict_kept"   # bare word
    # The baselines answer the whole snippet: unaffected by v2plus.
    assert evaluate(BaselineResolver("abstain"), [EX], prompt="v2plus")[1][0]["category"] == "conflict_kept"


def test_prompt_lambda_states_the_scoring_in_numbers():
    original, _ = build_prompt(EX, "v2")
    assert "costs twice as much" in original
    for name, abstain in (("v2", "returning the snippet unchanged"), ("v2plus", "answering ABSTAIN")):
        assert f"a wrong one loses 1.5 points, and {abstain} scores 0." in build_prompt(EX, name, 1.5)[0]
        assert "loses 1 point," in build_prompt(EX, name, 1)[0]
        assert "twice" not in build_prompt(EX, name, 2)[0]
    assert build_prompt(EX, "baseline", 1.5) == EX.prompt      # the original prompt never mentions it
