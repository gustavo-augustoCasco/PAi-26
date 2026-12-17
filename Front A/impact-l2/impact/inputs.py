"""Read-only inputs. Both modes provide the analyzer with the same data structure."""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Callable


class InputError(ValueError):
    """The analyzer cannot compare the inputs reliably."""


def relative_path(name: str) -> str:
    p = PurePosixPath(name)
    win = PureWindowsPath(name)
    if not name or "\x00" in name or p.is_absolute() or win.anchor or ".." in p.parts or ".." in win.parts:
        raise InputError(f"Path outside the project root: {name!r}.")
    return str(p)


def in_scope(name: str | None, scope: tuple[str, ...]) -> bool:
    return bool(name) and any(
        item == "." or name == item or name.startswith(item + "/") for item in scope
    )


def require_directory(value, label):
    p = Path(value).expanduser().resolve()
    if not p.is_dir():
        raise InputError(f"{label} is not an accessible directory: {p}")
    return p


def local_path(root: Path, name: str) -> Path:
    file_path = root / relative_path(name)
    if file_path.resolve() != file_path:
        raise InputError(f"Skipped symbolic link: {name}.")
    return file_path


@dataclass
class AnalysisInput:
    source: str
    mode: str
    scope: tuple[str, ...]
    diff: bytes
    files: list[str]
    read_before: Callable[[str], bytes]
    read_after: Callable[[str], bytes]
    warnings: list[str]


def _git(p: Path, *args: str) -> bytes:
    env = os.environ.copy()
    for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        env.pop(key, None)
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_LAZY_FETCH="1", GIT_TERMINAL_PROMPT="0")
    try:
        r = subprocess.run(
            ["git", "-c", "core.quotepath=false", "-c", "core.fsmonitor=false", *args],
            cwd=p, env=env, capture_output=True, timeout=90, check=False,
        )
    except FileNotFoundError as e:
        raise InputError("Git was not found. Install Git or use exported snapshots.") from e
    except subprocess.TimeoutExpired as e:
        raise InputError("Git exceeded the 90-second timeout.") from e
    if r.returncode and args == ("rev-parse", "--is-inside-work-tree"):
        raise InputError("Could not open this directory as a Git working tree.")
    if r.returncode:
        raise InputError("Git: " + r.stderr.decode("utf-8", "replace").strip())
    return r.stdout


def _iter_python_files(root: Path):
    def raise_walk_error(exc):
        raise exc

    for directory, directories, names in os.walk(root, onerror=raise_walk_error):
        directories[:] = [n for n in directories if n not in {".git", "__pycache__", ".venv", "venv"}]
        for name in names:
            if name.endswith(".py"):
                yield (Path(directory) / name).relative_to(root).as_posix()


def load_input(*, repo=None, before=None, after=None, diff=None, scope=None) -> AnalysisInput:
    supplied = (before, after, diff)
    if (repo is not None and any(x is not None for x in supplied)) or (
        repo is None and any(x is None for x in supplied)
    ):
        raise InputError("Choose --repo or the combination of --before, --after, and --diff.")
    if isinstance(scope, (str, Path)):
        scope = [scope]
    filtros = tuple(dict.fromkeys(relative_path(str(x).replace("\\", "/")) for x in scope or ["."]))
    warnings = []
    base = None
    if repo is not None:
        p = require_directory(repo, "The repository")
        if _git(p, "rev-parse", "--is-inside-work-tree").strip() != b"true":
            raise InputError("Provide a working directory in a local Git repository.")
        root = Path(os.fsdecode(_git(p, "rev-parse", "--show-toplevel").rstrip(b"\r\n"))).resolve()
        try:
            head = _git(root, "rev-parse", "--verify", "HEAD").decode("ascii").strip()
        except InputError as e:
            raise InputError("The repository needs an initial commit (HEAD).") from e
        if _git(root, "ls-files", "-u", "-z"):
            raise InputError("Resolve the outstanding Git index conflicts before comparing versions.")
        # Pin HEAD so the diff and the source reader use the same revision.
        patch = _git(root, "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                     "--no-renames", "--src-prefix=a/", "--dst-prefix=b/", head, "--")
        paths = (os.fsdecode(n) for n in _git(root, "ls-files", "--cached", "-z").split(b"\0") if n)
        source = f"{root.name} · HEAD {head[:12]} → saved files"
        mode = "git"

        def read_before(name):
            return _git(root, "show", f"{head}:{relative_path(name)}")

    else:
        base = require_directory(before, "The before snapshot")
        root = require_directory(after, "The after snapshot")
        if base == root:
            raise InputError("The two directories must represent different versions.")
        diff_path = Path(diff).expanduser()
        if not diff_path.is_file():
            raise InputError(f"Missing or invalid diff file: {diff_path}")
        patch = diff_path.read_bytes()
        paths = _iter_python_files(root)
        source = root.parent.name if base.parent == root.parent else f"{base.name} → {root.name}"
        mode = "snapshots"

        def read_before(name):
            return local_path(base, name).read_bytes()

    for item in filtros:
        if local_path(root, item).exists():
            continue
        # A removed file may exist only in the before snapshot.
        existed = (local_path(base, item).exists() if base is not None else
                   bool(_git(root, "ls-tree", "-z", head, "--", ":(literal)" + item)))
        if not existed:
            raise InputError(f"Scope path does not exist: {item}")
    files = []
    for name in paths:
        if not name.endswith(".py") or not in_scope(name, filtros):
            continue
        try:
            if local_path(root, name).is_file():
                files.append(name)
        except InputError as e:
            warnings.append(str(e))

    def read_after(name):
        return local_path(root, name).read_bytes()

    return AnalysisInput(source, mode, filtros, patch, sorted(set(files)), read_before, read_after, warnings)
