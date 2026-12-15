"""Evaluation: ask a model to resolve each conflict, classify its answer, report.

An OpenRouter model (api_model.py, settings in Front B/.env) or a reference
strategy without AI (baselines.py), on the blocks of Front B/dataset:

    python -m merge_resolver.evaluate --model api --sample 200 --cache runs/api_cache.jsonl --out runs/llm.json
    python -m merge_resolver.evaluate --model baseline:left --out runs/left.json

--prompt picks what the model reads (prompts.py). --word-merge first tries a
word-level merge without AI (wordmerge.py) and asks the model only when it fails;
each row then says which step solved the block (`solved_by`).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .data import ConflictDataset
from .prompts import PROMPTS, build_prompt, full_answer
from .scoring import classify, summarize
from .wordmerge import word_merge

TRIVIAL = ("left", "right")   # the developer kept one side as is
DEFAULT_DATA = Path(__file__).resolve().parents[2] / "dataset" / "blocks_*.jsonl"   # Front B/dataset


def word_merge_answer(ex) -> str | None:
    """The block merged word by word, as an answer in a code block, or None."""
    merged = word_merge(ex.base, ex.left, ex.right)
    if merged is None:
        return None
    return "```python\n" + "\n".join(ex.before + merged + ex.after) + "\n```"


def evaluate(model, examples, *, batch_size: int = 4, max_new_tokens: int = 2048,
             lam: float = 2.0, progress: bool = False, prompt: str = "baseline",
             use_word_merge: bool = False, prompt_lam: float | None = None) -> tuple[dict, list[dict]]:
    """Run the model greedily on `examples`.

    `model` only needs a generate(prompts, num_samples, max_new_tokens, temperature) method
    returning, per prompt, a list of answers with a .text (see api_model.APIResolver).
    Returns (report, rows): the report has the metrics overall, for trivial and
    non-trivial conflicts, and per source; rows has one line per conflict.
    progress=True prints "done/total" as it goes (useful for slow API models).
    """
    rows = []
    rebuild = not getattr(model, "full_snippet", False)   # the baselines answer whole snippets

    def add(ex, text, solved_by, usage=None):
        scored = full_answer(text, ex, prompt) if solved_by == "model" and rebuild else text
        outcome = classify(scored, ex)      # the row keeps the model's own answer (text)
        rows.append({
            "id": ex.id, "repo": ex.repo, "source": ex.source,
            "resolution_kind": ex.resolution_kind, "category": outcome.category,
            "solved_by": solved_by,
            "one_block": outcome.checks.one_block, "context_ok": outcome.checks.context_ok,
            "syntax_ok": outcome.checks.syntax_ok, "response": text, "usage": usage or {},
        })

    to_model = []
    for ex in examples:
        answer = word_merge_answer(ex) if use_word_merge else None
        if answer is None:
            to_model.append(ex)
        else:
            add(ex, answer, "word_merge")
    for start in range(0, len(to_model), batch_size):
        batch = to_model[start:start + batch_size]
        if progress and (start // batch_size) % max(1, len(to_model) // (100 * batch_size)) == 0:
            print(f"\r{start}/{len(to_model)} conflicts sent to the model", end="", flush=True)
        answers = model.generate([build_prompt(ex, prompt, prompt_lam) for ex in batch], num_samples=1,
                                 max_new_tokens=max_new_tokens, temperature=0.0)
        for ex, answer in zip(batch, answers):
            add(ex, answer[0].text, "model", getattr(answer[0], "usage", None))
    order = {ex.id: i for i, ex in enumerate(examples)}
    rows.sort(key=lambda r: order[r["id"]])
    if progress:
        print(f"\r{len(to_model)}/{len(to_model)} conflicts sent to the model")

    def cats(keep):
        return [r["category"] for r in rows if keep(r)]

    report = {
        "overall": summarize(cats(lambda r: True), lam),
        "trivial": summarize(cats(lambda r: r["resolution_kind"] in TRIVIAL), lam),
        "non_trivial": summarize(cats(lambda r: r["resolution_kind"] not in TRIVIAL), lam),
        "by_source": {s: summarize(cats(lambda r, s=s: r["source"] == s), lam)
                      for s in sorted({r["source"] for r in rows})},
        "by_repo": {p: summarize(cats(lambda r, p=p: r["repo"] == p), lam)
                    for p in sorted({r["repo"] for r in rows}, key=str.lower)},
        "by_solver": {s: summarize(cats(lambda r, s=s: r["solved_by"] == s), lam)
                      for s in sorted({r["solved_by"] for r in rows})},
        "usage": {k: sum(r["usage"].get(k, 0) for r in rows)
                  for k in ("prompt_tokens", "completion_tokens", "cost")},
    }
    return report, rows


def write_results_csv(path: Path, model_name: str, rows: list[dict]) -> None:
    """One line per block: model, block, repository, category. Easy to load in pandas or
    xarray and to concatenate across models for model x repository comparisons."""
    import csv
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["model", "id", "repo", "resolution_kind", "solved_by", "category"])
        for r in rows:
            w.writerow([model_name, r["id"], r["repo"], r["resolution_kind"], r["solved_by"], r["category"]])


def load_model(args):
    """'api' (OPENROUTER_MODEL from Front B/.env), 'api:<model ID>' or 'baseline:<strategy>'."""
    if args.model.startswith("baseline:"):
        from .baselines import BaselineResolver
        return BaselineResolver(args.model.split(":", 1)[1])
    if args.model == "api" or args.model.startswith("api:"):
        from .api_model import APIResolver
        name = args.model.split(":", 1)[1] if ":" in args.model else None
        return APIResolver.from_env(name, args.api_base,
                                    requests_per_minute=args.requests_per_minute, cache=args.cache)
    raise SystemExit(f"unknown model {args.model!r}: use 'api', 'api:<model ID>' or 'baseline:<strategy>'")


def main():
    ap = argparse.ArgumentParser(description="Evaluate a model on merge-conflict blocks.")
    ap.add_argument("--model", default="api",
                    help="'api' (OpenRouter, model from Front B/.env), 'api:<model ID>' "
                         "or 'baseline:<left|right|both|base|abstain>'")
    ap.add_argument("--api-base", help="another OpenAI-compatible API instead of OpenRouter "
                                       "(its key in LLM_API_KEY)")
    ap.add_argument("--requests-per-minute", type=float, default=20)
    ap.add_argument("--cache", help="file where API answers are kept, to resume a run")
    ap.add_argument("--data", default=str(DEFAULT_DATA),
                    help="JSONL file(s), glob allowed (default: every shard of Front B/dataset)")
    ap.add_argument("--repos", help="only these repositories, comma-separated (e.g. scipy/scipy,httpie/cli)")
    ap.add_argument("--default-branch-only", action="store_true",
                    help="only blocks from merges on the default branch (most reliable resolutions)")
    ap.add_argument("--sample", type=int, help="evaluate a random subset of this size")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--max-new-tokens", type=int, default=2048)
    ap.add_argument("--prompt", choices=PROMPTS, default="baseline",
                    help="what the model reads (see prompts.py); default: the original instruction")
    ap.add_argument("--prompt-lambda", type=float,
                    help="v2/v2plus: state the scoring with this cost of a wrong answer, in clear "
                         "numbers (default: the original wording, 'twice as much')")
    ap.add_argument("--word-merge", action="store_true",
                    help="first try a word-level merge without AI; ask the model only when it fails")
    ap.add_argument("--lam", type=float, default=2.0, help="cost of a wrong resolution in the net score")
    ap.add_argument("--out", default="report.json")
    args = ap.parse_args()

    model = load_model(args)
    repos = {r.strip() for r in args.repos.split(",") if r.strip()} if args.repos else None
    data = ConflictDataset(args.data, default_branch_only=args.default_branch_only, repos=repos)
    print(f"{len(data)} usable blocks ({data.skipped} without a usable reference skipped)")
    examples = data.sample(args.sample, args.seed) if args.sample else data.examples
    try:
        report, rows = evaluate(model, examples, batch_size=args.batch_size,
                                max_new_tokens=args.max_new_tokens, lam=args.lam, progress=True,
                                prompt=args.prompt, use_word_merge=args.word_merge,
                                prompt_lam=args.prompt_lambda)
    except RuntimeError as exc:   # API problem: bad or expired key, no credits, unknown model...
        resume = " Answers already received are in the --cache file; run again to resume." if args.cache else ""
        raise SystemExit(f"\n{exc}{resume}") from None
    model_name = getattr(model, "model", None) or args.model   # the real model ID for 'api'
    report["meta"] = {"model": model_name, "prompt": args.prompt, "prompt_lambda": args.prompt_lambda,
                      "word_merge": args.word_merge,
                      "data": args.data, "repos": args.repos,
                      "default_branch_only": args.default_branch_only,
                      "blocks_usable": len(data), "blocks_evaluated": len(examples),
                      "sample_seed": args.seed if args.sample else None}

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    with open(out.with_suffix(".rows.jsonl"), "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    write_results_csv(out.with_suffix(".results.csv"), model_name, rows)
    o = report["overall"]
    fmt = lambda x: "n/a" if x is None else f"{x:.3f}"
    print(f"{model_name}: {o['n']} conflicts | correct {o['correct']:.1%} | abstained {o['abstained']:.1%} | "
          f"precision {fmt(o['precision'])} | net score {fmt(o['net_score'])}")


if __name__ == "__main__":
    main()
