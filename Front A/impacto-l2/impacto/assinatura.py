"""Compare AST structures and bind arguments without evaluating their values."""
import ast
from inspect import Parameter as P, Signature


def descrever(no):
    retorno = " -> " + ast.unparse(no.returns) if no.returns else ""
    return f"{no.name}({ast.unparse(no.args)}){retorno}"


def _estrutura(nos):
    return tuple(ast.dump(no) for no in nos if no is not None)


def diferencas(antes, depois):
    campos = []
    if _estrutura([antes.args, antes.returns]) != _estrutura([depois.args, depois.returns]):
        campos.append("signature")
    if _estrutura(antes.body) != _estrutura(depois.body):
        campos.append("body")
    if type(antes) is not type(depois) or _estrutura(antes.decorator_list) != _estrutura(depois.decorator_list):
        campos.append("decorators or async status")
    return campos or ["text edit with no structural change detected"]


def _assinatura(a: ast.arguments) -> Signature:
    params = []
    pos = a.posonlyargs + a.args
    obrigatorios = len(pos) - len(a.defaults)
    for i, p in enumerate(pos):
        tipo = P.POSITIONAL_ONLY if i < len(a.posonlyargs) else P.POSITIONAL_OR_KEYWORD
        params.append(P(p.arg, tipo, default=P.empty if i < obrigatorios else None))
    if a.vararg:
        params.append(P(a.vararg.arg, P.VAR_POSITIONAL))
    for p, padrao in zip(a.kwonlyargs, a.kw_defaults):
        params.append(P(p.arg, P.KEYWORD_ONLY, default=P.empty if padrao is None else None))
    if a.kwarg:
        params.append(P(a.kwarg.arg, P.VAR_KEYWORD))
    return Signature(params)


def verificar(funcao, chamada: ast.Call):
    """Return the classification and rationale. None serves as a placeholder."""
    if funcao.decorator_list:
        return "inconclusive", "A decorator may change how the function is called."
    if any(isinstance(a, ast.Starred) for a in chamada.args) or any(
        k.arg is None for k in chamada.keywords
    ):
        return "inconclusive", "The call unpacks arguments with * or **."
    nomes = [k.arg for k in chamada.keywords]
    if len(set(nomes)) != len(nomes):
        return "incompatible", "The call repeats keyword argument names."
    try:
        assinatura = _assinatura(funcao.args)
    except ValueError:
        return "inconclusive", "The function signature could not be represented."
    n = len(chamada.args)
    try:
        assinatura.bind(*([None] * n), **dict.fromkeys(nomes))
    except TypeError as erro:
        # Classify calls independently of interpreter error messages.
        params = list(assinatura.parameters.values())
        pos = [p for p in params if p.kind in (P.POSITIONAL_ONLY, P.POSITIONAL_OR_KEYWORD)]
        passados = {p.name for p in pos[:n]}
        for p in params:
            if p.kind in (P.VAR_POSITIONAL, P.VAR_KEYWORD):
                continue
            if p.name in passados:
                if p.kind != P.POSITIONAL_ONLY and p.name in nomes:
                    return "incompatible", f"The call supplies {p.name} twice."
                continue
            if p.default is P.empty and (p.kind == P.POSITIONAL_ONLY or p.name not in nomes):
                detalhe = {P.KEYWORD_ONLY: " (keyword-only)", P.POSITIONAL_ONLY: " (positional-only)"}
                return "incompatible", f"Missing required argument {p.name}{detalhe.get(p.kind, '')}."
        if n > len(pos) and not funcao.args.vararg:
            return "incompatible", f"The call passes {n} positional arguments. The maximum is {len(pos)}."
        permitidos = {p.name for p in params if p.kind in (P.POSITIONAL_OR_KEYWORD, P.KEYWORD_ONLY)}
        for nome in nomes:
            if nome not in permitidos and not funcao.args.kwarg:
                return "incompatible", f"The signature does not accept {nome} as a keyword argument."
        return "inconclusive", f"Argument binding requires review ({erro})."
    return "compatible", "The signature accepts these arguments. The behavior may still change."
