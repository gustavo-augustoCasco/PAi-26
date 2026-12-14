#!/usr/bin/env python3
"""consolidate.py - merge the per-repository shards into one documented dataset.

Module 2 of the specification (structuring and quality control), for source B:

  * keeps only repositories whose detected licence is permissive
  * removes exact duplicates across repositories
  * enforces the cap of usable blocks per repository
  * partitions by repository (never by block): 10 % of repositories -> validation
  * writes the dataset, the full list of blocks with reject reasons, the
    repository and merge tables, the outcome of every candidate, and a manifest

  python consolidate.py --shards shards --candidates candidates.txt --out dataset_B
"""
from __future__ import annotations

import argparse
import csv
import ast
import gzip
import hashlib
import json
import re
import subprocess
import textwrap
import warnings
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

PERMISSIVE = {"MIT", "BSD-2-Clause", "BSD-3-Clause", "Apache-2.0"}
TOKEN_RE = re.compile(r"\w+|[^\w\s]|\n|[ \t]{2,}")

# Rules actually coded in the authors' Merge-Bench-Builder (read on 22/11/2026):
# 5 context lines in the snippet, whole snippet <= 20 lines, prompt <= 512
# tokens, resolved snippet at most 2 lines longer than the conflict snippet.
MB_CONTEXT, MB_MAX_LINES, MB_MAX_TOKENS = 5, 20, 512
MB_PROMPT = (
    "You are a semantic merge conflict resolution expert. Below is a snippet of code "
    "with surrounding context that includes a merge conflict.\n"
    "Return the entire snippet (including full context) in markdown code syntax as provided, "
    "make sure you do not modify the context at all and preserve the spacing as is.\n"
    "Think in terms of intent and semantics that both sides of the merge are trying to achieve.\n"
    "If you are not sure on how to resolve the conflict or if the intent is ambiguous, "
    "please return the same snippet with the conflict.\n"
    "Here is the code snippet:\n"
)


def lines_of(s: str) -> list[str]:
    return s.split("\n") if s else []


def builder_rules_ok(r: dict) -> bool | None:
    """Would the block pass the Merge-Bench-Builder filters (5-line context)?"""
    if r["resolution"] is None:
        return None
    before = lines_of(r["context_before"])[-MB_CONTEXT:]
    after = lines_of(r["context_after"])[:MB_CONTEXT]
    conflict = (before + ["<<<<<<< left"] + lines_of(r["left"]) + ["||||||| base"]
                + lines_of(r["base"]) + ["======="] + lines_of(r["right"]) + [">>>>>>> right"] + after)
    resolved = before + lines_of(r["resolution"]) + after
    n_tok = len(TOKEN_RE.findall(MB_PROMPT + "```\n" + "\n".join(conflict) + "\n```"))
    return (len(conflict) <= MB_MAX_LINES and n_tok <= MB_MAX_TOKENS
            and len(resolved) <= len(conflict) + 2)


def _parses(lines: list[str]) -> bool:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ast.parse(textwrap.dedent("\n".join(lines)))
        return True
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False


def reference_broken(r: dict) -> bool:
    """The developer's resolution is not valid Python although the fragment is
    valid with the left or the right side: a bad label (unfinished merge)."""
    before, after = lines_of(r["context_before"]), lines_of(r["context_after"])
    if _parses(before + lines_of(r["resolution"]) + after):
        return False
    return _parses(before + lines_of(r["left"]) + after) or _parses(before + lines_of(r["right"]) + after)


def licence_ok(lic: str | None) -> bool:
    return bool(lic) and all(part in PERMISSIVE for part in lic.split(" OR "))


def read_jsonl(path: Path):
    if path.exists():
        with open(path, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--shards", default="shards")
    ap.add_argument("--candidates", required=True)
    ap.add_argument("--out", default="dataset_B")
    ap.add_argument("--cap", type=int, default=30, help="usable blocks kept per repository")
    ap.add_argument("--val-fraction", type=float, default=0.10)
    ap.add_argument("--max-tokens", type=int, default=512,
                    help="prompt token limit; blocks rejected at extraction only for being over "
                         "512 tokens are taken back when they fit under this limit")
    args = ap.parse_args()

    shards, out = Path(args.shards), Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    log = {}
    for e in read_jsonl(shards / "_log.jsonl"):
        log[e["candidate"]] = e  # last entry wins (re-runs)
    candidates = [l.strip() for l in Path(args.candidates).read_text().splitlines()
                  if l.strip() and not l.startswith("#")]

    # ---- repositories ------------------------------------------------------
    repos = {}
    for cand in candidates:
        e = log.get(cand)
        if not e or e["outcome"] != "mined":
            continue
        shard = shards / cand.replace("/", "__")
        rec = next(read_jsonl(shard / "repos.jsonl"), None)
        if rec is None:
            continue
        rec["candidate"] = cand
        rec["pr_refs_fetched"] = e.get("pr_refs_fetched")
        rec["accepted"] = licence_ok(rec.get("license"))
        rec["reject_reason"] = None if rec["accepted"] else "licence_not_permissive_or_not_recognised"
        repos[cand] = rec

    # partition by repository, deterministic: order by sha1 of the name
    accepted = sorted((c for c, r in repos.items() if r["accepted"]),
                      key=lambda c: hashlib.sha1(c.lower().encode()).hexdigest())
    n_val = round(len(accepted) * args.val_fraction)
    for i, c in enumerate(accepted):
        repos[c]["partition"] = "validation" if i < n_val else "train"

    # ---- blocks --------------------------------------------------------------
    seen, kept_per_repo, stats = set(), Counter(), Counter()
    dropped_bad_reference = Counter()
    reasons = Counter()
    kinds, by_part, by_type = Counter(), Counter(), Counter()
    on_default, by_year, same_conflict = Counter(), Counter(), Counter()
    n_builder_ok = n_within_512 = 0
    merges_with_kept = defaultdict(int)

    with gzip.open(out / "dataset_B.jsonl.gz", "wt", encoding="utf-8") as f_ds, \
            gzip.open(out / "blocks_all.jsonl.gz", "wt", encoding="utf-8") as f_all, \
            gzip.open(out / "merges.jsonl.gz", "wt", encoding="utf-8") as f_merges:
        def process(cand, repo, r):
            nonlocal n_builder_ok, n_within_512
            r["license"] = repo["license"]
            r["analyzed_version"] = repo["analyzed_version"]
            r["collected_at"] = repo["collected_at"]
            r["builder_rules_ok"] = builder_rules_ok(r)
            stats["blocks_extracted"] += 1
            if r["status"] == "pending":
                key = hashlib.sha1((r["snippet"] + "\0" + r["resolution"])
                                   .encode("utf-8", "surrogatepass")).hexdigest()
                if not repo["accepted"]:
                    r.update(status="rejected", reject_reason="repo_licence_not_accepted")
                elif key in seen:
                    r.update(status="rejected", reject_reason="duplicate_across_repos")
                elif kept_per_repo[cand] >= args.cap:
                    r.update(status="rejected", reject_reason="over_repo_cap")
                elif reference_broken(r):
                    # Decided on 22/11/2026. Applied after the cap and counted in
                    # it, so that removing these blocks changes nothing else.
                    r.update(status="rejected", reject_reason="reference_not_valid_python")
                    seen.add(key)
                    kept_per_repo[cand] += 1
                    dropped_bad_reference[cand] += 1
                else:
                    seen.add(key)
                    kept_per_repo[cand] += 1
                    r["partition"] = repo["partition"]
            if r["status"] == "pending":
                f_ds.write(json.dumps(r, ensure_ascii=False) + "\n")
                kinds[r["resolution_kind"]] += 1
                by_part[r["partition"]] += 1
                by_type[r["file_type"]] += 1
                n_builder_ok += bool(r["builder_rules_ok"])
                n_within_512 += r["within_512_tokens"]
                merges_with_kept[r["merge_sha"]] += 1
                on_default[r["on_default_branch"]] += 1
                by_year[r["merge_date"][:4]] += 1
                same_conflict[(r["left"], r["base"], r["right"], r["resolution"])] += 1
            else:
                reasons[r["reject_reason"]] += 1
            # snippet and prompt can be rebuilt from the other fields
            # (build_snippet / build_prompt in extract_conflicts.py)
            slim = {k: v for k, v in r.items() if k not in ("snippet", "prompt")}
            f_all.write(json.dumps(slim, ensure_ascii=False) + "\n")
        recovered_by_repo = {}
        for cand in candidates:  # candidate order = collection order
            if cand not in repos:
                continue
            repo = repos[cand]
            shard = shards / cand.replace("/", "__")
            # Blocks rejected at extraction only for being over 512 tokens (the token
            # check is the last per-block filter, so they passed all the others) are
            # taken back when they fit under --max-tokens. They are processed after the
            # <= 512 blocks of all repositories, so that the cap and the duplicate
            # check keep exactly the blocks of the 512 dataset first: the 512 dataset
            # is a subset of every larger one, with the same partition.
            first, recovered = [], []
            for r in read_jsonl(shard / "conflicts.jsonl"):
                r["within_512_tokens"] = r["n_tokens"] <= 512
                if r.get("reject_reason") == "over_512_tokens":
                    if r["n_tokens"] <= args.max_tokens:
                        r.update(status="pending", reject_reason=None)
                        recovered.append(r)
                        continue
                    r["reject_reason"] = f"over_{args.max_tokens}_tokens"
                first.append(r)
            recovered_by_repo[cand] = recovered
            for r in first:
                process(cand, repos[cand], r)
        # Then the blocks taken back by --max-tokens, one pass per token tier
        # (<= 1024, <= 2048, then the rest), so that each smaller dataset is also
        # a subset of every larger one.
        tiers = sorted({t for t in (1024, 2048) if t < args.max_tokens} | {args.max_tokens})
        lower = 512
        for tier in tiers:
            for cand in candidates:
                for r in recovered_by_repo.get(cand, []):
                    if lower < r["n_tokens"] <= tier:
                        process(cand, repos[cand], r)
            lower = tier
        for cand in candidates:
            if cand not in repos:
                continue
            repo = repos[cand]
            shard = shards / cand.replace("/", "__")
            if repo["accepted"]:
                # only merges with a Python conflict; the long file lists are dropped
                for m in read_jsonl(shard / "merges.jsonl"):
                    if m.get("status") != "conflict":
                        continue
                    m.pop("files_changed", None)
                    m.pop("conflicted_files", None)
                    m["n_in_dataset"] = merges_with_kept.get(m["merge_sha"], 0)
                    f_merges.write(json.dumps(m, ensure_ascii=False) + "\n")
            repo["n_in_dataset"] = kept_per_repo[cand] - dropped_bad_reference[cand]

    # ---- tables ----------------------------------------------------------------
    with open(out / "repos.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["repo", "url", "licence_detected", "accepted", "reject_reason", "partition",
                    "analyzed_version", "head_date", "collected_at", "pr_refs_fetched",
                    "merges_examined", "merges_with_python_conflict", "blocks_extracted",
                    "blocks_usable_before_cap", "blocks_in_dataset", "stopped_by"])
        for cand in candidates:
            r = repos.get(cand)
            if not r:
                continue
            s = r.get("stats", {})
            w.writerow([r["repo"], r["url"], r["license"], r["accepted"], r["reject_reason"],
                        r.get("partition"), r["analyzed_version"], r.get("head_date"),
                        r["collected_at"], r["pr_refs_fetched"], s.get("merges_examined", 0),
                        s.get("merges_with_python_conflict", 0), s.get("blocks", 0),
                        r.get("n_pending", 0), r["n_in_dataset"], r.get("stopped_by")])

    outcome = Counter()
    with open(out / "candidates_outcome.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["candidate", "url", "outcome", "detail", "licence_detected", "blocks_in_dataset"])
        for cand in candidates:
            e = log.get(cand)
            r = repos.get(cand)
            if e is None:
                o, detail = "not_processed", "run stopped before this repository"
            elif e["outcome"] != "mined":
                o, detail = e["outcome"], e.get("detail")
            elif not r["accepted"]:
                o, detail = "rejected_licence", f"detected: {r['license']}"
            elif r["n_in_dataset"] == 0:
                o, detail = "no_usable_block", e.get("detail")
            else:
                o, detail = "in_dataset", e.get("detail")
            outcome[o] += 1
            w.writerow([cand, f"https://github.com/{cand}", o, detail,
                        r["license"] if r else None, r["n_in_dataset"] if r else 0])

    git_version = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout.strip()
    in_ds = [c for c in accepted if repos[c]["n_in_dataset"]]
    dates = sorted(r["collected_at"] for r in repos.values())
    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "collection_window_utc": [dates[0], dates[-1]] if dates else None,
        "git_version": git_version,
        "source": "B",
        "cap_per_repo": args.cap,
        "max_prompt_tokens": args.max_tokens,
        "token_counter": "approx_regex (see extract_conflicts.py)",
        "blocks_in_dataset_within_512_tokens": n_within_512,
        "candidates": len(candidates),
        "candidate_outcomes": dict(outcome),
        "repos_mined": len(repos),
        "repos_accepted_licence": len(accepted),
        "repos_in_dataset": len(in_ds),
        "repos_by_partition": dict(Counter(repos[c]["partition"] for c in in_ds)),
        "licences_in_dataset": dict(Counter(repos[c]["license"] for c in in_ds)),
        "blocks_extracted": stats["blocks_extracted"],
        "blocks_in_dataset": sum(by_part.values()),
        "blocks_by_partition": dict(by_part),
        "blocks_by_resolution_kind": dict(kinds),
        "blocks_by_file_type": dict(by_type),
        "blocks_in_dataset_also_ok_with_builder_rules": n_builder_ok,
        "blocks_from_merges_on_default_branch": on_default[True],
        "blocks_from_merges_on_other_refs": on_default[False],
        "blocks_by_merge_year": dict(sorted(by_year.items())),
        "blocks_same_conflict_other_context": sum(v - 1 for v in same_conflict.values() if v > 1),
        "reject_reasons": dict(reasons.most_common()),
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
