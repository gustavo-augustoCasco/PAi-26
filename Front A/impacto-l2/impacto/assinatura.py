"""Compara estruturas da AST e associa argumentos sem avaliar os seus valores."""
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
        campos.append("assinatura")
    if _estrutura(antes.body) != _estrutura(depois.body):
        campos.append("corpo")
    if type(antes) is not type(depois) or _estrutura(antes.decorator_list) != _estrutura(depois.decorator_list):
        campos.append("decoradores ou modo assíncrono")
    return campos or ["texto sem diferença estrutural identificada"]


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
    """Retorna (classificação, evidência). None é um marcador, jamais o valor inferido."""
    if funcao.decorator_list:
        return "inconclusiva", "Um decorador pode alterar a forma de chamar a função."
    if any(isinstance(a, ast.Starred) for a in chamada.args) or any(
        k.arg is None for k in chamada.keywords
    ):
        return "inconclusiva", "Há expansão de argumentos por * ou **."
    nomes = [k.arg for k in chamada.keywords]
    if len(set(nomes)) != len(nomes):
        return "incompativel", "Há nomes de argumentos repetidos."
    try:
        assinatura = _assinatura(funcao.args)
    except ValueError:
        return "inconclusiva", "A assinatura não pôde ser representada."
    n = len(chamada.args)
    try:
        assinatura.bind(*([None] * n), **dict.fromkeys(nomes))
    except TypeError as erro:
        # Não depender dos textos de erro do interpretador para classificar as chamadas.
        params = list(assinatura.parameters.values())
        pos = [p for p in params if p.kind in (P.POSITIONAL_ONLY, P.POSITIONAL_OR_KEYWORD)]
        passados = {p.name for p in pos[:n]}
        for p in params:
            if p.kind in (P.VAR_POSITIONAL, P.VAR_KEYWORD):
                continue
            if p.name in passados:
                if p.kind != P.POSITIONAL_ONLY and p.name in nomes:
                    return "incompativel", f"O argumento {p.name} foi fornecido duas vezes."
                continue
            if p.default is P.empty and (p.kind == P.POSITIONAL_ONLY or p.name not in nomes):
                detalhe = {P.KEYWORD_ONLY: " (somente por nome)", P.POSITIONAL_ONLY: " (posicional)"}
                return "incompativel", f"Falta o argumento obrigatório {p.name}{detalhe.get(p.kind, '')}."
        if n > len(pos) and not funcao.args.vararg:
            return "incompativel", f"Foram passados {n} posicionais. O máximo é {len(pos)}."
        permitidos = {p.name for p in params if p.kind in (P.POSITIONAL_OR_KEYWORD, P.KEYWORD_ONLY)}
        for nome in nomes:
            if nome not in permitidos and not funcao.args.kwarg:
                return "incompativel", f"A assinatura não aceita {nome} como argumento nomeado."
        return "inconclusiva", f"A associação de argumentos exige revisão ({erro})."
    return "compativel", "A assinatura aceita os argumentos fornecidos. O comportamento pode mudar."
