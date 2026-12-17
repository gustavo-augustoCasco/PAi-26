"""Read-only inputs. Both modes provide the analyzer with the same data structure."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable


class ErroEntrada(ValueError):
    """The analyzer cannot compare the inputs reliably."""


def relativo(nome: str) -> str:
    p = PurePosixPath(nome)
    win = PureWindowsPath(nome)
    if not nome or "\x00" in nome or p.is_absolute() or win.anchor or ".." in p.parts or ".." in win.parts:
        raise ErroEntrada(f"Path outside the project root: {nome!r}.")
    return str(p)


def dentro(nome: str | None, escopo: tuple[str, ...]) -> bool:
    return bool(nome) and any(
        item == "." or nome == item or nome.startswith(item + "/") for item in escopo
    )


def pasta(valor, rotulo):
    p = Path(valor).expanduser().resolve()
    if not p.is_dir():
        raise ErroEntrada(f"{rotulo} is not an accessible directory: {p}")
    return p


def local(raiz: Path, nome: str) -> Path:
    arquivo = raiz / relativo(nome)
    if arquivo.resolve() != arquivo:
        raise ErroEntrada(f"Skipped symbolic link: {nome}.")
    return arquivo


@dataclass
class Entrada:
    origem: str
    modo: str
    escopo: tuple[str, ...]
    diff: bytes
    arquivos: list[str]
    ler_antes: Callable[[str], bytes]
    ler_depois: Callable[[str], bytes]
    avisos: list[str]


def _git(p: Path, *args: str) -> bytes:
    env = os.environ.copy()
    for chave in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(chave, None)
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    try:
        r = subprocess.run(
            ["git", "-c", "core.quotepath=false", "-c", "core.fsmonitor=false", *args],
            cwd=p, env=env, capture_output=True, timeout=90, check=False,
        )
    except FileNotFoundError as e:
        raise ErroEntrada("Git was not found. Install Git or use exported snapshots.") from e
    except subprocess.TimeoutExpired as e:
        raise ErroEntrada("Git exceeded the 90-second timeout.") from e
    if r.returncode and args == ("rev-parse", "--is-inside-work-tree"):
        raise ErroEntrada("Could not open this directory as a Git working tree.")
    if r.returncode:
        raise ErroEntrada("Git: " + r.stderr.decode("utf-8", "replace").strip())
    return r.stdout


def _arquivos(raiz: Path):
    def falha(exc):
        raise exc

    for pasta_atual, pastas, nomes in os.walk(raiz, onerror=falha):
        pastas[:] = [n for n in pastas if n not in {".git", "__pycache__", ".venv", "venv"}]
        for nome in nomes:
            if nome.endswith(".py"):
                yield (Path(pasta_atual) / nome).relative_to(raiz).as_posix()


def abrir(*, repo=None, antes=None, depois=None, diff=None, escopo=None) -> Entrada:
    fornecidos = (antes, depois, diff)
    if (repo is not None and any(x is not None for x in fornecidos)) or (
        repo is None and any(x is None for x in fornecidos)
    ):
        raise ErroEntrada("Choose --repo or the combination of --before, --after, and --diff.")
    if isinstance(escopo, (str, Path)):
        escopo = [escopo]
    filtros = tuple(dict.fromkeys(relativo(str(x).replace("\\", "/")) for x in escopo or ["."]))
    avisos = []
    base = None
    if repo is not None:
        p = pasta(repo, "The repository")
        if _git(p, "rev-parse", "--is-inside-work-tree").strip() != b"true":
            raise ErroEntrada("Provide a working directory in a local Git repository.")
        raiz = Path(os.fsdecode(_git(p, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()
        try:
            head = _git(raiz, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
        except ErroEntrada as e:
            raise ErroEntrada("The repository needs an initial commit (HEAD).") from e
        if _git(raiz, "ls-files", "-u", "-z"):
            raise ErroEntrada("Resolve the outstanding Git index conflicts before comparing versions.")
        # Pin HEAD so the diff and the source reader use the same revision.
        patch = _git(raiz, "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                     "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", head, "--")
        caminhos = (os.fsdecode(n) for n in _git(raiz, "ls-files", "--cached", "-z").split(b"\0") if n)
        origem = f"{raiz.name} · HEAD {head[:12]} → saved files"
        modo = "git"

        def ler_antes(nome):
            return _git(raiz, "show", f"{head}:{relativo(nome)}")

    else:
        base = pasta(antes, "The before snapshot")
        raiz = pasta(depois, "The after snapshot")
        if base == raiz:
            raise ErroEntrada("The two directories must represent different versions.")
        arquivo_diff = Path(diff).expanduser()
        if not arquivo_diff.is_file():
            raise ErroEntrada(f"Missing or invalid diff file: {arquivo_diff}")
        patch = arquivo_diff.read_bytes()
        caminhos = _arquivos(raiz)
        origem = raiz.parent.name if base.parent == raiz.parent else f"{base.name} → {raiz.name}"
        modo = "snapshots"

        def ler_antes(nome):
            return local(base, nome).read_bytes()

    for item in filtros:
        if local(raiz, item).exists():
            continue
        # A removed file may exist only in the before snapshot.
        existia = (local(base, item).exists() if base is not None else
                   bool(_git(raiz, "ls-tree", "-z", head, "--", ":(literal)" + item)))
        if not existia:
            raise ErroEntrada(f"Scope path does not exist: {item}")
    arquivos = []
    for nome in caminhos:
        if not nome.endswith(".py") or not dentro(nome, filtros):
            continue
        try:
            if local(raiz, nome).is_file():
                arquivos.append(nome)
        except ErroEntrada as e:
            avisos.append(str(e))

    def ler_depois(nome):
        return local(raiz, nome).read_bytes()

    return Entrada(origem, modo, filtros, patch, sorted(set(arquivos)), ler_antes, ler_depois, avisos)
