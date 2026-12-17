"""The few Git questions Front C asks. Read-only: nothing here changes the repository."""
import os
import re
import subprocess
import tempfile
from pathlib import Path

CONFLICT_START = re.compile(r"^<{7}( |$)", re.MULTILINE)


class GitError(RuntimeError):
    pass


def git(cwd: Path, *args: str, ok=(0,)) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    for var in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(var, None)
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0")
    try:
        r = subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=cwd, env=env,
                           capture_output=True, timeout=90, check=False)
    except FileNotFoundError as e:
        raise GitError("Git not found. Install Git (https://git-scm.com).") from e
    if r.returncode not in ok:
        raise GitError("git " + " ".join(args[:2]) + ": " + r.stderr.decode("utf-8", "replace").strip())
    return r


def _names(raw: bytes) -> list[str]:
    return sorted({os.fsdecode(n) for n in raw.split(b"\0") if n})


def repo_root(path) -> Path:
    p = Path(path).expanduser().resolve()
    if not p.is_dir():
        raise GitError(f"Not a folder: {p}")
    r = git(p, "rev-parse", "--show-toplevel", ok=(0, 128))
    if r.returncode:
        raise GitError(f"Not inside a Git repository: {p}")
    return Path(os.fsdecode(r.stdout.strip())).resolve()


def has_head(root: Path) -> bool:
    return git(root, "rev-parse", "--verify", "-q", "HEAD", ok=(0, 1)).returncode == 0


def unmerged_files(root: Path) -> list[str]:
    """Files Git still marks as conflicted (a merge, rebase or cherry-pick in progress)."""
    return _names(git(root, "diff", "--name-only", "-z", "--diff-filter=U").stdout)


def changed_files(root: Path) -> list[str]:
    """Tracked files whose saved content differs from the last commit (staged or not)."""
    return _names(git(root, "diff", "--name-only", "-z", "HEAD", "--").stdout)


def has_markers(root: Path, name: str) -> bool:
    try:
        return bool(CONFLICT_START.search((root / name).read_text(encoding="utf-8", errors="replace")))
    except OSError:
        return False


def stage(root: Path, name: str, n: int) -> str | None:
    """A version Git keeps for a conflicted file: 1 = common ancestor, 2 = ours, 3 = theirs."""
    r = git(root, "show", f":{n}:{name}", ok=(0, 128))
    return r.stdout.decode("utf-8", "surrogateescape") if r.returncode == 0 else None


def diff3(base: str, left: str, right: str) -> str:
    """Merge the three versions in memory, conflicts written in diff3 form (with the base).

    Markers are exactly those of Front B's dataset: <<<<<<< left / ||||||| base / ======= / >>>>>>> right.
    """
    with tempfile.TemporaryDirectory() as tmp:
        files = []
        for label, text in (("left", left), ("base", base), ("right", right)):
            f = Path(tmp) / label
            f.write_bytes(text.replace("\r\n", "\n").encode("utf-8", "surrogateescape"))
            files.append(str(f))
        # Exit code = number of conflicts (capped at 127); negative only on errors.
        r = git(Path(tmp), "merge-file", "-p", "--diff3", "-L", "left", "-L", "base", "-L", "right",
                *files, ok=tuple(range(128)))
    return r.stdout.decode("utf-8", "surrogateescape")
