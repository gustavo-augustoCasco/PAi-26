#!/usr/bin/env python3
"""extract_conflicts.py - PAi 26 THALES, Frente B, module 1.

Turns Git history into model inputs for merge-conflict resolution (Python only).
Follows section 4 of the project specification (19/11/2026):

  1. fetch      clone the repo (or use a local one), fetch branches and PR refs
  2. list       commits with exactly two parents
  3. replay     re-merge the two parents in diff3 style -> base / left / right
  4. cut        one record per conflict block, up to 20 context lines each side
  5. reference  developer's resolution = text between the context lines in the
                real merge commit; ambiguous position -> block rejected
  6. filter     > 20 lines, > 512 tokens, resolution longer than the three
                sides together, exact duplicates
  7. write      repos.jsonl, merges.jsonl, conflicts.jsonl (with reject reasons)

Two commands:

  mine     build the dataset from the history of one or more repositories
  current  extract the blocks of a merge that is conflicted right now
           (the input of the suggestion module / CLI; no reference resolution)

Examples:

  python extract_conflicts.py mine https://github.com/pallets/flask ../click \
         --out data --max-merges 500 --max-blocks-per-repo 50 --source B
  python extract_conflicts.py current --repo . > conflicts_now.jsonl

Needs Python >= 3.9 and git >= 2.38 (for `git merge-tree --write-tree`).
No third-party package is required; `--tokenizer` needs `transformers`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

CONTEXT_LINES = 20  # max context lines on each side of a conflict
MAX_LINES = 20      # max lines of left, base, right and resolution
MAX_TOKENS = 512    # max tokens of the prompt

# Instruction adapted from Merge-Bench, kept in English for the model.
PROMPT_INSTRUCTION = (
    "You are a merge conflict resolution expert. Below is a code snippet with "
    "surrounding context that contains a merge conflict. Return the entire "
    "snippet, including all context, in a single Markdown code block. Do not "
    "modify the context and keep the spacing exactly as provided. Think about "
    "the intent of both sides of the merge. If you are unsure how to resolve "
    "the conflict, or if the intent is ambiguous, return the snippet "
    "unchanged, with the conflict.\n\nHere is the code snippet:"
)

# Conflict markers are exactly 7 characters. Nested conflicts coming from a
# virtual merge base use longer markers and are left inside the base section.
RE_START = re.compile(r"^<{7}( |$)")
RE_BASE = re.compile(r"^\|{7}( |$)")
RE_SEP = re.compile(r"^={7}$")
RE_END = re.compile(r"^>{7}( |$)")


class GitError(RuntimeError):
    pass


def git(repo, *args, ok=(0,)):
    """Run git in `repo` and return the CompletedProcess (bytes output)."""
    cmd = ["git"] + (["-C", str(repo)] if repo else []) + list(args)
    proc = subprocess.run(cmd, capture_output=True)
    if ok is not None and proc.returncode not in ok:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise GitError(f"{' '.join(cmd)} -> exit {proc.returncode}: {err}")
    return proc


def text(raw: bytes) -> str:
    return raw.decode("utf-8", "replace").strip()


def check_git_version():
    out = text(git(None, "--version").stdout)
    m = re.search(r"(\d+)\.(\d+)", out)
    if not m or (int(m.group(1)), int(m.group(2))) < (2, 38):
        sys.exit(f"git >= 2.38 is required, found: {out}")


# --------------------------------------------------------------------------
# Conflict parsing and block cutting (shared by `mine` and `current`)
# --------------------------------------------------------------------------

def split_lines(content: str) -> list[str]:
    """Split on \\n only, so indentation and odd characters stay untouched."""
    lines = content.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def parse_conflicts(lines: list[str]):
    """Return the conflict blocks of a diff3-style conflicted file.

    Each block is a dict with the indexes of its first and last marker lines
    and the left / base / right lines. Raises ValueError on malformed markers
    or when the base section is missing (file not in diff3 style).
    """
    blocks, state, cur = [], None, None
    for i, raw in enumerate(lines):
        line = raw.rstrip("\r")
        if state is None:
            if RE_START.match(line):
                cur = {"start": i, "left": [], "base": [], "right": []}
                state = "left"
        elif RE_START.match(line):
            raise ValueError("conflict marker opened inside another conflict")
        elif state == "left":
            if RE_BASE.match(line):
                state = "base"
            elif RE_SEP.match(line):
                raise ValueError("no base section (conflict is not in diff3 style)")
            else:
                cur["left"].append(raw)
        elif state == "base":
            if RE_SEP.match(line):
                state = "right"
            else:
                cur["base"].append(raw)
        elif state == "right":
            if RE_END.match(line):
                cur["end"] = i
                blocks.append(cur)
                state, cur = None, None
            else:
                cur["right"].append(raw)
    if state is not None:
        raise ValueError("unterminated conflict marker")
    return blocks


def cut_blocks(lines: list[str], blocks: list[dict]) -> list[dict]:
    """Attach up to CONTEXT_LINES of context to each block, never crossing
    into a neighbouring conflict."""
    for i, b in enumerate(blocks):
        lo = max(b["start"] - CONTEXT_LINES, blocks[i - 1]["end"] + 1 if i else 0)
        nxt = blocks[i + 1]["start"] if i + 1 < len(blocks) else len(lines)
        hi = min(b["end"] + 1 + CONTEXT_LINES, nxt)
        b["before"] = lines[lo:b["start"]]
        b["after"] = lines[b["end"] + 1:hi]
        b["at_file_start"] = b["start"] == 0
        b["at_file_end"] = b["end"] == len(lines) - 1
    return blocks


def build_snippet(b: dict) -> str:
    """Context + conflict, as Git writes it, with neutral marker labels."""
    return "\n".join(
        b["before"]
        + ["<<<<<<< left"] + b["left"]
        + ["||||||| base"] + b["base"]
        + ["======="] + b["right"]
        + [">>>>>>> right"]
        + b["after"]
    )


def build_prompt(snippet: str) -> str:
    return f"{PROMPT_INSTRUCTION}\n```python\n{snippet}\n```"


# --------------------------------------------------------------------------
# Reference resolution (step 5)
# --------------------------------------------------------------------------

def occurrences(haystack: list[str], needle: list[str], start: int = 0) -> list[int]:
    n = len(needle)
    return [i for i in range(start, len(haystack) - n + 1) if haystack[i:i + n] == needle]


def reference_resolution(resolved: list[str], b: dict):
    """Locate the developer's resolution in the merged file.

    The context before and the context after must each be found exactly once
    (as whole runs of lines); what lies between them is the resolution.
    Returns (lines, None) or (None, reject_reason).
    """
    if b["before"]:
        pos = occurrences(resolved, b["before"])
        if len(pos) != 1:
            return None, "context_before_missing" if not pos else "context_before_ambiguous"
        res_start = pos[0] + len(b["before"])
    elif b["at_file_start"]:
        res_start = 0
    else:
        return None, "no_context_before"  # touches the previous conflict

    if b["after"]:
        pos = occurrences(resolved, b["after"], res_start)
        if len(pos) != 1:
            return None, "context_after_missing" if not pos else "context_after_ambiguous"
        res_end = pos[0]
    elif b["at_file_end"]:
        res_end = len(resolved)
    else:
        return None, "no_context_after"  # touches the next conflict
    return resolved[res_start:res_end], None


# --------------------------------------------------------------------------
# Filters (step 6)
# --------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"\w+|[^\w\s]|\n|[ \t]{2,}")


def make_token_counter(tokenizer_name: str | None):
    """Exact count with a Hugging Face tokenizer, or a rough regex estimate."""
    if tokenizer_name:
        try:
            from transformers import AutoTokenizer
        except ImportError:
            sys.exit("--tokenizer needs the `transformers` package (pip install transformers)")
        tok = AutoTokenizer.from_pretrained(tokenizer_name)
        return (lambda s: len(tok.encode(s, add_special_tokens=False))), tokenizer_name
    return (lambda s: len(_TOKEN_RE.findall(s))), "approx_regex"


def filter_reason(b: dict, resolution: list[str], n_tokens: int) -> str | None:
    sides = {"left": b["left"], "base": b["base"], "right": b["right"], "resolution": resolution}
    for name, lines in sides.items():
        if len(lines) > MAX_LINES:
            return f"{name}_over_{MAX_LINES}_lines"
    if any(RE_START.match(l) or RE_END.match(l) for l in resolution):
        return "markers_left_in_resolution"
    # "New code was written": resolution longer (in characters) than the three
    # sides together.
    size = lambda lines: sum(len(l) for l in lines)
    if size(resolution) > size(b["left"]) + size(b["base"]) + size(b["right"]):
        return "resolution_longer_than_sides"
    if n_tokens > MAX_TOKENS:
        return f"over_{MAX_TOKENS}_tokens"
    return None


def resolution_kind(b: dict, resolution: list[str] | None) -> str | None:
    """How the developer resolved the block: one side kept as is, both sides
    one after the other, or something else (compared ignoring edge spaces)."""
    if resolution is None:
        return None
    norm = lambda lines: [l.strip() for l in lines]
    res, left, right, base = norm(resolution), norm(b["left"]), norm(b["right"]), norm(b["base"])
    if res == left:
        return "left"
    if res == right:
        return "right"
    if res == base:
        return "base"
    if res in (left + right, right + left):
        return "both"
    return "other"


def file_type(path: str) -> str:
    p = Path(path)
    parts = {s.lower() for s in p.parts[:-1]}
    name = p.name.lower()
    if parts & {"test", "tests", "testing"} or name.startswith("test_") \
            or name.endswith("_test.py") or name == "conftest.py":
        return "tests"
    if name in {"setup.py", "conf.py", "noxfile.py", "_version.py", "__version__.py", "version.py"}:
        return "metadata"
    return "production"


# --------------------------------------------------------------------------
# Repository access (steps 1 to 3)
# --------------------------------------------------------------------------

PR_REFSPEC = "+refs/pull/*/head:refs/remotes/origin/pr/*"


def prepare_repo(spec: str, workdir: Path, fetch_prs: bool):
    """Return (path, name, url). URLs are cloned bare into `workdir`."""
    is_local = Path(spec).is_dir()
    if is_local:
        path = Path(spec).resolve()
        proc = git(path, "remote", "get-url", "origin", ok=None)
        url = text(proc.stdout) if proc.returncode == 0 else None
    else:
        url = spec
    # "owner/project" from the URL, else the directory name.
    m = re.search(r"([^/:]+/[^/]+?)(?:\.git)?/?$", url or "")
    name = m.group(1) if m and ("://" in url or "@" in url) else Path(spec).resolve().name
    if not is_local:
        path = workdir / (name.replace("/", "__") + ".git")
        if not path.exists():
            workdir.mkdir(parents=True, exist_ok=True)
            git(None, "clone", "--bare", "--quiet", url, str(path))
    if fetch_prs or not is_local:
        # Pull-request heads, including those whose branch was deleted.
        # Best effort: the refs only exist on GitHub-like hosts.
        git(path, "fetch", "--quiet", "origin", PR_REFSPEC, ok=None)
    return path, name, url


def detect_license(repo: Path) -> str | None:
    """Heuristic guess from the licence file(s) at the root of HEAD.

    Returns an SPDX-like name, several joined by " OR " when the repository
    ships several licence files, "unknown" when a file exists but is not
    recognised, None when there is no licence file. Check it by hand.
    """
    root = git(repo, "ls-tree", "--name-only", "HEAD", ok=None).stdout.decode("utf-8", "replace")
    names = [n for n in root.splitlines() if re.match(r"(?i)(licen[sc]e|copying)", n)]
    found, seen_file = set(), False
    for fname in names:
        proc = git(repo, "cat-file", "blob", f"HEAD:{fname}", ok=None)
        if proc.returncode != 0:
            continue  # a directory, not a file
        seen_file = True
        t = " ".join(proc.stdout.decode("utf-8", "replace").lower().split())
        if "apache license" in t and "version 2.0" in t:
            found.add("Apache-2.0")
        if "permission is hereby granted, free of charge" in t:
            found.add("MIT")
        if "redistribution and use in source and binary forms" in t:
            found.add("BSD-3-Clause" if "neither the name" in t else "BSD-2-Clause")
        if "gnu lesser general public license" in t:
            found.add("LGPL")
        elif "gnu affero general public license" in t:
            found.add("AGPL")
        elif "gnu general public license" in t:
            found.add("GPL")
        if "mozilla public license" in t:
            found.add("MPL-2.0")
    if found:
        return " OR ".join(sorted(found))
    return "unknown" if seen_file else None


def list_merges(repo: Path, head_only: bool, since: str | None, max_merges: int | None):
    """Commits with exactly two parents, newest first."""
    fmt = "%H%x1f%P%x1f%an%x1f%cI%x1f%s%x1e"
    args = ["log", "--merges", "--max-parents=2", f"--format={fmt}"]
    if since:
        args.append(f"--since={since}")
    if max_merges:
        args.append(f"-n{max_merges}")
    args.append("HEAD" if head_only else "--all")
    out = git(repo, *args).stdout.decode("utf-8", "replace")
    for rec in out.split("\x1e"):
        rec = rec.strip("\n")
        if rec:
            sha, parents, author, date, subject = rec.split("\x1f")
            yield {"sha": sha, "parents": parents.split(), "author": author,
                   "date": date, "subject": subject}


def list_octopus(repo: Path, head_only: bool) -> list[str]:
    out = git(repo, "rev-list", "--min-parents=3", "HEAD" if head_only else "--all").stdout
    return out.decode().split()


def replay_merge(repo: Path, left: str, right: str):
    """Re-merge two commits in diff3 style, without touching any working tree.

    Returns ("clean", None, []), ("conflict", tree_oid, conflicted_paths)
    or ("error", message, []).
    """
    proc = git(repo, "-c", "merge.conflictStyle=diff3", "merge-tree", "--write-tree",
               "--name-only", "--no-messages", "-z", left, right, ok=None)
    if proc.returncode == 0:
        return "clean", None, []
    if proc.returncode == 1:
        parts = proc.stdout.split(b"\0")
        files = [p.decode("utf-8", "surrogateescape") for p in parts[1:] if p]
        return "conflict", parts[0].decode(), files
    return "error", text(proc.stderr) or f"merge-tree exit {proc.returncode}", []


def read_blob(repo: Path, rev: str, path: str) -> str | None:
    """File content at `rev:path` as text, or None if absent / not UTF-8."""
    proc = git(repo, "cat-file", "blob", f"{rev}:{path}", ok=None)
    if proc.returncode != 0:
        return None
    try:
        return proc.stdout.decode("utf-8")
    except UnicodeDecodeError:
        return None


# --------------------------------------------------------------------------
# `mine`: history -> dataset
# --------------------------------------------------------------------------

def mine_repo(repo: Path, name: str, url: str | None, license_: str | None, args,
              count_tokens, counter_name, seen: set, out_merges, out_conflicts, stats: Counter):
    n_pending = n_located = 0
    started = time.monotonic()
    stats["stopped_by"] = "history_exhausted"
    web = url[:-4] if url and url.endswith(".git") else url
    web = web if web and web.startswith("https://github.com/") else None

    for sha in list_octopus(repo, args.head_only):
        write(out_merges, {"repo": name, "merge_sha": sha, "status": "skipped",
                           "reason": "more_than_two_parents"})
        stats["merges_skipped_octopus"] += 1

    for m in list_merges(repo, args.head_only, args.since, args.max_merges):
        left, right = m["parents"]
        status, tree, files = replay_merge(repo, left, right)
        rec = {"repo": name, "merge_sha": m["sha"], "parent_left": left, "parent_right": right,
               "author": m["author"], "date": m["date"], "message": m["subject"],
               "status": status, "reason": None}
        stats["merges_examined"] += 1
        if status == "error":
            rec["reason"] = tree
            stats["merges_replay_failed"] += 1
        if status != "conflict":
            if status != "clean" or not args.skip_clean_merges:
                write(out_merges, rec)
            if args.max_seconds and time.monotonic() - started > args.max_seconds:
                stats["stopped_by"] = "time_budget"
                break
            continue

        py_files = [f for f in files if f.endswith(".py")]
        bases = git(repo, "merge-base", "--all", left, right, ok=None).stdout.decode().split()
        changed = git(repo, "diff", "--name-only", "-z", left, m["sha"], ok=None).stdout
        on_default = git(repo, "merge-base", "--is-ancestor", m["sha"], "HEAD", ok=None).returncode == 0
        rec.update(merge_bases=bases, on_default_branch=on_default,
                   conflicted_files=files, py_conflicted_files=py_files,
                   files_changed=[p.decode("utf-8", "replace") for p in changed.split(b"\0") if p],
                   n_blocks=0, n_pending=0)
        if not py_files:
            rec["status"] = "conflict_no_python"
        else:
            stats["merges_with_python_conflict"] += 1

        for path in py_files:
            conflicted = read_blob(repo, tree, path)
            if conflicted is None:
                stats["files_unreadable"] += 1
                continue
            lines = split_lines(conflicted)
            try:
                blocks = cut_blocks(lines, parse_conflicts(lines))
            except ValueError as exc:
                rec["reason"] = f"{path}: {exc}"
                stats["files_malformed"] += 1
                continue
            merged = read_blob(repo, m["sha"], path)
            resolved = split_lines(merged) if merged is not None else None

            for idx, b in enumerate(blocks):
                snippet = build_snippet(b)
                prompt = build_prompt(snippet)
                n_tokens = count_tokens(prompt)
                if resolved is None:
                    resolution, reason = None, "file_missing_in_merge_commit"
                else:
                    resolution, reason = reference_resolution(resolved, b)
                if reason is None:
                    reason = filter_reason(b, resolution, n_tokens)
                if reason is None:
                    key = hashlib.sha1(
                        (snippet + "\0" + "\n".join(resolution)).encode("utf-8", "surrogatepass")
                    ).hexdigest()
                    if key in seen:
                        reason = "duplicate"
                    seen.add(key)

                write(out_conflicts, {
                    "id": f"{name}:{m['sha'][:12]}:{path}:{idx}",
                    "source": args.source,
                    "repo": name,
                    "repo_url": url,
                    "license": license_,
                    "file": path,
                    "file_type": file_type(path),
                    "merge_sha": m["sha"],
                    "merge_url": f"{web}/commit/{m['sha']}" if web else None,
                    "on_default_branch": on_default,
                    "merge_date": m["date"],
                    "parent_left": left,
                    "parent_right": right,
                    "merge_bases": bases,
                    "block_index": idx,
                    "start_line": b["start"] + 1,
                    "context_before": "\n".join(b["before"]),
                    "left": "\n".join(b["left"]),
                    "base": "\n".join(b["base"]),
                    "right": "\n".join(b["right"]),
                    "context_after": "\n".join(b["after"]),
                    "snippet": snippet,
                    "prompt": prompt,
                    "resolution": None if resolution is None else "\n".join(resolution),
                    "resolution_kind": resolution_kind(b, resolution),
                    "n_tokens": n_tokens,
                    "token_counter": counter_name,
                    "status": "rejected" if reason else "pending",
                    "reject_reason": reason,
                    "partition": None,
                    "functional_validation": None,
                })
                rec["n_blocks"] += 1
                stats["blocks"] += 1
                if resolution is not None:
                    n_located += 1
                if reason:
                    stats[f"rejected:{reason}"] += 1
                else:
                    rec["n_pending"] += 1
                    n_pending += 1
                    stats["blocks_pending"] += 1

        write(out_merges, rec)
        if args.max_blocks_per_repo and n_pending >= args.max_blocks_per_repo:
            stats["stopped_by"] = "max_blocks_per_repo"
            break
        if args.max_located_per_repo and n_located >= args.max_located_per_repo:
            stats["stopped_by"] = "max_located_per_repo"
            break
        if args.max_seconds and time.monotonic() - started > args.max_seconds:
            stats["stopped_by"] = "time_budget"
            break
    else:
        if args.max_merges and stats["merges_examined"] >= args.max_merges:
            stats["stopped_by"] = "max_merges"
    return n_pending


def write(handle, record: dict):
    handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    handle.flush()


def cmd_mine(args):
    check_git_version()
    specs = list(args.repos)
    if args.repos_file:
        specs += [l.strip() for l in Path(args.repos_file).read_text().splitlines()
                  if l.strip() and not l.startswith("#")]
    if not specs:
        sys.exit("no repository given")
    count_tokens, counter_name = make_token_counter(args.tokenizer)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    seen, stats = set(), Counter()

    with open(out / "repos.jsonl", "w", encoding="utf-8") as f_repos, \
            open(out / "merges.jsonl", "w", encoding="utf-8") as f_merges, \
            open(out / "conflicts.jsonl", "w", encoding="utf-8") as f_conf:
        for spec in specs:
            rec = {"repo": spec, "url": None, "language": "Python", "license": None,
                   "analyzed_version": None, "source": args.source, "error": None,
                   "collected_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
            try:
                path, name, url = prepare_repo(spec, Path(args.workdir), args.fetch_prs)
                rec.update(repo=name, url=url, license=detect_license(path),
                           analyzed_version=text(git(path, "rev-parse", "HEAD").stdout))
                head_date = text(git(path, "log", "-1", "--format=%cI", "HEAD").stdout)
                repo_stats = Counter()
                rec["n_pending"] = mine_repo(path, name, url, rec["license"], args, count_tokens,
                                             counter_name, seen, f_merges, f_conf, repo_stats)
                rec.update(head_date=head_date, stopped_by=repo_stats.pop("stopped_by"),
                           stats=dict(repo_stats))
                stats.update(repo_stats)
                print(f"[ok] {name}: {rec['n_pending']} usable block(s)", file=sys.stderr)
            except GitError as exc:
                rec["error"] = str(exc)
                stats["repos_failed"] += 1
                print(f"[error] {spec}: {exc}", file=sys.stderr)
            write(f_repos, rec)

    print(f"\nOutput in {out}/ (token counter: {counter_name})", file=sys.stderr)
    for key in sorted(stats):
        print(f"  {key:45s} {stats[key]}", file=sys.stderr)


# --------------------------------------------------------------------------
# `current`: conflicted merge in progress -> model inputs
# --------------------------------------------------------------------------

def cmd_current(args):
    check_git_version()
    repo = Path(args.repo)
    count_tokens, counter_name = make_token_counter(args.tokenizer)
    unmerged = git(repo, "diff", "--name-only", "--diff-filter=U", "-z").stdout.split(b"\0")
    paths = [p.decode("utf-8", "surrogateescape") for p in unmerged if p]
    out = open(args.output, "w", encoding="utf-8") if args.output else sys.stdout
    n = 0
    for path in paths:
        if not path.endswith(".py"):
            continue
        # Rebuild the conflict from the index (1 = base, 2 = ours/left,
        # 3 = theirs/right): always diff3, and the working tree is not touched.
        stages = {s: git(repo, "cat-file", "blob", f":{s}:{path}", ok=None) for s in (1, 2, 3)}
        if stages[2].returncode != 0 or stages[3].returncode != 0:
            print(f"[skip] {path}: deleted on one side", file=sys.stderr)
            continue
        with tempfile.TemporaryDirectory() as tmp:
            names = {}
            for s, label in ((1, "base"), (2, "left"), (3, "right")):
                names[s] = str(Path(tmp) / label)
                data = stages[s].stdout if stages[s].returncode == 0 else b""
                Path(names[s]).write_bytes(data)
            proc = git(None, "merge-file", "-p", "--diff3", "-L", "left", "-L", "base",
                       "-L", "right", names[2], names[1], names[3], ok=None)
        if not 0 <= proc.returncode < 128:
            print(f"[skip] {path}: git merge-file failed", file=sys.stderr)
            continue
        try:
            lines = split_lines(proc.stdout.decode("utf-8"))
            blocks = cut_blocks(lines, parse_conflicts(lines))
        except (UnicodeDecodeError, ValueError) as exc:
            print(f"[skip] {path}: {exc}", file=sys.stderr)
            continue
        for idx, b in enumerate(blocks):
            snippet = build_snippet(b)
            prompt = build_prompt(snippet)
            write(out, {
                "id": f"{path}:{idx}", "file": path, "file_type": file_type(path),
                "block_index": idx, "start_line": b["start"] + 1,
                "context_before": "\n".join(b["before"]), "left": "\n".join(b["left"]),
                "base": "\n".join(b["base"]), "right": "\n".join(b["right"]),
                "context_after": "\n".join(b["after"]), "snippet": snippet, "prompt": prompt,
                "n_tokens": count_tokens(prompt), "token_counter": counter_name,
            })
            n += 1
    print(f"{n} conflict block(s) in {len(paths)} unmerged file(s)", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("mine", help="build the dataset from repository history")
    p.add_argument("repos", nargs="*", help="repository URLs or local paths")
    p.add_argument("--repos-file", help="text file with one URL or path per line")
    p.add_argument("--out", default="dataset", help="output directory (default: dataset)")
    p.add_argument("--workdir", default="repos", help="where URLs are cloned (default: repos)")
    p.add_argument("--source", default="B", choices=list("ABCD"),
                   help="dataset source: A Merge-Bench, B public mined, C client, D fictitious")
    p.add_argument("--max-merges", type=int, help="newest merges examined per repository")
    p.add_argument("--max-blocks-per-repo", type=int, help="stop a repository after the merge that reaches this many usable blocks")
    p.add_argument("--max-located-per-repo", type=int,
                   help="stop a repository after the merge that reaches this many blocks whose "
                        "reference resolution was found (whatever the size filters say)")
    p.add_argument("--since", help="only merges after this date, e.g. 2026-01-01")
    p.add_argument("--max-seconds", type=int, help="time budget per repository, in seconds")
    p.add_argument("--skip-clean-merges", action="store_true",
                   help="do not write merges that replay without conflict to merges.jsonl")
    p.add_argument("--head-only", action="store_true",
                   help="only merges reachable from HEAD (default: all branches and PR refs)")
    p.add_argument("--fetch-prs", action="store_true",
                   help="also fetch pull-request refs into a local repository")
    p.add_argument("--tokenizer", help="Hugging Face tokenizer for exact token counts")
    p.set_defaults(func=cmd_mine)

    p = sub.add_parser("current", help="extract the conflicts of the merge in progress")
    p.add_argument("--repo", default=".", help="repository with a conflicted merge (default: .)")
    p.add_argument("-o", "--output", help="JSONL file (default: standard output)")
    p.add_argument("--tokenizer", help="Hugging Face tokenizer for exact token counts")
    p.set_defaults(func=cmd_current)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
