"""Front C: one command that routes a Git repository to Front A or Front B.

    merge conflicts in progress  -> Front B (MergeSolver) proposes resolutions
    uncommitted changes          -> Front A (ImpactAnalyzer) lists the affected callers
"""
from .router import Route, decide

__all__ = ["Route", "decide"]
