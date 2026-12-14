"""Validation and test: generate one answer per conflict, classify it, report.

Used by train.py for validation during training, and from the command line
for the final test:

    python -m merge_resolver.evaluate --model dummy --checkpoint runs/debug/best.pt \
           --data "source_A/*.jsonl.gz" --out runs/debug/test_report.json

Without PyTorch: an OpenRouter model (api_model.py, settings in Front B/.env)
or a reference strategy (baselines.py):

    python -m merge_resolver.evaluate --model api \
           --data "dataset_B.part*.jsonl.gz" --partition validation --sample 50 --out runs/llm.json
    python -m merge_resolver.evaluate --model baseline:left \
           --data "dataset_B.part*.jsonl.gz" --partition validation --out runs/left.json

The test sets (sources A and C of the specification) must never be used to
choose settings or checkpoints: that is the validation partition's job.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from .data import ConflictDataset
from .scoring import classify, summarize

TRIVIAL = ("left", "right")   # the developer kept one side as is


def evaluate(model, examples, *, batch_size: int = 4, max_new_tokens: int = 2048,
             lam: float = 2.0, progress: bool = False) -> tuple[dict, list[dict]]:
    """Run the model greedily on `examples`.

    `model` only needs a generate() method (see model.ResolverModel).
    Returns (report, rows): the report has the metrics overall, for trivial and
    non-trivial conflicts, and per source; rows has one line per conflict.
    progress=True prints "done/total" as it goes (useful for slow API models).
    """
    rows = []
    for start in range(0, len(examples), batch_size):
        batch = examples[start:start + batch_size]
        if progress:
            print(f"\r{start}/{len(examples)} conflicts", end="", flush=True)
        answers = model.generate([ex.prompt for ex in batch], num_samples=1,
                                 max_new_tokens=max_new_tokens, temperature=0.0)
        for ex, answer in zip(batch, answers):
            outcome = classify(answer[0].text, ex)
            rows.append({
                "id": ex.id, "repo": ex.repo, "source": ex.source,
                "resolution_kind": ex.resolution_kind, "category": outcome.category,
                "one_block": outcome.checks.one_block, "context_ok": outcome.checks.context_ok,
                "syntax_ok": outcome.checks.syntax_ok, "response": answer[0].text,
            })
    if progress:
        print(f"\r{len(examples)}/{len(examples)} conflicts")

    def cats(keep):
        return [r["category"] for r in rows if keep(r)]

    report = {
        "overall": summarize(cats(lambda r: True), lam),
        "trivial": summarize(cats(lambda r: r["resolution_kind"] in TRIVIAL), lam),
        "non_trivial": summarize(cats(lambda r: r["resolution_kind"] not in TRIVIAL), lam),
        "by_source": {s: summarize(cats(lambda r, s=s: r["source"] == s), lam)
                      for s in sorted({r["source"] for r in rows})},
    }
    return report, rows


def load_model(args):
    """'api' (OPENROUTER_MODEL from Front B/.env), 'api:<model ID>', 'baseline:<strategy>',
    'dummy' or 'hf:<model name>'. Only the last two need PyTorch."""
    if args.model.startswith("baseline:"):
        from .baselines import BaselineResolver
        return BaselineResolver(args.model.split(":", 1)[1])
    if args.model == "api" or args.model.startswith("api:"):
        from .api_model import APIResolver
        name = args.model.split(":", 1)[1] if ":" in args.model else None
        return APIResolver.from_env(name, args.api_base,
                                    requests_per_minute=args.requests_per_minute, cache=args.cache)
    from .model import build_model
    model = build_model(args.model)
    if args.checkpoint:
        model.load(args.checkpoint)
    return model


def main():
    ap = argparse.ArgumentParser(description="Evaluate a model on a validation or test set.")
    ap.add_argument("--model", default="api",
                    help="'api' (OpenRouter, model from Front B/.env), 'api:<model ID>', "
                         "'baseline:<strategy>', 'dummy' or 'hf:<model name>'")
    ap.add_argument("--checkpoint", help="weights saved by train.py (omit to test the model as is)")
    ap.add_argument("--api-base", help="another OpenAI-compatible API instead of OpenRouter "
                                       "(its key in LLM_API_KEY)")
    ap.add_argument("--requests-per-minute", type=float, default=20)
    ap.add_argument("--cache", help="file where API answers are kept, to resume a run")
    ap.add_argument("--data", required=True, help="JSONL file(s), glob allowed")
    ap.add_argument("--partition", help="keep only this partition (e.g. validation)")
    ap.add_argument("--sample", type=int, help="evaluate a random subset of this size")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--batch-size", type=int, default=4)
    ap.add_argument("--max-new-tokens", type=int, default=2048)
    ap.add_argument("--lam", type=float, default=2.0, help="cost of a wrong resolution in the net score")
    ap.add_argument("--out", default="report.json")
    args = ap.parse_args()

    model = load_model(args)
    data = ConflictDataset(args.data, partition=args.partition)
    examples = data.sample(args.sample, args.seed) if args.sample else data.examples
    try:
        report, rows = evaluate(model, examples, batch_size=args.batch_size,
                                max_new_tokens=args.max_new_tokens, lam=args.lam, progress=True)
    except RuntimeError as exc:   # API problem: bad or expired key, no credits, unknown model...
        resume = " Answers already received are in the --cache file; run again to resume." if args.cache else ""
        raise SystemExit(f"\n{exc}{resume}") from None
    model_name = getattr(model, "model", None) or args.model   # the real model ID for 'api'
    report["meta"] = {"model": model_name, "data": args.data, "partition": args.partition,
                      "blocks_in_file": len(data), "blocks_evaluated": len(examples),
                      "sample_seed": args.seed if args.sample else None}

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))
    with open(out.with_suffix(".rows.jsonl"), "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    o = report["overall"]
    print(f"{model_name}: {o['n']} conflicts | correct {o['correct']:.1%} | abstained {o['abstained']:.1%} | "
          f"precision {o['precision']} | net score {o['net_score']}")


if __name__ == "__main__":
    main()
