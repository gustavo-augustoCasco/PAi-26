"""Index functions and imports by lexical scope, then resolve direct calls."""
from __future__ import annotations

import ast
import builtins
import importlib.util
import warnings
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath


def nome_modulo(arquivo: str) -> str:
    partes = list(PurePosixPath(arquivo).with_suffix("").parts)
    if partes[0] == "src" and len(partes) > 1:
        partes.pop(0)
    if partes[-1] == "__init__" and len(partes) > 1:
        partes.pop()
    return ".".join(partes)


@dataclass
class Vinculo:
    destino: str
    tipo: str
    linha: int


@dataclass
class Ambiente:
    pai: Ambiente | None = None
    nomes: dict[str, Vinculo | None] = field(default_factory=dict)
    estrela: bool = False

    def registrar(self, nome: str, valor: Vinculo | None = None):
        # Multiple assignments make the runtime binding uncertain.
        self.nomes[nome] = None if nome in self.nomes else valor

    def buscar(self, nome: str, linha: int | None = None):
        if self.estrela:
            return None, "wildcard import"
        if nome in self.nomes:
            v = self.nomes[nome]
            if v is None or (linha and v.linha > linha):
                return None, "local, rebound, or uncertain name"
            return v, None
        if self.pai:
            return self.pai.buscar(nome)
        if nome in vars(builtins):
            return None, "built-in function or type"
        return None, "no definition in scope"


@dataclass
class Funcao:
    nome: str
    arquivo: str
    no: ast.FunctionDef | ast.AsyncFunctionDef
    ambiente: Ambiente
    chamadas: list[tuple[ast.Call, Ambiente]] = field(default_factory=list)

    @property
    def inicio(self):
        return min([self.no.lineno] + [d.lineno for d in self.no.decorator_list])

    def dados(self):
        return {"name": self.nome, "file": self.arquivo, "line": self.no.lineno,
                "end_line": self.no.end_lineno}


class Indice(ast.NodeVisitor):
    """First pass over a file using its syntax tree."""

    def __init__(self, arquivo: str, dados: bytes):
        self.arquivo = arquivo
        self.modulo = nome_modulo(arquivo)
        self.pacote = (self.modulo if PurePosixPath(arquivo).name == "__init__.py"
                       else self.modulo.rpartition(".")[0])
        self.funcoes: list[Funcao] = []
        self.global_ = self.ambiente = Ambiente()
        self.prefixo = self.modulo
        self.funcao = None
        self.em_classe = False
        self.diretos = set()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            arvore = ast.parse(dados, filename=arquivo)
        self._bloco(arvore.body)

    def _bloco(self, corpo):
        # An import under if/try or in a loop may be inactive.
        self.diretos.update(corpo)
        for comando in corpo:
            self.visit(comando)

    def _definir(self, no, nome, destino, tipo):
        valor = Vinculo(destino, tipo, no.lineno) if destino and no in self.diretos else None
        self.ambiente.registrar(nome, valor)

    def visit_Import(self, no):
        for a in no.names:
            nome = a.asname or a.name.split(".")[0]
            self._definir(no, nome, a.name if a.asname else nome, "módulo")

    def visit_ImportFrom(self, no):
        try:
            base = importlib.util.resolve_name("." * no.level + (no.module or ""), self.pacote)
        except (ImportError, ValueError):
            base = None
        for a in no.names:
            if a.name == "*":
                self.ambiente.estrela = True
            else:
                alvo = f"{base}.{a.name}" if base else None
                self._definir(no, a.asname or a.name, alvo, "importação")

    def visit_ClassDef(self, no):
        self.ambiente.registrar(no.name)
        anterior = self.ambiente, self.prefixo, self.funcao, self.em_classe
        pai = self.ambiente.pai if self.em_classe else self.ambiente
        self.ambiente, self.prefixo = Ambiente(pai), f"{self.prefixo}.{no.name}"
        self.funcao, self.em_classe = None, True
        self._bloco(no.body)
        self.ambiente, self.prefixo, self.funcao, self.em_classe = anterior

    def visit_FunctionDef(self, no):
        completo = f"{self.prefixo}.{no.name}"
        self._definir(no, no.name, completo, "definição")
        anterior = self.ambiente, self.prefixo, self.funcao, self.em_classe
        # Methods resolve free names outside the class namespace.
        pai = self.ambiente.pai if self.em_classe else self.ambiente
        self.ambiente, self.prefixo = Ambiente(pai), completo
        self.funcao = Funcao(completo, self.arquivo, no, self.ambiente)
        self.funcoes.append(self.funcao)
        self.em_classe = False
        for argumento in ast.iter_child_nodes(no.args):
            if isinstance(argumento, ast.arg):
                self.ambiente.registrar(argumento.arg)
        self._bloco(no.body)
        self.ambiente, self.prefixo, self.funcao, self.em_classe = anterior

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Name(self, no):
        if isinstance(no.ctx, (ast.Store, ast.Del)):
            self.ambiente.registrar(no.id)

    def visit_Global(self, no):
        for nome in no.names:
            self.ambiente.registrar(nome)

    visit_Nonlocal = visit_Global

    def visit_ExceptHandler(self, no):
        if no.name:
            self.ambiente.registrar(no.name)
        self.generic_visit(no)

    def visit_MatchAs(self, no):
        if no.name:
            self.ambiente.registrar(no.name)
        self.generic_visit(no)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, no):
        if no.rest:
            self.ambiente.registrar(no.rest)
        self.generic_visit(no)

    def visit_Lambda(self, no):
        # Keep anonymous-function calls out of the enclosing function.
        pass

    def visit_ListComp(self, no):
        anterior = self.ambiente
        self.ambiente = Ambiente(anterior)
        self.generic_visit(no)
        self.ambiente = anterior

    visit_DictComp = visit_SetComp = visit_GeneratorExp = visit_ListComp

    def visit_Call(self, no):
        if self.funcao:
            self.funcao.chamadas.append((no, self.ambiente))
        self.generic_visit(no)

    def internas(self, linhas: set[int]):
        """Associate lines with definitions that contain them."""
        escolhidas = {}
        # Preorder traversal lets nested functions take priority.
        for f in self.funcoes:
            for n in linhas:
                if f.inicio <= n <= f.no.end_lineno:
                    escolhidas[n] = f.nome
        return set(escolhidas.values()), sorted(linhas - escolhidas.keys())


def _alvo(chamada, ambiente):
    expr = chamada.func
    partes = []
    while isinstance(expr, ast.Attribute):
        partes.append(expr.attr)
        expr = expr.value
    if not isinstance(expr, ast.Name):
        return None, "target computed at runtime"
    v, erro = ambiente.buscar(expr.id, chamada.lineno)
    if not v:
        return None, "object attribute with unresolved type" if partes else erro
    if partes and v.tipo == "definição":
        return None, "function attribute with no static target"
    if not partes and v.tipo == "módulo":
        return None, "module used as a callable"
    return ".".join([v.destino] + partes[::-1]), None


class Grafo:
    """Second pass. Index edges by the function being called."""

    def __init__(self, indices: dict[str, Indice]):
        self.definicoes = defaultdict(list)
        self.entradas = defaultdict(list)
        self.ligacoes = []
        self.pendentes = []
        modulos = defaultdict(list)
        for idx in indices.values():
            modulos[idx.modulo].append(idx)
            for f in idx.funcoes:
                self.definicoes[f.nome].append(f)

        for idx in indices.values():
            for f in idx.funcoes:
                for chamada, ambiente in f.chamadas:
                    alvo, erro = _alvo(chamada, ambiente)
                    if alvo:
                        defs = self.definicoes.get(alvo, [])
                        if len(defs) != 1:
                            erro = ("ambiguous definition" if defs else
                                    "external or unindexed target")
                        else:
                            destino = indices[defs[0].arquivo]
                            if len(modulos[destino.modulo]) != 1:
                                erro = "ambiguous module"
                            # Rebinding in the source module makes the import target uncertain.
                            elif defs[0].ambiente.pai is destino.global_:
                                vinculo, _ = destino.global_.buscar(defs[0].no.name)
                                if not vinculo or vinculo.destino != alvo:
                                    erro = "rebound or conditional target"
                    if len(self.definicoes[f.nome]) > 1:
                        erro = "caller with an ambiguous definition"
                    registro = {
                        "caller": f.nome, "file": f.arquivo, "line": chamada.lineno,
                        "expression": ast.unparse(chamada.func),
                    }
                    if erro:
                        self.pendentes.append({**registro, "reason": erro})
                    else:
                        ligacao = {**registro, "callee": alvo, "snippet": ast.unparse(chamada)}
                        self.ligacoes.append(ligacao)
                        self.entradas[alvo].append((ligacao, chamada))

    def dados(self):
        return {
            "nodes": [f.dados() for defs in self.definicoes.values() for f in defs],
            "edges": self.ligacoes,
            "unresolved_calls": self.pendentes,
        }
