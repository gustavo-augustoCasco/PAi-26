"""Index functions and imports by lexical scope, then resolve direct calls."""
from __future__ import annotations

import ast
import builtins
import importlib.util
import warnings
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath


def module_name(file_path: str) -> str:
    parts = list(PurePosixPath(file_path).with_suffix("").parts)
    if parts[0] == "src" and len(parts) > 1:
        parts.pop(0)
    if parts[-1] == "__init__" and len(parts) > 1:
        parts.pop()
    return ".".join(parts)


@dataclass
class Binding:
    target: str
    kind: str
    line: int


@dataclass
class BindingScope:
    parent: BindingScope | None = None
    names: dict[str, Binding | None] = field(default_factory=dict)
    wildcard_import: bool = False

    def bind(self, name: str, value: Binding | None = None):
        # Multiple assignments make the runtime binding uncertain.
        self.names[name] = None if name in self.names else value

    def resolve_name(self, name: str, line: int | None = None):
        if self.wildcard_import:
            return None, "wildcard import"
        if name in self.names:
            v = self.names[name]
            if v is None or (line and v.line > line):
                return None, "local, rebound, or uncertain name"
            return v, None
        if self.parent:
            return self.parent.resolve_name(name)
        if name in vars(builtins):
            return None, "built-in function or type"
        return None, "no definition in scope"


@dataclass
class Function:
    name: str
    file_path: str
    node: ast.FunctionDef | ast.AsyncFunctionDef
    scope: BindingScope
    calls: list[tuple[ast.Call, BindingScope]] = field(default_factory=list)

    @property
    def start(self):
        return min([self.node.lineno] + [d.lineno for d in self.node.decorator_list])

    def as_dict(self):
        return {"name": self.name, "file": self.file_path, "line": self.node.lineno,
                "end_line": self.node.end_lineno}


class SourceIndex(ast.NodeVisitor):
    """First pass over a file using its syntax tree."""

    def __init__(self, file_path: str, data: bytes):
        self.file_path = file_path
        self.module = module_name(file_path)
        self.package = (self.module if PurePosixPath(file_path).name == "__init__.py"
                       else self.module.rpartition(".")[0])
        self.functions: list[Function] = []
        self.global_ = self.scope = BindingScope()
        self.prefix = self.module
        self.function = None
        self.in_class = False
        self.immediate_statements = set()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            tree = ast.parse(data, filename=file_path)
        self._visit_block(tree.body)

    def _visit_block(self, body):
        # An import under if/try or in a loop may be inactive.
        self.immediate_statements.update(body)
        for statement in body:
            self.visit(statement)

    def _define(self, node, name, target, kind):
        value = Binding(target, kind, node.lineno) if target and node in self.immediate_statements else None
        self.scope.bind(name, value)

    def visit_Import(self, node):
        for a in node.names:
            name = a.asname or a.name.split(".")[0]
            self._define(node, name, a.name if a.asname else name, "module")

    def visit_ImportFrom(self, node):
        try:
            base = importlib.util.resolve_name("." * node.level + (node.module or ""), self.package)
        except (ImportError, ValueError):
            base = None
        for a in node.names:
            if a.name == "*":
                self.scope.wildcard_import = True
            else:
                target = f"{base}.{a.name}" if base else None
                self._define(node, a.asname or a.name, target, "import")

    def visit_ClassDef(self, node):
        self.scope.bind(node.name)
        previous = self.scope, self.prefix, self.function, self.in_class
        parent = self.scope.parent if self.in_class else self.scope
        self.scope, self.prefix = BindingScope(parent), f"{self.prefix}.{node.name}"
        self.function, self.in_class = None, True
        self._visit_block(node.body)
        self.scope, self.prefix, self.function, self.in_class = previous

    def visit_FunctionDef(self, node):
        qualified_name = f"{self.prefix}.{node.name}"
        self._define(node, node.name, qualified_name, "definition")
        previous = self.scope, self.prefix, self.function, self.in_class
        # Methods resolve free names outside the class namespace.
        parent = self.scope.parent if self.in_class else self.scope
        self.scope, self.prefix = BindingScope(parent), qualified_name
        self.function = Function(qualified_name, self.file_path, node, self.scope)
        self.functions.append(self.function)
        self.in_class = False
        for argument in ast.iter_child_nodes(node.args):
            if isinstance(argument, ast.arg):
                self.scope.bind(argument.arg)
        self._visit_block(node.body)
        self.scope, self.prefix, self.function, self.in_class = previous

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Name(self, node):
        if isinstance(node.ctx, (ast.Store, ast.Del)):
            self.scope.bind(node.id)

    def visit_Global(self, node):
        for name in node.names:
            self.scope.bind(name)

    visit_Nonlocal = visit_Global

    def visit_ExceptHandler(self, node):
        if node.name:
            self.scope.bind(node.name)
        self.generic_visit(node)

    def visit_MatchAs(self, node):
        if node.name:
            self.scope.bind(node.name)
        self.generic_visit(node)

    visit_MatchStar = visit_MatchAs

    def visit_MatchMapping(self, node):
        if node.rest:
            self.scope.bind(node.rest)
        self.generic_visit(node)

    def visit_Lambda(self, node):
        # Keep anonymous-function calls out of the enclosing function.
        pass

    def visit_ListComp(self, node):
        previous = self.scope
        self.scope = BindingScope(previous)
        self.generic_visit(node)
        self.scope = previous

    visit_DictComp = visit_SetComp = visit_GeneratorExp = visit_ListComp

    def visit_Call(self, node):
        if self.function:
            self.function.calls.append((node, self.scope))
        self.generic_visit(node)

    def enclosing_functions(self, lines: set[int]):
        """Associate lines with definitions that contain them."""
        selected = {}
        # Preorder traversal lets nested functions take priority.
        for f in self.functions:
            for n in lines:
                if f.start <= n <= f.node.end_lineno:
                    selected[n] = f.name
        return set(selected.values()), sorted(lines - selected.keys())


def _resolve_target(call, scope):
    expr = call.func
    parts = []
    while isinstance(expr, ast.Attribute):
        parts.append(expr.attr)
        expr = expr.value
    if not isinstance(expr, ast.Name):
        return None, "target computed at runtime"
    v, error = scope.resolve_name(expr.id, call.lineno)
    if not v:
        return None, "object attribute with unresolved type" if parts else error
    if parts and v.kind == "definition":
        return None, "function attribute with no static target"
    if not parts and v.kind == "module":
        return None, "module used as a callable"
    return ".".join([v.target] + parts[::-1]), None


class CallGraph:
    """Second pass. Index edges by the function being called."""

    def __init__(self, indexes: dict[str, SourceIndex]):
        self.definitions = defaultdict(list)
        self.incoming = defaultdict(list)
        self.edges = []
        self.unresolved = []
        modules = defaultdict(list)
        for idx in indexes.values():
            modules[idx.module].append(idx)
            for f in idx.functions:
                self.definitions[f.name].append(f)

        for idx in indexes.values():
            for f in idx.functions:
                for call, scope in f.calls:
                    target, error = _resolve_target(call, scope)
                    if target:
                        defs = self.definitions.get(target, [])
                        if len(defs) != 1:
                            error = ("ambiguous definition" if defs else
                                    "external or unindexed target")
                        else:
                            target_index = indexes[defs[0].file_path]
                            if len(modules[target_index.module]) != 1:
                                error = "ambiguous module"
                            # Rebinding in the source module makes the import target uncertain.
                            elif defs[0].scope.parent is target_index.global_:
                                binding, _ = target_index.global_.resolve_name(defs[0].node.name)
                                if not binding or binding.target != target:
                                    error = "rebound or conditional target"
                    if len(self.definitions[f.name]) > 1:
                        error = "caller with an ambiguous definition"
                    record = {
                        "caller": f.name, "file": f.file_path, "line": call.lineno,
                        "expression": ast.unparse(call.func),
                    }
                    if error:
                        self.unresolved.append({**record, "reason": error})
                    else:
                        edge = {**record, "callee": target, "snippet": ast.unparse(call)}
                        self.edges.append(edge)
                        self.incoming[target].append((edge, call))

    def as_dict(self):
        return {
            "nodes": [f.as_dict() for defs in self.definitions.values() for f in defs],
            "edges": self.edges,
            "unresolved_calls": self.unresolved,
        }
