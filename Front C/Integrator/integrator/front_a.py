"""Route A: list who is affected by the uncommitted changes, with Front A (ImpactAnalyzer).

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
    from impacto import ErroEntrada, analisar
    try:
        return analisar(repo=str(root), escopo=scope, ia=ai, modelo=model)
    except ErroEntrada as e:
        raise ImpactError(str(e)) from e


def format_text(result: dict, details: bool = False) -> str:
    use(FRONT_A)
    from analisar_impacto import formatar      # Front A's own report (in Portuguese)
    return formatar(result, details)
