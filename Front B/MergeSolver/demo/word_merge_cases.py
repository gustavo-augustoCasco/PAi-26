"""Write demo/openmdao/word_merge_cases.md: every block of OpenMDAO/OpenMDAO the
word-level merge (no AI) got wrong, and 5 it got right, with a comment on each.

    python demo/word_merge_cases.py          (from Front B/MergeSolver)
"""
from __future__ import annotations

import difflib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from merge_resolver.data import ConflictDataset              # noqa: E402
from merge_resolver.evaluate import word_merge_answer        # noqa: E402
from merge_resolver.scoring import CORRECT, classify         # noqa: E402
from merge_resolver.wordmerge import word_merge              # noqa: E402

REPO = "OpenMDAO/OpenMDAO"
P = "OpenMDAO/OpenMDAO:"

# Why the merge differs from what the developer committed. Verdicts:
#   real error      the merge is wrong or at least worse than the developer's choice
#   choice          both sides' changes are kept, as a merge should, but the developer dropped one
#   not an error    the merge is right; the scoring or the reference is at fault
WRONG = {
    P + "b32111d6b08e:openmdao/drivers/pyoptsparse_driver.py:0": ("choice",
        "Left rewrote the line as a one-line conditional; right wrapped it in an if/else that "
        "checks the same thing. The merge puts left's conditional inside right's `if`: valid, "
        "same behaviour, but redundant. The developer kept right."),
    P + "3632228b7de8:openmdao/core/tests/test_group.py:0": ("real error",
        "A test that checks an error message. Left removed `'val'` from the expected message, "
        "right reworded `<group>` into `model`. The merge mixes both, but the message the code "
        "produces at that point is presumably left's (the developer kept left), so the merged test "
        "would fail. Only the code elsewhere tells which message is right."),
    P + "3a852d5dfee4:openmdao/utils/general_utils.py:1": ("not an error",
        "The merge looks right (`def wing_dbg():` above the docstring of `wing_dbg`). The "
        "developer's 'resolution' puts `def generate_launch_json_file(...)` there instead and does "
        "not parse: the reference of this block is misaligned in the dataset."),
    P + "16abd785a5c1:openmdao/solvers/linear/direct.py:0": ("choice",
        "Left added `varname = None`, right renamed `_owned_sizes` into `_owned_output_sizes`. "
        "The merge keeps both; the developer dropped `varname = None`, probably because the code "
        "using it changed elsewhere in the file."),
    P + "06ba8fe3e122:openmdao/components/exec_comp.py:0": ("choice",
        "Left replaced `.flat` by `.ravel()`; right split the line into a scalar/array if/else "
        "that still uses `.flat`. The merge applies left's change in the else branch; the "
        "developer kept right as is."),
    P + "06ba8fe3e122:openmdao/vectors/vector.py:0": ("choice",
        "Left added an else branch, right replaced `view[0]` by `view.item()`. The merge keeps "
        "both; the developer kept both too but wrote `vinfo.item()`, a third version that neither "
        "side had."),
    P + "50af5f410364:openmdao/recorders/sqlite_reader.py:0": ("real error",
        "Left added a commented-out debug print, right removed the argument `self._auto_ivc_map`. "
        "The developer went back to the base version (argument kept, no print): the removal "
        "apparently did not fit the rest of the merged code, which the merge cannot see. The "
        "merged call would behave differently."),
    P + "9406c3c42414:openmdao/core/component.py:0": ("choice",
        "Imports: each side added names. The merge keeps all of them; the developer dropped "
        "`sparsity_diff_viz`, presumably unused after the merge."),
    P + "3c5fab35e9e8:openmdao/core/problem.py:0": ("not an error",
        "Same imports as the developer, only wrapped on different lines. The fragment cannot be "
        "parsed on its own (it is cut from a longer import list), so the scoring falls back to a "
        "line-by-line comparison and calls it different: a limit of the scoring."),
    P + "1405f060e120:openmdao/utils/file_utils.py:0": ("choice",
        "Left switched to keyword arguments (on two lines); right removed the loop around the "
        "call. The merge keeps the keyword arguments with the continuation line indented for the "
        "old position: valid code, same behaviour, only the layout is off. The developer kept right."),
    P + "20c8042fbf87:openmdao/solvers/solver.py:0": ("real error",
        "Left renamed `_relevant` into `_relevance` and its method `filter` lost the `linear` "
        "parameter in the same merge (see `relevance.py`); right added `linear=False`. The merge "
        "is valid Python but would fail when run: it passes a parameter that no longer exists. "
        "The best example of what a merge that only sees text cannot know."),
    P + "0fe31e796677:openmdao/approximation_schemes/approximation_scheme.py:1": ("choice",
        "Left changed the iterator, right named an unused loop variable `vec` instead of `_`. "
        "The merge keeps both; the developer kept `_` since left's code does not use it."),
}
RIGHT = {
    P + "427810dc9826:openmdao/__init__.py:0":
        "Right bumped the version to `3.43.1-dev`; left removed the `INF_BOUND` constant two lines "
        "below. Git sees one block of adjacent lines; word by word the changes are apart.",
    P + "b2672047d4fc:openmdao/core/tests/test_getset_vars.py:1":
        "One line, two edits: left replaced `str(ctx.exception)` by `ctx.exception.args[0]`, right "
        "added an argument to `msg.format`. The textbook case for a word-level merge.",
    P + "d7412163bdcd:openmdao/core/total_jac.py:0":
        "Left changed the unpacking of `idx_map[i]` (first line); right assigned the result of "
        "`_update_rel_systems` (second line). Both kept.",
    P + "0fe31e796677:openmdao/core/total_jac.py:5":
        "Left replaced `np.arange(..., dtype=INT_DTYPE)` by `range(...)`; right replaced the "
        "condition by `if dist:`. Both kept.",
    P + "20c8042fbf87:openmdao/solvers/linear/linear_block_gs.py:1":
        "Left rewrote the line (new iterator, one line instead of two); right only renamed "
        "`system_filter` into `filter`, which left's version already uses: the same change on "
        "both sides counts once.",
}



def block_title(ex) -> str:
    """`file` · merge abc1234 · conflict n of the file in that merge (ids count from 0)."""
    _, sha, path, n = ex.id.rsplit(":", 3)
    return f"`{path}` · merge {sha[:7]} · conflict {int(n) + 1} in this file"

def code(lines: list[str]) -> str:
    return "```python\n" + "\n".join(lines) + "\n```"


def section(ex, merged: list[str], comment: str, verdict: str | None) -> str:
    title = block_title(ex)
    out = [f"### {title}", "", f"Merge: <{ex.meta.get('merge_url', '')}> · developer kept: "
           f"**{ex.resolution_kind}**" + (f" · verdict: **{verdict}**" if verdict else ""), "",
           comment, "",
           "| left (branch merged into) | base (common ancestor) | right (incoming branch) |",
           "| --- | --- | --- |"]
    cell = lambda v: "<br>".join(f"`{l}`" if l.strip() else "" for l in v).replace("|", "\\|") or "*(empty)*"
    out += [f"| {cell(ex.left)} | {cell(ex.base)} | {cell(ex.right)} |", "",
            "Word-level merge:", "", code(merged), ""]
    if verdict:
        diff = list(difflib.unified_diff(ex.resolution, merged, "developer", "word merge", lineterm="", n=1))
        out += ["Developer's resolution vs the merge (`-` developer, `+` merge):", "",
                "```diff\n" + "\n".join(diff[2:]) + "\n```", ""]
    return "\n".join(out)


def main():
    data = {e.id: e for e in ConflictDataset(str(HERE.parent.parent / "dataset" / "blocks_*.jsonl"),
                                             repos={REPO}).examples}
    merged = {i: e for i, e in data.items() if word_merge(e.base, e.left, e.right) is not None}
    cats = {i: classify(word_merge_answer(e), e).category for i, e in merged.items()}
    wrong = sorted(i for i, c in cats.items() if c not in CORRECT)
    assert set(wrong) == set(WRONG), f"wrong cases changed: {set(wrong) ^ set(WRONG)}"
    n_ok = sum(c in CORRECT for c in cats.values())
    verdicts = {v: sum(WRONG[i][0] == v for i in wrong) for v in ("real error", "choice", "not an error")}

    doc = [f"# Word-level merge without AI on {REPO}", "",
           "*Generated by `demo/word_merge_cases.py`.*", "",
           "Git merges line by line: when both branches touch the same lines (or adjacent ones) it "
           "stops with a conflict. The first step of the pipeline (`merge_resolver/wordmerge.py`) "
           "redoes the three-way merge **word by word**: it finds which words each side changed "
           "relative to base and, if no two changes touch the same or adjacent words, applies both. "
           "Otherwise it gives up and the block goes to the model. No AI, no cost.", "",
           f"Of the {len(data)} conflict blocks of {REPO}, it merges **{len(merged)}**: "
           f"**{n_ok}** exactly as the developer did, **{len(wrong)}** differently. "
           f"Precision {n_ok / len(merged):.0%}, just above the 2/3 needed to pay off when a wrong "
           "answer costs twice an abstention (λ = 2).", "",
           f"Looking at the {len(wrong)} differences one by one: "
           f"**{verdicts['real error']}** are real errors, **{verdicts['choice']}** are cases where the "
           "merge keeps both sides' changes but the developer chose to drop one (often for reasons "
           "outside the snippet), and **{0}** are not errors at all (a scoring limit and a misaligned "
           "reference).".format(verdicts['not an error']), "",
           "Lesson for the client: a merge can be valid, keep every change, and still not be "
           "what the developer wanted, because the right answer depends on code outside the conflict. "
           "This is exactly where a model (which can read the context) or a human is needed.", "",
           "## The differences", ""]
    order = {"real error": 0, "choice": 1, "not an error": 2}
    for i in sorted(wrong, key=lambda i: (order[WRONG[i][0]], i)):
        ex = data[i]
        doc.append(section(ex, word_merge(ex.base, ex.left, ex.right), WRONG[i][1], WRONG[i][0]))
    doc += ["## Five that worked", ""]
    for i, comment in RIGHT.items():
        assert cats[i] in CORRECT, i
        ex = data[i]
        doc.append(section(ex, word_merge(ex.base, ex.left, ex.right), comment, None))
    out = HERE / "openmdao" / "word_merge_cases.md"
    out.parent.mkdir(exist_ok=True)
    out.write_text("\n".join(doc), encoding="utf-8")
    print(f"wrote {out}: {len(wrong)} differences, {len(RIGHT)} successes")


if __name__ == "__main__":
    main()
