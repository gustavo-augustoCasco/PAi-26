"""Local analysis API used by the command-line interface."""
from __future__ import annotations

from collections import Counter

from .signature import describe_signature, compare_changes, check_signature
from .diff_parser import parse_diff
from .inputs import AnalysisInput, InputError, load_input, in_scope
from .call_graph import CallGraph, SourceIndex


def _index_file(file_path, data, version, warnings):
    try:
        return SourceIndex(file_path, data)
    except (SyntaxError, ValueError, UnicodeError, RecursionError, LookupError) as e:
        warnings.append(f"{file_path} ({version}) could not be analyzed. {e}")
        return None


def _load_indexes(analysis_input, pairs, warnings):
    before, after = {}, {}
    new_files = {b.file_path: b for _, b in pairs if b.file_path}
    for a, _ in pairs:
        if not a.file_path:
            continue
        try:
            data = analysis_input.read_before(a.file_path)
        except OSError as e:
            raise InputError(f"Could not read {a.file_path} in the before snapshot. {e}") from e
        a.verify_source(data)
        source_index = _index_file(a.file_path, data, "before", warnings)
        if source_index:
            before[a.file_path] = source_index

    missing = new_files.keys() - set(analysis_input.files)
    if missing:
        raise InputError("Files from the diff are missing from the after snapshot: " + ", ".join(sorted(missing)))
    for file_path in analysis_input.files:
        try:
            data = analysis_input.read_after(file_path)
        except (OSError, InputError) as e:
            warnings.append(f"Could not read {file_path}. {e}")
            continue
        if file_path in new_files:
            new_files[file_path].verify_source(data)
        source_index = _index_file(file_path, data, "after", warnings)
        if source_index:
            after[file_path] = source_index
    return before, after


def _affected_functions(side, source_index, version, warnings):
    if not side.file_path or not source_index:
        return set()
    names, outside = source_index.enclosing_functions(side.lines)
    if outside:
        first_lines = ", ".join(map(str, outside[:8])) + ("…" if len(outside) > 8 else "")
        warnings.append(f"{side.file_path} ({version}) · lines outside function definitions: {first_lines}.")
    return names


def _review_callers(call_graph, name, target):
    for edge, call in call_graph.incoming.get(name, []):
        status, reason = check_signature(target.node, call)
        yield {
            **edge, "direct_dependency": True,
            "compatibility": status, "rationale": reason,
        }


def _collect_changes(pairs, previous_indexes, current_indexes, call_graph, warnings):
    output = []
    for a, b in pairs:
        before_index, after_index = previous_indexes.get(a.file_path), current_indexes.get(b.file_path)
        names = _affected_functions(a, before_index, "before", warnings) | _affected_functions(b, after_index, "after", warnings)
        if (a.file_path and not before_index) or (b.file_path and not after_index):
            warnings.append(f"Incomplete comparison for {b.file_path or a.file_path}.")
            continue
        for name in sorted(names):
            previous_matches = [f for f in before_index.functions if f.name == name] if before_index else []
            current_matches = [f for f in after_index.functions if f.name == name] if after_index else []
            if len(previous_matches) > 1 or len(call_graph.definitions.get(name, [])) > 1:
                warnings.append(f"{name} has multiple definitions. The match is uncertain.")
                continue
            if not current_matches:
                warnings.append(f"{name} was removed or renamed. No reliable match in the updated source.")
                continue
            target = current_matches[0]
            previous = previous_matches[0] if previous_matches else None
            if not previous:
                warnings.append(f"{name} is new or was renamed. No reliable match in the previous source.")
            change_types = compare_changes(previous.node, target.node) if previous else ["new or renamed"]
            output.append({
                "function": name, "file": target.file_path, "line": target.node.lineno,
                "before_line": previous.node.lineno if previous else None,
                "change_types": change_types,
                "before_signature": describe_signature(previous.node) if previous else None,
                "after_signature": describe_signature(target.node),
                "calls": list(_review_callers(call_graph, name, target)),
            })
    return sorted(output, key=lambda a: (a["file"], a["line"]))


def run_analysis(analysis_input: AnalysisInput, *, ai: bool = False, model: str | None = None) -> dict:
    """Analyze code and its diff. The optional model uses the evidence found here."""
    warnings = list(analysis_input.warnings)
    pairs = []
    for a, b in parse_diff(analysis_input.diff):
        paths = [side.file_path for side in (a, b) if side.file_path is not None]
        if not any(in_scope(p, analysis_input.scope) and p.endswith(".py") for p in paths):
            continue
        if len(set(paths)) > 1:
            warnings.append(f"Different paths in the diff ({a.file_path} → {b.file_path}). "
                          "Renamed files require manual matching in this prototype.")
            continue
        pairs.append((a, b))

    status = "analyzed"
    if not analysis_input.diff.strip():
        status = "empty_diff"
    elif not pairs:
        status = "no_python_changes"
    # Build the graph only if the diff provides a starting point.
    previous_indexes, current_indexes = _load_indexes(analysis_input, pairs, warnings) if pairs else ({}, {})
    if pairs and not any(a.file_path in previous_indexes or b.file_path in current_indexes for a, b in pairs):
        raise InputError("The analysis could not read any modified file. " + " ".join(warnings))
    call_graph = CallGraph(current_indexes)
    changes = _collect_changes(pairs, previous_indexes, current_indexes, call_graph, warnings)
    if pairs and not changes and any(
        (a.file_path and a.file_path not in previous_indexes) or (b.file_path and b.file_path not in current_indexes)
        for a, b in pairs
    ):
        raise InputError("Could not compare the modified functions. " + " ".join(warnings))
    calls = [c for m in changes for c in m["calls"]]
    counts = Counter(c["compatibility"] for c in calls)
    data = call_graph.as_dict()
    result = {
        "schema_version": 2, "source": analysis_input.source, "mode": analysis_input.mode,
        "scope": list(analysis_input.scope), "status": status,
        "summary": {
            "indexed_files": len(current_indexes), "definitions": len(data["nodes"]),
            "edges": len(call_graph.edges), "unresolved_calls": len(call_graph.unresolved),
            "modified_functions": len(changes), "functions_to_review": len({c["caller"] for c in calls}),
            "call_sites": len(calls),
            **{k: counts[k] for k in ("compatible", "incompatible", "inconclusive")},
        },
        "changes": changes, "warnings": warnings, "graph": data,
    }
    if ai:
        from .ai import add_ai_assessments

        add_ai_assessments(analysis_input, result, previous_indexes, current_indexes, model)
    return result


def analyze(*, repo=None, before=None, after=None, diff=None, scope=None,
             ai: bool = False, model: str | None = None) -> dict:
    """Return a serializable dictionary independent of the CLI and output files."""
    try:
        analysis_input = load_input(repo=repo, before=before, after=after, diff=diff, scope=scope)
        return run_analysis(analysis_input, ai=ai, model=model)
    except OSError as e:
        raise InputError(f"Could not access files or run Git. {e}") from e
