"""Where the other fronts live, and how to import them."""
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]          # PAi-26/
FRONT_A = REPO_ROOT / "Front A" / "ImpactAnalyzer"
FRONT_B = REPO_ROOT / "Front B" / "MergeSolver"
FRONT_C = REPO_ROOT / "Front C"


def use(folder: Path) -> None:
    """Make a front's code importable (its folder goes on the import path once)."""
    if not folder.is_dir():
        raise RuntimeError(f"Folder not found: {folder}. Is the whole PAi-26 repository checked out?")
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
