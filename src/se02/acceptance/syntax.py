"""Parse a single pure function. Never import a submission or produce bytecode."""

import ast

from .suite import MAX_BYTES, scalar


class Unsupported(Exception):
    """The program needs semantics outside the small interpreter."""


class Limit(Unsupported):
    """A fixed budget was exhausted."""


FUNCTIONS = frozenset({"len", "sum", "min", "max", "list", "set", "sorted", "range",
                       "enumerate", "reversed", "abs", "bool", "all", "any"})
CONSUMERS = {"list": list, "set": set, "sum": sum, "min": min, "max": max,
             "sorted": sorted, "any": any, "all": all}
_COMPREHENSIONS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp, ast.comprehension)
METHODS = frozenset({"add", "append", "index", "count", "pop", "reverse", "sort", "copy", "fromkeys"})
_TYPES = {"list", "int", "str", "bool", "set", "dict", "tuple", "float"}
_NODES = (
    ast.Return, ast.If, ast.For, ast.While, ast.Break, ast.Continue, ast.Pass, ast.Expr,
    ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Name, ast.Load, ast.Store,
    ast.List, ast.Set, ast.Dict, ast.Tuple, ast.Constant, ast.Subscript, ast.Slice,
    ast.Call, ast.Attribute, ast.UnaryOp, ast.UAdd, ast.USub, ast.Not, ast.BoolOp, ast.And, ast.Or,
    ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.FloorDiv, ast.Mod, ast.IfExp, ast.Compare,
    ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot,
)


def _annotation(node):
    if node is None:
        return
    if isinstance(node, ast.Name) and node.id in _TYPES:
        return
    if isinstance(node, ast.Constant) and (node.value is None or isinstance(node.value, str)):
        return
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in _TYPES:
        _annotation(node.slice)
        return
    raise Unsupported


def _check(node, depth, loops, comprehensions, parent=None, *, linked=()):
    if depth > 40:
        raise Limit
    if not isinstance(node, _NODES) and not (comprehensions and isinstance(node, _COMPREHENSIONS)):
        raise Unsupported
    if isinstance(node, ast.GeneratorExp):
        # A generator can only be consumed immediately. It never becomes a frame value.
        if not (isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name)
                and parent.func.id in CONSUMERS and parent.args == [node]):
            raise Unsupported
    if isinstance(node, ast.comprehension):
        if node.is_async or any(not isinstance(part, (ast.Name, ast.Store, ast.Tuple, ast.List))
                                for part in ast.walk(node.target)):
            raise Unsupported
    if isinstance(node, ast.Constant) and not scalar(node.value):
        raise Limit
    if isinstance(node, ast.Name) and (node.id.startswith("__") or
                                      isinstance(node.ctx, ast.Store) and node.id in FUNCTIONS | _TYPES):
        raise Unsupported
    if isinstance(node, ast.Attribute) and (node.attr not in METHODS or not isinstance(node.ctx, ast.Load)):
        raise Unsupported
    if isinstance(node, ast.Call) and node in linked:
        # The project interpreter resolves the callee statically. Validate every argument
        # with the same expression policy, including arguments nested inside other calls.
        names = [kw.arg for kw in node.keywords]
        if None in names or len(set(names)) != len(names) or len(names) + len(node.args) > 4:
            raise Unsupported
        for child in [*node.args, *(kw.value for kw in node.keywords)]:
            _check(child, depth + 1, loops, comprehensions, node, linked=linked)
        return
    if isinstance(node, ast.Call):
        if node.keywords or not (isinstance(node.func, ast.Attribute)
                                 or isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS):
            raise Unsupported
    if isinstance(node, (ast.Break, ast.Continue)) and not loops:
        raise Unsupported
    if isinstance(node, ast.AnnAssign):
        _annotation(node.annotation)
    if isinstance(node, (ast.For, ast.While)):
        if node.orelse:
            raise Unsupported
        loops += 1
    for child in ast.iter_child_nodes(node):
        _check(child, depth + 1, loops, comprehensions, node, linked=linked)


def validate_body(fn, *, linked=(), comprehensions=True):
    for arg in (*fn.args.args, *fn.args.kwonlyargs):
        _annotation(arg.annotation)
    _annotation(fn.returns)
    for statement in fn.body:
        _check(statement, 1, 0, comprehensions, linked=linked)


def parse(source: str, target: str, *, comprehensions: bool = True) -> ast.FunctionDef:
    if len(source.encode("utf-8")) > MAX_BYTES:
        raise Limit
    module = ast.parse(source.removeprefix("\ufeff"))
    if sum(1 for _ in ast.walk(module)) > 750:
        raise Limit
    body = module.body[1:] if ast.get_docstring(module) is not None else module.body
    if len(body) != 1 or not isinstance(body[0], ast.FunctionDef) or body[0].name != target:
        raise Unsupported
    fn = body[0]
    params = fn.args
    names = [arg.arg for arg in params.args]
    if (fn.decorator_list or getattr(fn, "type_params", None) or params.defaults
            or params.posonlyargs or params.vararg or params.kwarg or params.kwonlyargs
            or len(names) != len(set(names)) or len(names) > 4
            or set(names + [target]) & (FUNCTIONS | _TYPES)):
        raise Unsupported
    validate_body(fn, comprehensions=comprehensions)
    return fn
