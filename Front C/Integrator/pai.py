#!/usr/bin/env python3
"""PAi-26 integration: give it a Git repository, it picks the right front and reports.

    python pai.py <repository>            decide automatically
    python pai.py <repository> --apply    also write the merge resolutions into the files

Merge conflicts in progress -> Front B proposes resolutions.
Otherwise, uncommitted changes -> Front A lists the affected callers.
"""
import argparse
import json
import sys
from pathlib import Path

from integrator import front_a, front_b, git, settings
from integrator.paths import FRONT_C
from integrator.router import Route, decide

DEFAULT_CACHE = FRONT_C / "Integrator" / "runs" / "api_cache.jsonl"


def arguments(argv):
    p = argparse.ArgumentParser(
        description="Route a Git repository to Front B (merge conflicts) or Front A (impact analysis).",
        allow_abbrev=False)
    p.add_argument("repo", nargs="?", default=".", help="Path to the Git repository (default: current folder).")
    p.add_argument("--mode", choices=("auto", "merge", "impact"), default="auto",
                   help="auto (default): decide from the repository state. merge / impact: force a front.")
    p.add_argument("--apply", action="store_true",
                   help="Merge route: write the resolutions into the conflicted files (never staged).")
    p.add_argument("--no-ai", action="store_true",
                   help="Send nothing to OpenRouter: word-merge only (B), static analysis only (A).")
    p.add_argument("--model", metavar="ID", help="OpenRouter model for this run (otherwise OPENROUTER_MODEL).")
    p.add_argument("--scope", nargs="+", metavar="PATH",
                   help="Impact route: only these folders/files, relative to the repository root.")
    p.add_argument("--details", action="store_true", help="Impact route: also list calls with no known target.")
    p.add_argument("--json", action="store_true", help="Structured output instead of text.")
    p.add_argument("--cache", metavar="FILE", default=str(DEFAULT_CACHE),
                   help="Merge route: file keeping the model's answers, so a rerun costs nothing.")
    a = p.parse_args(argv)
    if a.no_ai and a.model:
        p.error("--model and --no-ai cannot be used together.")
    return a


def route_for(root: Path, mode: str) -> Route:
    route = decide(root)
    if mode == "merge" and route.kind != "merge":
        raise git.GitError(f"--mode merge, but the repository has no conflict to resolve ({route.reason}).")
    if mode == "impact" and route.front != "A":
        raise git.GitError(f"--mode impact, but the impact analysis cannot run now ({route.reason}).")
    return route


def main(argv=None) -> int:
    a = arguments(argv)
    try:
        root = git.repo_root(a.repo)
        route = route_for(root, a.mode)
        use_ai = bool(route.front) and not a.no_ai
        conf = settings.load(a.model)
        if use_ai:
            conf.check()                      # stop before any work if the key or model is missing
        header = {"repository": str(root), "front": route.front or None, "route": route.kind,
                  "reason": route.reason, "files": route.files,
                  "ai": {"on": use_ai, "model": conf.model if use_ai else None}}
        if route.kind == "merge":
            model = front_b.make_model(conf, Path(a.cache) if a.cache else None) if use_ai else None
            results = front_b.run(root, route.files, model=model, apply=a.apply)
            body, text = front_b.to_dict(results), front_b.format_text(results, a.apply)
            failed = False
        elif route.kind == "impact":
            result = front_a.run(root, scope=a.scope, ai=use_ai, model=conf.model if use_ai else None)
            body, text = result, front_a.format_text(result, a.details)
            failed = result.get("ia", {}).get("estado") == "erro"
        else:
            body, text, failed = None, "", False
    except (git.GitError, settings.SettingsError, front_a.ImpactError, RuntimeError, OSError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps({**header, "result": body}, ensure_ascii=False, indent=2))
    else:
        front = {"A": "Front A · impact analysis", "B": "Front B · merge conflict resolution"}
        print(f"Repository: {root}")
        print(f"Route: {front.get(route.front, 'nothing to do')} — {route.reason}")
        if route.front:
            print("AI: " + (f"on, model {conf.model} via OpenRouter" if use_ai else "off (nothing sent)"))
        if route.kind == "staged_needed":
            print("Files: " + ", ".join(route.files))
        if text:
            print(text)
    return 1 if failed else 0


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
