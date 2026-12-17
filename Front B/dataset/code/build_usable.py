#!/usr/bin/env python3
"""build_usable.py - turn mined shards into the evaluation dataset (usable blocks only).

Replaces consolidate.py now that no model is trained: there is no partition,
no 512-token or 20-line limit, and the per-repository cap is optional.

A block is kept when:
  * its repository's licence is permissive (every licence file found is MIT,
    BSD-2-Clause, BSD-3-Clause or Apache-2.0; same rule as consolidate.py)
  * the developer's resolution was located in the merge commit
  * that resolution has no conflict markers and is not broken Python
    (invalid while the left or right side would have parsed)
  * it contains no credential (token, private key...)
  * it is not an exact duplicate (same snippet and resolution) of a block
    already kept, across all repositories

  python build_usable.py --shards shards --out ..            # writes blocks_*.jsonl, repos.csv, index.csv
  python build_usable.py --shards pilot_shards --out pilot --cap 200
"""
from __future__ import annotations

import argparse
import ast
import csv
import hashlib
import json
import re
import textwrap
import warnings
from collections import Counter, defaultdict
from pathlib import Path

PERMISSIVE = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0"}
SHARD_BYTES = 20_000_000          # well under GitHub's 50 MB warning
RE_MARKER = re.compile(r"^(<{7}|>{7})( |$)")

# Fields kept in the dataset. The code fields are stored as lists of lines: a
# joined string cannot tell "no line" from "one empty line". snippet and prompt
# are left out; MergeSolver/data.py rebuilds the snippet from these lists; prompts are in MergeSolver/prompt.yaml.
FIELDS =["id", "repo", "repo_url", "license", "file", "file_type", "merge_sha", "merge_url",
          "on_default_branch", "merge_date", "parent_left", "parent_right", "merge_bases",
          "block_index", "start_line", "context_before", "left", "base", "right", "context_after",
          "resolution", "resolution_kind", "n_tokens", "token_counter"]
CODE_FIELDS = ("context_before", "left", "base", "right", "context_after", "resolution")

SECRETS = {k: re.compile(v) for k, v in {
    "huggingface": r"\bhf_[A-Za-z0-9]{30,}\b",
    "github": r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})\b",
    "openai_openrouter": r"\bsk-(or-v1-|proj-)?[A-Za-z0-9_-]{32,}\b",
    "anthropic": r"\bsk-ant-[A-Za-z0-9_-]{20,}\b",
    "aws": r"\b(AKIA|ASIA)[0-9A-Z]{16}\b",
    "google": r"\bAIza[0-9A-Za-z_-]{35}\b",
    "slack": r"\bxox[abposr]-[0-9A-Za-z-]{10,}\b",
    "slack_webhook": r"hooks\.slack\.com/services/T[0-9A-Z]+/B[0-9A-Z]+/[0-9A-Za-z]+",
    "stripe": r"\b[rs]k_live_[0-9A-Za-z]{20,}\b",
    "private_key": r"-----BEGIN (RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY",
    "npm": r"\bnpm_[A-Za-z0-9]{36}\b",
    "pypi": r"\bpypi-AgEIcHlwaS5vcmc[A-Za-z0-9_-]{50,}",
    "sendgrid": r"\bSG\.[A-Za-z0-9_-]{22}\.[A-Za-z0-9_-]{43}\b",
    "discord": r"\b[MN][A-Za-z\d]{23}\.[\w-]{6}\.[\w-]{27}\b",
    "telegram": r"\b\d{8,10}:AA[0-9A-Za-z_-]{33}\b",
    "azure": r"AccountKey=[A-Za-z0-9+/=]{60,}",
    "jwt": r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b",
}.items()}


def lines_of(s: str | None) -> list[str]:
    return s.split("\n") if s else []


def licence_ok(lic: str | None) -> bool:
    return bool(lic) and all(part in PERMISSIVE for part in lic.split(" OR "))


def _parses(lines: list[str]) -> bool:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(textwrap.dedent("\n".join(lines)))
        return True
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False


def reference_broken(r: dict) -> bool:
    """Resolution is not valid Python although the left or right side would be."""
    before, after = lines_of(r["context_before"]), lines_of(r["context_after"])
    if _parses(before + lines_of(r["resolution"]) + after):
        return False
    return _parses(before + lines_of(r["left"]) + after) or _parses(before + lines_of(r["right"]) + after)


def secret_in(r: dict) -> str | None:
    text = "\n".join(r.get(f) or "" for f in CODE_FIELDS)
    return next((name for name, rx in SECRETS.items() if rx.search(text)), None)


def snippet_key(r: dict) -> str:
    return hashlib.sha1((r["snippet"] + "\0" + r["resolution"]).encode("utf-8", "surrogatepass")).hexdigest()


def as_line_lists(r: dict) -> dict:
    """Code fields as lists of lines, the context and sides taken from the snippet (exact)."""
    lines = r["snippet"].split("\n")
    i0 = lines.index("<<<<<<< left")
    ib = lines.index("||||||| base", i0 + 1)
    isep = lines.index("=======", ib + 1)
    iend = lines.index(">>>>>>> right", isep + 1)
    out = {k: r.get(k) for k in FIELDS}
    out.update(context_before=lines[:i0], left=lines[i0 + 1:ib], base=lines[ib + 1:isep],
               right=lines[isep + 1:iend], context_after=lines[iend + 1:],
               resolution=lines_of(r["resolution"]))
    return out


def why_unusable(r: dict, seen: set) -> str | None:
    if not licence_ok(r.get("license")):
        return "licence_not_permissive"
    if r.get("resolution") is None:
        return r.get("reject_reason") or "no_resolution"
    if any(RE_MARKER.match(l) for l in lines_of(r["resolution"])):
        return "markers_left_in_resolution"
    if reference_broken(r):
        return "reference_not_valid_python"
    if secret_in(r):
        return "contains_credential"
    key = snippet_key(r)
    if key in seen:
        return "duplicate"
    seen.add(key)
    return None


def read_jsonl(path: Path):
    if path.exists():
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shards", required=True, help="directory written by mine_many.py")
    ap.add_argument("--out", required=True, help="where to write blocks_*.jsonl, repos.csv, index.csv")
    ap.add_argument("--cap", type=int, default=0,
                    help="keep at most this many usable blocks per repository, most recent first (0 = all)")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    seen, reasons = set(), Counter()
    repos, kept = {}, defaultdict(list)
    for shard in sorted(p for p in Path(args.shards).iterdir() if (p / "DONE").exists()):
        info = next(read_jsonl(shard / "repos.jsonl"), None)
        if not info or info.get("error"):
            continue
        name = info["repo"]
        repos[name] = {"info": info, "extracted": 0, "reasons": Counter(), "capped": 0}
        for r in read_jsonl(shard / "conflicts.jsonl"):          # newest merges first
            repos[name]["extracted"] += 1
            reason = why_unusable(r, seen)
            if reason is None and args.cap and len(kept[name]) >= args.cap:
                reason = "over_cap"
            if reason:
                reasons[reason] += 1
                repos[name]["reasons"][reason] += 1
                continue
            kept[name].append(as_line_lists(r))

    # shards of about SHARD_BYTES, a repository never split across two files
    for old in out.glob("blocks_*.jsonl"):
        old.unlink()
    shard_of, index_rows = {}, []
    n_file, size, handle = 0, SHARD_BYTES, None
    for name in sorted(kept, key=str.lower):
        lines = [json.dumps(r, ensure_ascii=False) for r in kept[name]]
        n = sum(len(l.encode("utf-8")) + 1 for l in lines)
        if handle is None or (size and size + n > SHARD_BYTES):
            if handle:
                handle.close()
            n_file += 1
            fname = f"blocks_{n_file:02d}.jsonl"
            handle, size, line_no = open(out / fname, "w", encoding="utf-8", newline="\n"), 0, 0
        shard_of[name] = fname
        for r, l in zip(kept[name], lines):
            handle.write(l + "\n")
            line_no += 1
            index_rows.append([r["id"], name, fname, line_no, r["resolution_kind"], r["file_type"],
                               r["on_default_branch"], r["merge_date"], r["n_tokens"]])
        size += n
    if handle:
        handle.close()

    with open(out / "index.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["id", "repo", "file", "line", "resolution_kind", "file_type",
                    "on_default_branch", "merge_date", "n_tokens"])
        w.writerows(index_rows)

    kinds = ("left", "right", "both", "base", "other")
    with open(out / "repos.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["repo", "url", "license", "blocks", "on_default_branch", *[f"kind_{k}" for k in kinds],
                    "file", "blocks_extracted", "merges_examined", "stopped_by", "analyzed_version",
                    "collected_at"])
        for name in sorted(repos, key=str.lower):
            info, rs = repos[name]["info"], kept.get(name, [])
            kc = Counter(r["resolution_kind"] for r in rs)
            w.writerow([name, info.get("url"), info.get("license"), len(rs),
                        sum(bool(r["on_default_branch"]) for r in rs), *[kc[k] for k in kinds],
                        shard_of.get(name, ""), repos[name]["extracted"],
                        (info.get("stats") or {}).get("merges_examined"), info.get("stopped_by"),
                        info.get("analyzed_version"), info.get("collected_at")])

    total = sum(len(v) for v in kept.values())
    print(f"{total} usable blocks from {sum(1 for v in kept.values() if v)} repositories "
          f"({sum(r['extracted'] for r in repos.values())} extracted) -> {out}")
    for reason, n in reasons.most_common():
        print(f"  dropped {reason:32s} {n}")


if __name__ == "__main__":
    main()
