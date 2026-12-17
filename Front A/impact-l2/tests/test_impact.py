"""Offline regression tests independent of Requests."""
import ast
import difflib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from analyze_impact import format_report
from impact import InputError, analyze
from impact.signature import check_signature
from impact.diff_parser import parse_diff

CLI = Path(__file__).resolve().parents[1] / "analyze_impact.py"


def invoke_cli(*args):
    return subprocess.run([sys.executable, str(CLI), *args], encoding="utf-8",
                          capture_output=True, check=False)


def write_file(file_path, source):
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(source, encoding="utf-8")


class SnapshotCase(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.a, self.b, self.d = self.root / "a", self.root / "b", self.root / "change.diff"
        self.a.mkdir()
        self.b.mkdir()
        self.d.touch()

    def write_fixture(self, before, after, context_lines=1):
        text = []
        for name in sorted(set(before) | set(after)):
            if name in before:
                write_file(self.a / name, before[name])
            if name in after:
                write_file(self.b / name, after[name])
            text.extend(difflib.unified_diff(
                before.get(name, "").splitlines(True), after.get(name, "").splitlines(True),
                "a/" + name if name in before else "/dev/null",
                "b/" + name if name in after else "/dev/null", n=context_lines,
            ))
        write_file(self.d, "".join(text))

    def analyze_fixtures(self, **kwargs):
        return analyze(before=self.a, after=self.b, diff=self.d, **kwargs)

    def test_imports_and_scope(self):
        before = {
            "src/p/target.py": "def f(x): return x\n",
            "src/p/other.py": "def f(x): return 42\n",
            "src/p/caller.py": (
                "from .target import f as z\nimport p.target as m\nfrom . import target\n"
                "from .other import f\nclass C:\n"
                "    def g(self): return z(1) + m.f(1) + target.f(1) + f(1)\n"
            ),
        }
        after = {**before, "src/p/target.py": "def f(x, *, y): return x\n"}
        self.write_fixture(before, after)
        r = self.analyze_fixtures()
        calls = r["changes"][0]["calls"]
        self.assertEqual(len(calls), 3)
        self.assertEqual({c["caller"] for c in calls}, {"p.caller.C.g"})
        self.assertEqual({c["line"] for c in calls}, {6})
        self.assertEqual(r["summary"]["incompatible"], 3)
        self.assertIn("No callers found", format_report(self.analyze_fixtures(scope="src/p/target.py")))
        self.assertEqual(self.analyze_fixtures(scope=["src/p/target.py", "src/p/caller.py"])["summary"]["incompatible"], 3)
        self.assertEqual(self.analyze_fixtures(scope=["src/p/caller.py"])["status"], "no_python_changes")

    def test_name_resolution_without_importing_code(self):
        before = {"target.py": "raise Exception('must not execute')\ndef f(x): return x\n",
                 "caller.py": (
                    "from target import f\n"
                    "def a(f): return f(1)\n"
                    "def b():\n    f = get_target()\n    return f(2)\n"
                    "def c(obj): return obj.f(3)\n"
                    "def d(): return [f(3) for f in items]\n"
                    "def e(): return f(3)\n"
                 ), "other.py": "def g(): return f(2)\n"}
        self.write_fixture(before, {**before, "target.py": "raise Exception('must not execute')\ndef f(x): return x + 1\n"})
        r = self.analyze_fixtures()
        self.assertEqual([x["caller"] for x in r["changes"][0]["calls"]], ["caller.e"])
        self.assertEqual(r["summary"]["unresolved_calls"], 6)
        self.assertIn("obj.f", format_report(r, details=True))

    def test_caller_already_updated(self):
        self.write_fixture({"m.py": "def f(x): return x\ndef g(): return f(2)\n"},
                    {"m.py": "def f(x, *, y): return x\ndef g(): return f(2, y=4)\n"})
        r = self.analyze_fixtures()
        self.assertEqual([m["function"] for m in r["changes"]], ["m.f", "m.g"])
        self.assertEqual(r["summary"]["compatible"], 1)
        self.assertEqual(r["summary"]["incompatible"], 0)

    def test_shifted_hunks_and_nested_definition(self):
        a = ("def first():\n    x = 1\n    return x\n\ndef outer():\n"
             "    def inner():\n        x = 1\n        return x\n    return inner()\n")
        b = a.replace("    x = 1\n    return", "    x = 2\n    x += 2\n    x += 2\n    return")
        b = b.replace("        x = 1\n", "")
        self.write_fixture({"p.py": a}, {"p.py": b}, context_lines=0)
        r = self.analyze_fixtures()
        self.assertEqual([m["function"] for m in r["changes"]], ["p.first", "p.outer.inner"])
        self.assertEqual(r["changes"][1]["calls"][0]["caller"], "p.outer")

    def test_added_and_removed_files(self):
        self.write_fixture({"a.py": "def a(): return 1\n"}, {"b.py": "def b(): return 1\n"})
        r = self.analyze_fixtures()
        self.assertIn("removed", " ".join(r["warnings"]))
        self.assertEqual(r["changes"][0]["function"], "b.b")
        self.assertIsNone(r["changes"][0]["before_signature"])

    def test_module_level_change(self):
        self.write_fixture({"x.py": "K = 1\ndef f(): return K\n"}, {"x.py": "K = 2\ndef f(): return K\n"})
        r = self.analyze_fixtures()
        self.assertFalse(r["changes"])
        self.assertIn("outside function definitions", " ".join(r["warnings"]))

    def test_rebinding_in_source_module(self):
        a = {"source.py": "def f(): return 1\nf = other\n", "u.py": "from source import f\ndef g(): f()\n"}
        self.write_fixture(a, {**a, "source.py": a["source.py"].replace("1", "2")})
        self.assertEqual(self.analyze_fixtures()["summary"]["edges"], 0)

    def test_partial_analysis_with_invalid_file(self):
        a = {"p.py": "def f(): return 0\n", "invalid.py": "def i( \n"}
        self.write_fixture(a, {**a, "p.py": "def f(): return 2\n"})
        r = self.analyze_fixtures()
        self.assertIn("invalid.py", str(r["warnings"]))
        self.assertEqual(r["summary"]["indexed_files"], 1)

    def test_syntax_error_in_modified_file(self):
        self.write_fixture({"m.py": "def f(): pass\n"}, {"m.py": "def f( : pass\n"})
        with self.assertRaisesRegex(InputError, "m.py"):
            self.analyze_fixtures()

    def test_empty_or_mismatched_diff(self):
        self.assertEqual(self.analyze_fixtures()["status"], "empty_diff")
        self.write_fixture({"m.py": "def f(): pass\n"}, {"m.py": "def f(): return 2\n"})
        write_file(self.b / "m.py", "def f(): return 3\n")
        with self.assertRaisesRegex(InputError, "mismatch"):
            self.analyze_fixtures()

    def test_invalid_inputs(self):
        for args in ([], ["--before", self.a], ["--repo", self.a, "--diff", self.d]):
            self.assertEqual(invoke_cli(*args).returncode, 2)
        with self.assertRaises(InputError):
            self.analyze_fixtures(scope="../")
        with self.assertRaises(InputError):
            self.analyze_fixtures(scope="missing-scope")
        for data in (b"abc", b"--- a/../../s.py\n+++ b/s.py\n@@ -1 +1 @@\n-x\n+y",
                      b"--- a/a.py\n+++ b/a.py\n@@ -1 +1 @@\n-x"):
            with self.assertRaises(InputError):
                parse_diff(data)

    def test_git_unavailable(self):
        with patch("impact.inputs.subprocess.run", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(InputError, "Git was not found"):
                analyze(repo=self.a)
            self.assertEqual(self.analyze_fixtures()["status"], "empty_diff")

    def test_async_function_with_decorator(self):
        a = "async def f(x): return x\nasync def g(): return await f(5)\n"
        self.write_fixture({"a.py": a}, {"a.py": "@decorator\n" + a})
        self.assertEqual(self.analyze_fixtures()["summary"]["inconclusive"], 1)


class SignatureTests(unittest.TestCase):
    def test_argument_and_parameter_kinds(self):
        examples = [
            ("x, *, y", "1", "incompatible"),
            ("x, *, y", "1, 2", "incompatible"),
            ("x, *, y", "1, y=3", "compatible"),
            ("x, *, y=None", "1", "compatible"),
            ("a, /, b=2", "a=3", "incompatible"),
            ("a, /, b=2", "3, b=4", "compatible"),
            ("a, *val, b=1, **op", "3, 4, extra=5", "compatible"),
            ("a, *val, b", "1, 2, 3", "incompatible"),
            ("x", "1, x=3", "incompatible"),
            ("x", "1, other=4", "incompatible"),
            ("x", "*args", "inconclusive"),
            ("x", "**kw", "inconclusive"),
        ]
        for signature, args, expected in examples:
            with self.subTest(signature=signature, args=args):
                f = ast.parse(f"def f({signature}): pass").body[0]
                call = ast.parse(f"f({args})").body[0].value
                self.assertEqual(check_signature(f, call)[0], expected)


@unittest.skipUnless(shutil.which("git"), "Requires Git")
class GitInputTests(unittest.TestCase):
    def git(self, *args):
        return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=self.repo,
                              capture_output=True, check=True).stdout

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.repo = Path(d.name).resolve()
        self.git("init", "-q")
        self.f = self.repo / "src/p/target.py"
        self.g = self.repo / "src/p/café.py"
        write_file(self.f, "def f(v): return v\n")
        write_file(self.g, "from .target import f\ndef g(): return f(0)")
        self.git("add", ".")
        self.git("-c", "user.name=Test", "-c", "user.email=test@example.org",
                 "-c", "commit.gpgsign=false", "commit", "-qm", "Base")

    def test_staged_unstaged_and_untracked_files(self):
        write_file(self.repo / "new_file.py", "from p.target import f\ndef g(): f()\n")
        self.assertEqual(analyze(repo=self.repo)["status"], "empty_diff")
        write_file(self.f, "def f(v, *, k): return v\n")
        self.git("add", "src/p/target.py")
        r = analyze(repo=self.f.parent)
        self.assertEqual(r["summary"]["incompatible"], 1)
        self.assertEqual(r["summary"]["indexed_files"], 2)
        write_file(self.g, "from .target import f\ndef g(): return f(0, k=1)")
        status = self.git("status", "--porcelain")
        version = self.git("rev-parse", "HEAD")
        ret = invoke_cli("--repo", self.g.parent, "--json")
        self.assertEqual(ret.returncode, 0, ret.stderr)
        data = json.loads(ret.stdout)
        self.assertEqual(data["summary"]["compatible"], 1)
        self.assertEqual(data["summary"]["incompatible"], 0)
        self.assertEqual(status, self.git("status", "--porcelain"))
        self.assertEqual(version, self.git("rev-parse", "HEAD"))

    def test_removed_git_file(self):
        self.g.unlink()
        r = analyze(repo=self.repo, scope="src/p/café.py")
        self.assertIn("removed", str(r["warnings"]))

    def test_filename_with_spaces(self):
        p = self.repo / "path with spaces.py"
        write_file(p, "def new_function(): pass\n")
        self.git("add", ".")
        self.assertEqual(analyze(repo=self.repo)["changes"][0]["file"], p.name)


if __name__ == "__main__":
    unittest.main()
