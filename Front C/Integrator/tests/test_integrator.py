"""End-to-end tests on temporary Git repositories. The model is simulated: nothing is sent."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pai  # noqa: E402
from integrator import settings  # noqa: E402

HAS_GIT = shutil.which("git") is not None
FAKE_KEY = "sk-or-v1-test"


def run_cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = pai.main(list(args))
    return code, out.getvalue(), err.getvalue()


class Reply:
    def __init__(self, text, cost=0.001):
        self.text, self.cost = text, cost


class FakeClient:
    """Stands in for Front B's arch.Model: returns the given answers in order."""
    def __init__(self, *answers):
        self.answers, self.prompts = list(answers), []

    def solve(self, ex, model, prompt="baseline", lam=2.0):
        from arch import build_prompt
        self.prompts.append(build_prompt(prompt, ex, lam))
        return Reply(self.answers.pop(0))


def FakeModel(*answers):
    """What make_model returns: (client, model ID)."""
    return FakeClient(*answers), "test/model"


@unittest.skipUnless(HAS_GIT, "Git is not installed")
class RepoTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.git("init", "-q", "-b", "main")
        # Tests never read the Front C/.env of whoever runs them, nor their real key.
        for p in (patch.object(settings, "ENV_FILE", self.dir / "none.env"),
                  patch.dict(os.environ, {"OPENROUTER_API_KEY": "", "OPENROUTER_MODEL": ""})):
            p.start()
            self.addCleanup(p.stop)
        load = settings.load
        p = patch.object(settings, "load", lambda model=None, env_file=None: load(model, self.dir / "none.env"))
        p.start()
        self.addCleanup(p.stop)

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
                               "-c", "core.autocrlf=false", *args],
                              cwd=self.dir, capture_output=True, text=True, check=False)

    def write(self, name, text):
        (self.dir / name).write_text(text, encoding="utf-8")

    def commit(self, msg="c"):
        self.git("add", "-A")
        self.assertEqual(self.git("commit", "-q", "-m", msg).returncode, 0)

    def conflict(self, base, left, right, name="calc.py"):
        """A merge stopped on a conflict: left is main's version, right the incoming branch's."""
        self.write(name, base)
        self.commit("base")
        self.git("checkout", "-q", "-b", "other")
        self.write(name, right)
        self.commit("right")
        self.git("checkout", "-q", "main")
        self.write(name, left)
        self.commit("left")
        r = self.git("merge", "other")
        self.assertNotEqual(r.returncode, 0, "the merge should stop on a conflict")


class TestRouting(RepoTest):
    def test_clean_repo_has_nothing_to_do(self):
        self.write("a.py", "x = 1\n")
        self.commit()
        code, out, _ = run_cli(str(self.dir))
        self.assertEqual(code, 0)
        self.assertIn("nothing to do", out)

    def test_needs_a_first_commit(self):
        code, _, err = run_cli(str(self.dir))
        self.assertEqual(code, 1)
        self.assertIn("first commit", err)

    def test_not_a_repository(self):
        with tempfile.TemporaryDirectory() as empty:
            code, _, err = run_cli(empty)
        self.assertEqual(code, 1)
        self.assertIn("Not inside a Git repository", err)

    def test_forcing_merge_without_conflicts_is_refused(self):
        self.write("a.py", "x = 1\n")
        self.commit()
        code, _, err = run_cli(str(self.dir), "--mode", "merge", "--no-ai")
        self.assertEqual(code, 1)
        self.assertIn("no conflict", err)


class TestImpactRoute(RepoTest):
    def setUp(self):
        super().setUp()
        self.write("lib.py", "def area(w):\n    return w * w\n")
        self.write("app.py", "from lib import area\n\n\ndef main():\n    return area(3)\n")
        self.commit()
        self.write("lib.py", "def area(w, h):\n    return w * h\n")   # new required argument

    def test_changed_signature_goes_to_front_a(self):
        code, out, _ = run_cli(str(self.dir), "--no-ai", "--json")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual((report["front"], report["route"]), ("A", "impact"))
        self.assertFalse(report["ai"]["on"])
        calls = [c for m in report["result"]["changes"] for c in m["calls"]]
        self.assertEqual([(c["caller"], c["file"], c["compatibility"]) for c in calls],
                         [("app.main", "app.py", "incompatible")])

    def test_text_report(self):
        code, out, _ = run_cli(str(self.dir), "--no-ai")
        self.assertEqual(code, 0)
        self.assertIn("Front A · impact analysis", out)
        self.assertIn("Signature INCOMPATIBLE", out)

    def test_ai_needs_the_settings_before_any_work(self):
        with patch("integrator.front_a.run") as front_a_run:
            code, _, err = run_cli(str(self.dir))
        self.assertEqual(code, 1)
        self.assertIn("OPENROUTER_API_KEY not found", err)
        front_a_run.assert_not_called()


class TestMergeRoute(RepoTest):
    WORDS = ("total = price(a, b)\n", "total = price(a2, b)\n", "total = price(a, b2)\n")
    CLASH = ("rate = 1\n", "rate = 2\n", "rate = 3\n")

    def test_word_merge_without_ai(self):
        self.conflict(*self.WORDS)
        code, out, _ = run_cli(str(self.dir), "--no-ai", "--apply")
        self.assertEqual(code, 0, out)
        self.assertIn("RESOLVED (no AI)", out)
        self.assertIn("each side changed different words", out)
        self.assertEqual((self.dir / "calc.py").read_text(encoding="utf-8"), "total = price(a2, b2)\n")
        # Written, but never staged: Git still lists the file as conflicted.
        self.assertIn("calc.py", self.git("diff", "--name-only", "--diff-filter=U").stdout)

    def test_without_apply_nothing_is_written(self):
        self.conflict(*self.WORDS)
        before = (self.dir / "calc.py").read_text(encoding="utf-8")
        code, out, _ = run_cli(str(self.dir), "--no-ai")
        self.assertEqual(code, 0)
        self.assertIn("Nothing was written", out)
        self.assertEqual((self.dir / "calc.py").read_text(encoding="utf-8"), before)

    def test_real_clash_is_left_when_ai_is_off(self):
        self.conflict(*self.CLASH)
        code, out, _ = run_cli(str(self.dir), "--no-ai", "--apply")
        self.assertEqual(code, 0)
        self.assertIn("LEFT FOR YOU", out)
        self.assertIn("<<<<<<<", (self.dir / "calc.py").read_text(encoding="utf-8"))

    def test_model_resolves_with_prompt_v2plus(self):
        self.conflict(*self.CLASH)
        model = FakeModel("Left set 2, right set 3; right is newer.\n```python\nrate = 3\n```")
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": FAKE_KEY, "OPENROUTER_MODEL": "test/model"}), \
                patch("integrator.front_b.make_model", return_value=model):
            code, out, _ = run_cli(str(self.dir), "--apply", "--json")
        self.assertEqual(code, 0)
        report = json.loads(out)
        self.assertEqual((report["front"], report["ai"]["model"]), ("B", "test/model"))
        block = report["result"][0]["blocks"][0]
        self.assertEqual((block["solved_by"], block["resolution"]), ("model", ["rate = 3"]))
        self.assertEqual((self.dir / "calc.py").read_text(encoding="utf-8"), "rate = 3\n")
        system, user = model[0].prompts[0]        # v2+: a system message, then the diff3 snippet
        self.assertIn("ABSTAIN", system["content"])
        self.assertIn("File: calc.py", user["content"])
        self.assertIn("||||||| base\nrate = 1\n=======", user["content"])

    def test_model_abstains(self):
        self.conflict(*self.CLASH)
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": FAKE_KEY, "OPENROUTER_MODEL": "test/model"}), \
                patch("integrator.front_b.make_model", return_value=FakeModel("ABSTAIN")):
            code, out, _ = run_cli(str(self.dir), "--apply")
        self.assertEqual(code, 0)
        self.assertIn("LEFT FOR YOU — the model abstained", out)

    def test_resolved_but_not_staged_then_impact(self):
        self.conflict(*self.WORDS)
        run_cli(str(self.dir), "--no-ai", "--apply")
        code, out, _ = run_cli(str(self.dir), "--no-ai")
        self.assertEqual(code, 0)
        self.assertIn("git add", out)                       # waits for the developer's review
        self.git("add", "calc.py")
        code, out, _ = run_cli(str(self.dir), "--no-ai")
        self.assertEqual(code, 0)
        self.assertIn("Front A · impact analysis", out)     # then the merged changes are analyzed


class TestSettings(unittest.TestCase):
    def test_terminal_wins_over_file_and_model_option_wins_over_both(self):
        with tempfile.TemporaryDirectory() as d:
            env = Path(d) / ".env"
            env.write_text("OPENROUTER_API_KEY=sk-or-v1-file\nOPENROUTER_MODEL=file/model\n", encoding="utf-8")
            with patch.dict(os.environ, {"OPENROUTER_API_KEY": "sk-or-v1-terminal", "OPENROUTER_MODEL": ""}):
                conf = settings.load(None, env)
                self.assertEqual((conf.api_key, conf.model), ("sk-or-v1-terminal", "file/model"))
                self.assertEqual(settings.load("cli/model", env).model, "cli/model")
                self.assertEqual(os.environ["OPENROUTER_MODEL"], "cli/model")   # Front A sees it too

    def test_incomplete_key(self):
        with self.assertRaisesRegex(settings.SettingsError, "incomplete"):
            settings.Settings("abc", "m/x").check()


if __name__ == "__main__":
    unittest.main()
