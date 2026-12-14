#!/usr/bin/env python3
"""mine_many.py - run extract_conflicts.py over a list of GitHub repositories.

For each candidate "owner/name": clone (bare), fetch pull-request heads,
mine the conflicts into its own shard directory, then delete the clone.
Repositories are processed in parallel; a finished shard is never redone,
so the script can be stopped and restarted.

  python mine_many.py candidates.txt --exclude-csv repos_reaper_Python_0_1000.csv \
         --shards shards --jobs 5

Every candidate ends up in <shards>/_log.jsonl with what happened to it.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
PR_REFSPEC = "+refs/pull/*/head:refs/remotes/origin/pr/*"
log_lock = threading.Lock()


def remove_tree(path: Path) -> None:
    """Delete a directory, including Git's read-only pack files (plain rmtree fails on them on Windows)."""
    def make_writable_and_retry(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)
    if path.exists():
        shutil.rmtree(path, onexc=make_writable_and_retry)


def run(cmd, timeout):
    """Return (ok, seconds, last line of stderr)."""
    t0 = time.monotonic()
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout)
        err = p.stderr.decode("utf-8", "replace").strip().splitlines()
        return p.returncode == 0, round(time.monotonic() - t0, 1), err[-1] if err else ""
    except subprocess.TimeoutExpired:
        return False, round(time.monotonic() - t0, 1), f"timeout after {timeout}s"


def process(full_name: str, args) -> dict:
    slug = full_name.replace("/", "__")
    shard = Path(args.shards) / slug
    clone = Path(args.workdir) / (slug + ".git")
    url = f"https://github.com/{full_name}.git"
    entry = {"candidate": full_name, "url": url, "outcome": None, "detail": None}

    if (shard / "DONE").exists():
        entry["outcome"] = "already_done"
        return entry
    remove_tree(shard)
    remove_tree(clone)
    try:
        ok, entry["clone_s"], err = run(["git", "clone", "--bare", "--quiet", url, str(clone)],
                                        args.clone_timeout)
        if not ok:
            entry.update(outcome="clone_failed", detail=err)
            return entry
        if not args.no_prs:
            ok, entry["pr_fetch_s"], err = run(
                ["git", "-C", str(clone), "fetch", "--quiet", "origin", PR_REFSPEC], args.pr_timeout)
            entry["pr_refs_fetched"] = ok
            if not ok:
                entry["detail"] = f"PR refs not fetched: {err}"
        cmd = [sys.executable, str(HERE / "extract_conflicts.py"), "mine", str(clone),
               "--out", str(shard), "--source", "B", "--skip-clean-merges",
               "--max-merges", str(args.max_merges),
               "--max-blocks-per-repo", str(args.max_blocks_per_repo),
               "--max-located-per-repo", str(args.max_located_per_repo),
               "--max-seconds", str(args.mine_seconds)]
        ok, entry["mine_s"], err = run(cmd, args.mine_seconds + 300)
        if not ok:
            entry.update(outcome="mining_failed", detail=err)
            return entry
        repo = json.loads((shard / "repos.jsonl").read_text().splitlines()[0])
        entry.update(outcome="mined", n_pending=repo.get("n_pending"), license=repo.get("license"),
                     stopped_by=repo.get("stopped_by"))
        (shard / "DONE").write_text("ok\n")
        return entry
    finally:
        remove_tree(clone)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("candidates", help="text file, one owner/name per line")
    ap.add_argument("--exclude-csv", help="CSV with a 'repository' column of repos to exclude "
                                          "(Merge-Bench candidate list)")
    ap.add_argument("--shards", default="shards")
    ap.add_argument("--workdir", default="clones")
    ap.add_argument("--jobs", type=int, default=5)
    ap.add_argument("--max-merges", type=int, default=4000)
    ap.add_argument("--max-blocks-per-repo", type=int, default=50)
    ap.add_argument("--max-located-per-repo", type=int, default=0,
                    help="stop a repository once this many blocks have a located resolution (0 = no limit)")
    ap.add_argument("--clone-timeout", type=int, default=300)
    ap.add_argument("--pr-timeout", type=int, default=180)
    ap.add_argument("--mine-seconds", type=int, default=300)
    ap.add_argument("--no-prs", action="store_true")
    ap.add_argument("--stop-file", default="STOP", help="create this file to stop cleanly")
    args = ap.parse_args()

    names = [l.strip() for l in Path(args.candidates).read_text().splitlines()
             if l.strip() and not l.startswith("#")]
    names = list(dict.fromkeys(names))
    excl_full, excl_proj = set(), set()
    if args.exclude_csv:
        with open(args.exclude_csv, newline="") as f:
            for row in csv.DictReader(f):
                full = row["repository"].strip().lower()
                excl_full.add(full)
                excl_proj.add(full.split("/")[-1])

    Path(args.shards).mkdir(parents=True, exist_ok=True)
    Path(args.workdir).mkdir(parents=True, exist_ok=True)
    log_path = Path(args.shards) / "_log.jsonl"

    def log(entry):
        with log_lock, open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        print(f"[{entry['outcome']}] {entry['candidate']} "
              f"{entry.get('n_pending', '')} {entry.get('detail') or ''}", flush=True)

    todo = []
    for n in names:
        low = n.lower()
        if low in excl_full:
            log({"candidate": n, "outcome": "excluded_merge_bench_candidate",
                 "detail": "same owner/name as a Merge-Bench Python candidate"})
        elif low.split("/")[-1] in excl_proj:
            log({"candidate": n, "outcome": "excluded_merge_bench_candidate",
                 "detail": "same project name as a Merge-Bench Python candidate"})
        else:
            todo.append(n)

    def guarded(n):
        if Path(args.stop_file).exists():
            return
        try:
            entry = process(n, args)
        except Exception as exc:  # keep the pool alive
            entry = {"candidate": n, "outcome": "error", "detail": repr(exc)}
        if entry["outcome"] != "already_done":
            log(entry)

    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        list(pool.map(guarded, todo))
    print("finished", flush=True)


if __name__ == "__main__":
    main()
