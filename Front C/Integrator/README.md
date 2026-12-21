# Integrator: one command, two fronts

PAi 26 THALES · Frente C

`pai.py` takes a Git repository, decides from its state whether it needs **Front B** (merge conflicts to resolve) or **Front A** (uncommitted changes whose impact to check), runs that front's code, and prints the result. Settings (OpenRouter key and model) are shared and checked first: see [Front C/README.md](../README.md).

## Quick start

From this folder (`cd "Front C\Integrator"`):

```powershell
python pai.py "C:\path\to\repository"
```

The first lines say which route it took and why, and whether AI is used:

```
Repository: C:\...\my-project
Route: Front B · merge conflict resolution — merge conflicts in 1 file(s)
AI: on, model anthropic/claude-haiku-5.5 via OpenRouter
```

### A typical merge, start to finish

1. `git merge other-branch` stops on conflicts.
2. `python pai.py <repo>` shows a proposed resolution for each conflict. Nothing is written yet.
3. `python pai.py <repo> --apply` writes the resolutions into the files. They are **not staged**: Git still lists them as conflicted.
4. Review them (`git diff`), fix anything you disagree with, then `git add` them.
5. `python pai.py <repo>` again: now Front A lists every function that calls something the merge changed, and whether each call still fits.
6. `git commit` when you are happy.

## How the route is chosen

| Repository state | Route |
|---|---|
| Git lists conflicted files that still contain conflict markers (`<<<<<<<`) | **Front B** on those files |
| Conflicted files without markers (resolved but not `git add`-ed) | Stops and asks you to review and `git add` them |
| No conflicts, but tracked files differ from the last commit | **Front A** on the changes |
| Nothing changed | Nothing to do |

`--mode merge` or `--mode impact` forces a route; it refuses if the repository is not in that state. New files never added to Git are ignored, as in Front A.

## What each route does

**Front B (merge conflicts).** For each conflicted Python file, the three versions Git keeps (common ancestor, ours, theirs) are merged in memory in diff3 form, with up to 20 lines of context: the same form as Front B's dataset. Then, per conflict, the best setup from Front B's experiments:

1. **Sans IA, no AI** (Front B's `arch.SansIA`): both sides made the same change, or one side changed nothing. Free. With AI off, a conflict where each side changed different words is also combined word by word; with AI on, the model handles it, because it was right more often on these (Front B, stage 1).
2. Otherwise **the model, with prompt v2+**: it explains in one to three sentences what each side changed, then returns only the replacement lines, or `ABSTAIN` when unsure. In Front B's measurements v2+ had the best precision (about 70 % of its answers right, with every model tested).

An abstention, or an unreadable answer, leaves the conflict for you (in diff3 form, with the base). If all of a file's conflicts are resolved and the result is not valid Python, it warns you. Non-Python files and files deleted on one side are listed, not touched.

**Front A (impact analysis).** Runs Front A's `analyze` on the repository: last commit vs. files on disk. Each call to a changed function is labelled INCOMPATIBLE / COMPATIBLE / INCONCLUSIVE (the report is Front A's own; see [Front A/impact-l2/README.md](../../Front%20A/impact-l2/README.md)). With AI on, Front A's `--ai` review is added: the model's hypotheses on whether the *behaviour* change affects each caller.

## Options

| Option | What it does |
| --- | --- |
| `REPO` | Path to the repository, or any folder inside it (default: current folder) |
| `--mode auto\|merge\|impact` | `auto` (default) decides from the repository state |
| `--apply` | Merge route: write the resolutions into the files (never staged or committed) |
| `--no-ai` | Send nothing to OpenRouter: Sans IA only (B), static analysis only (A). No key needed |
| `--model <ID>` | OpenRouter model for this run, for both fronts (otherwise `OPENROUTER_MODEL`) |
| `--scope <paths>` | Impact route: only these folders/files, relative to the repository root |
| `--details` | Impact route: also list the calls with no known target |
| `--json` | Structured output: `front`, `route`, `reason`, `files`, `ai`, and the front's own `result` |
| `--cache <file>` | Merge route: keep the model's answers (default `runs/api_cache.jsonl`, never committed), so a rerun costs nothing |

Exit code: `0` done, `1` error (settings, Git, or the AI review failed), `2` wrong options.

**Cost**: one request per conflict that Sans IA cannot solve. A small conflict with Haiku 5.5 costs about $0.0003. The impact route's AI review is one request per run.

## Tests

```powershell
python -m unittest discover -s tests
```

or `python -m pytest`. 15 tests build temporary Git repositories (a merge stopped on a conflict, a changed function with a caller) and run the whole command on them. The model is simulated: they cost nothing. They are skipped if Git is not installed.

## Code layout

| Path | What it is |
|---|---|
| `pai.py` | The command: options, routing, settings check, output |
| `integrator/router.py` | Decides the route from the repository's Git state |
| `integrator/settings.py` | Reads `Front C/.env`, checks key and model before any work |
| `integrator/git.py` | Read-only Git questions; builds the diff3 view of a conflict in memory (`git merge-file`) |
| `integrator/front_b.py` | Merge route: cuts conflicts into Front B examples, Sans IA, model with v2+, rebuilds files |
| `integrator/front_a.py` | Impact route: calls Front A's `analyze` and its report formatter |
| `integrator/paths.py` | Where Front A and Front B are in the repository |
| `tests/` | End-to-end tests |

Front C imports the other fronts' code directly (`Front A/impact-l2`, `Front B/MergeSolver`), so it always uses their current version: keep the whole PAi-26 repository checked out. The model prompt (`v2plus`) is read from `Front B/MergeSolver/prompt.yaml`.
