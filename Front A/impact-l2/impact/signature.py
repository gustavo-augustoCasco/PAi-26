"""Compare AST structures and bind arguments without evaluating their values."""
import ast
from inspect import Parameter as P, Signature


def describe_signature(node):
    return_annotation = " -> " + ast.unparse(node.returns) if node.returns else ""
    return f"{node.name}({ast.unparse(node.args)}){return_annotation}"


def _structure(nodes):
    return tuple(ast.dump(node) for node in nodes if node is not None)


def compare_changes(before, after):
    fields = []
    if _structure([before.args, before.returns]) != _structure([after.args, after.returns]):
        fields.append("signature")
    if _structure(before.body) != _structure(after.body):
        fields.append("body")
    if type(before) is not type(after) or _structure(before.decorator_list) != _structure(after.decorator_list):
        fields.append("decorators or async status")
    return fields or ["text edit with no structural change detected"]


def _build_signature(a: ast.arguments) -> Signature:
    params = []
    pos = a.posonlyargs + a.args
    required = len(pos) - len(a.defaults)
    for i, parameter in enumerate(pos):
        kind = P.POSITIONAL_ONLY if i < len(a.posonlyargs) else P.POSITIONAL_OR_KEYWORD
        params.append(P(parameter.arg, kind, default=P.empty if i < required else None))
    if a.vararg:
        params.append(P(a.vararg.arg, P.VAR_POSITIONAL))
    for parameter, default in zip(a.kwonlyargs, a.kw_defaults):
        params.append(P(parameter.arg, P.KEYWORD_ONLY, default=P.empty if default is None else None))
    if a.kwarg:
        params.append(P(a.kwarg.arg, P.VAR_KEYWORD))
    return Signature(params)


def check_signature(definition, call: ast.Call):
    """Return the classification and rationale. None serves as a placeholder."""
    if definition.decorator_list:
        return "inconclusive", "A decorator may change how the function is called."
    if any(isinstance(a, ast.Starred) for a in call.args) or any(
        k.arg is None for k in call.keywords
    ):
        return "inconclusive", "The call unpacks arguments with * or **."
    names = [k.arg for k in call.keywords]
    if len(set(names)) != len(names):
        return "incompatible", "The call repeats keyword argument names."
    try:
        signature = _build_signature(definition.args)
    except ValueError:
        return "inconclusive", "The function signature could not be represented."
    n = len(call.args)
    try:
        signature.bind(*([None] * n), **dict.fromkeys(names))
    except TypeError as error:
        # Classify calls independently of interpreter error messages.
        params = list(signature.parameters.values())
        pos = [parameter for parameter in params if parameter.kind in (P.POSITIONAL_ONLY, P.POSITIONAL_OR_KEYWORD)]
        assigned_names = {parameter.name for parameter in pos[:n]}
        for parameter in params:
            if parameter.kind in (P.VAR_POSITIONAL, P.VAR_KEYWORD):
                continue
            if parameter.name in assigned_names:
                if parameter.kind != P.POSITIONAL_ONLY and parameter.name in names:
                    return "incompatible", f"The call supplies {parameter.name} twice."
                continue
            if parameter.default is P.empty and (parameter.kind == P.POSITIONAL_ONLY or parameter.name not in names):
                kind_label = {P.KEYWORD_ONLY: " (keyword-only)", P.POSITIONAL_ONLY: " (positional-only)"}
                return "incompatible", f"Missing required argument {parameter.name}{kind_label.get(parameter.kind, '')}."
        if n > len(pos) and not definition.args.vararg:
            return "incompatible", f"The call passes {n} positional arguments. The maximum is {len(pos)}."
        accepted_keywords = {parameter.name for parameter in params if parameter.kind in (P.POSITIONAL_OR_KEYWORD, P.KEYWORD_ONLY)}
        for name in names:
            if name not in accepted_keywords and not definition.args.kwarg:
                return "incompatible", f"The signature does not accept {name} as a keyword argument."
        return "inconclusive", f"Argument binding requires review ({error})."
    return "compatible", "The signature accepts these arguments. The behavior may still change."
