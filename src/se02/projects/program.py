"""Link a small graph of pure Python functions inside the user's selected text.

Imports are names in this in-memory index. No submission module, default expression
or top-level statement is executed by Python.
"""

import ast
from dataclasses import dataclass, field
from inspect import Parameter, Signature

from se02.acceptance.interpreter import Frame
from se02.acceptance.suite import MAX_BYTES, scalar
from se02.acceptance.syntax import FUNCTIONS, Limit, Unsupported, validate_body
from .links import direct_call, imports, module_name

_RESERVED = FUNCTIONS | {"dict", "str", "int", "tuple", "float"}


def _literal(node):
    if isinstance(node, ast.Constant) and scalar(node.value):
        return node.value
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant) and type(node.operand.value) is int
            and scalar(-node.operand.value)):
        return -node.operand.value
    raise Unsupported


def _signature(fn):
    params = fn.args
    if (fn.decorator_list or getattr(fn, "type_params", None) or params.posonlyargs
            or params.vararg or params.kwarg or len(params.args) + len(params.kwonlyargs) > 4):
        raise Unsupported
    defaults = [None] * (len(params.args) - len(params.defaults)) + params.defaults
    items = []
    for kind, args, values in ((Parameter.POSITIONAL_OR_KEYWORD, params.args, defaults),
                               (Parameter.KEYWORD_ONLY, params.kwonlyargs, params.kw_defaults)):
        for arg, value in zip(args, values, strict=True):
            if arg.arg in _RESERVED or arg.arg.startswith("__"):
                raise Unsupported
            items.append(Parameter(arg.arg, kind, default=Parameter.empty if value is None else _literal(value)))
    return Signature(items)


@dataclass
class Module:
    functions: dict = field(default_factory=dict)
    constants: dict = field(default_factory=dict)
    bindings: dict = field(default_factory=dict)

    def define(self, group, name, value):
        if (name in _RESERVED or name.startswith("__") or name in self.functions
                or name in self.constants or name in self.bindings):
            raise Unsupported
        group[name] = value


class ProjectProgram:
    def __init__(self, files):
        self.files = files
        self.names = {p: module_name(p) for p in files if p.endswith(".py")}
        self.modules = {}
        self.resolved = {}

    def module(self, path, chain=()):
        if path in self.modules:
            return self.modules[path]
        if path is None or path not in self.names or path in chain:
            raise Unsupported
        source = self.files[path]
        if len(source.encode("utf8")) > MAX_BYTES or len(chain) >= 12:
            raise Limit
        tree = ast.parse(source.removeprefix("\ufeff"))
        if sum(1 for _ in ast.walk(tree)) > 1000:
            raise Limit
        module = Module()
        for node in tree.body[1 if ast.get_docstring(tree) is not None else 0:]:
            if isinstance(node, ast.FunctionDef):
                module.define(module.functions, node.name, (node, _signature(node)))
            elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                module.define(module.constants, node.targets[0].id, _literal(node.value))
            elif isinstance(node, (ast.ImportFrom, ast.Import)):
                if (isinstance(node, ast.ImportFrom) and not node.level and node.module == "__future__"
                        and all(n.name == "annotations" and not n.asname for n in node.names)):
                    continue
                for alias, dest, symbol in imports(path, node, self.names):
                    imported = self.module(dest, (*chain, path))
                    if symbol is not None and symbol not in imported.functions:
                        raise Unsupported
                    module.define(module.bindings, alias, (dest, symbol))
            else:
                raise Unsupported
        self.modules[path] = module
        return module

    def function(self, path, name):
        key = path, name
        if key in self.resolved:
            return self.resolved[key]
        module = self.module(path)
        if name not in module.functions:
            raise Unsupported
        fn, sig = module.functions[name]
        local = set(sig.parameters)
        local.update(n.id for n in ast.walk(fn) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
        # Reject shadowing instead of silently treating a local as a linked function.
        if local & (set(module.functions) | set(module.constants) | {a.split(".")[0] for a in module.bindings}):
            raise Unsupported
        linked = {}
        for call in (node for node in ast.walk(fn) if isinstance(node, ast.Call)):
            target = direct_call(call.func, module.bindings)
            if isinstance(call.func, ast.Name) and call.func.id in module.functions:
                target = path, call.func.id
            if target:
                linked[call] = target
        validate_body(fn, linked=linked)
        self.resolved[key] = fn, sig, module.constants, linked
        return self.resolved[key]


@dataclass
class Execution:
    """One shared budget for a whole call tree, including loops in nested helpers."""
    program: ProjectProgram
    inputs: list
    calls: list = field(default_factory=list)
    remaining: int = 10_000
    count: int = 0
    wrote: bool = False

    def frame(self, path, name, args, kwargs, depth=0):
        self.count += 1
        if depth >= 12 or self.count > 128:
            raise Limit
        fn, sig, constants, linked = self.program.function(path, name)
        site = dict(path=path, function=name[:128], line=fn.lineno)
        if site not in self.calls and len(self.calls) < 16:
            self.calls.append(site)
        bound = sig.bind(*args, **kwargs)
        bound.apply_defaults()
        return ProjectFrame(fn, self, constants | bound.arguments, depth, linked)


class ProjectFrame(Frame):
    def __init__(self, fn, execution, bindings, depth, linked):
        super().__init__(fn, execution.inputs, bindings=bindings)
        self.execution = execution
        self.depth = depth
        self.linked = linked

    def _step(self):
        self.execution.remaining -= 1
        if self.execution.remaining < 0:
            raise Limit

    def _write(self, target):
        if self.aliases_input(target):
            self.execution.wrote = True

    def run(self):
        value = super().run()
        self.wrote_input = self.execution.wrote
        return value

    def _call(self, node):
        if node not in self.linked:
            return super()._call(node)
        args = [self._expr(expr) for expr in node.args]
        kwargs = {kw.arg: self._expr(kw.value) for kw in node.keywords}
        return self.execution.frame(*self.linked[node], args, kwargs, self.depth + 1).run()
