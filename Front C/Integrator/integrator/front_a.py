"""Route A: list who is affected by the uncommitted changes, with Front A (impact-l2).

Front A compares the last commit (HEAD) with the files saved on disk, finds each changed
function and every call to it, and checks the arguments against the new signature. With AI on,
it also asks the model whether the behaviour change can affect each caller.
"""
from pathlib import Path

from .paths import FRONT_A, use


class ImpactError(RuntimeError):
    pass


def run(root: Path, *, scope=None, ai: bool = False, model: str | None = None) -> dict:
    use(FRONT_A)
    from impact import InputError, analyze
    try:
        return analyze(repo=str(root), scope=scope, ai=ai, model=model)
    except InputError as e:
        raise ImpactError(str(e)) from e


def format_text(result: dict, details: bool = False) -> str:
    use(FRONT_A)
    from analyze_impact import format_report      # Front A's own report
    return format_report(result, details)
