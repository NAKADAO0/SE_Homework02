"""Operations on bounded plain values. No dynamic attribute lookup or user callables."""

import ast
import operator

from .suite import MAX_ITEMS, scalar
from .syntax import Limit, Unsupported

_MATH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
         ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
_COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le,
            ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a, b: a in b,
            ast.NotIn: lambda a, b: a not in b, ast.Is: operator.is_, ast.IsNot: operator.is_not}
_COLLECTION = (list, tuple, str, range, dict, set)


def bounded(value):
    if scalar(value):
        return value
    if type(value) not in _COLLECTION or len(value) > MAX_ITEMS:
        raise Limit
    if not all(map(scalar, value)) or (type(value) is dict and not all(map(scalar, value.values()))):
        raise Unsupported
    return value


def sequence(value):
    if type(value) not in (list, tuple, str, range, dict):
        raise Unsupported
    return value


def math(op, left, right):
    if type(left) is int and type(right) is int:
        return bounded(_MATH[type(op)](left, right))
    if isinstance(op, ast.Add) and type(left) is type(right) and isinstance(left, (str, list, tuple)):
        return bounded(left + right)
    raise Unsupported


def compare(op, left, right):
    if isinstance(op, (ast.Is, ast.IsNot)) and right is not None and type(right) is not bool:
        raise Unsupported
    return _COMPARE[type(op)](left, right)


def function(name, args):
    if name == "range":
        if not 1 <= len(args) <= 3 or not all(type(arg) is int for arg in args):
            raise Unsupported
        return bounded(range(*args))
    if name in {"list", "set"} and not args:
        return [] if name == "list" else set()
    if name in {"min", "max"}:
        if len(args) == 1:
            sequence(args[0])
        return (max if name == "max" else min)(*args)
    if len(args) != 1:
        raise Unsupported
    arg = args[0]
    if name == "len":
        return len(arg)
    if name == "bool":
        return bool(arg)
    if name == "abs" and type(arg) is int:
        return bounded(abs(arg))
    if name == "sorted" and type(arg) in _COLLECTION:
        return sorted(arg)
    fn = {"sum": sum, "list": list, "set": set, "all": all, "any": any}.get(name)
    if fn is None:
        raise Unsupported
    return bounded(fn(sequence(arg)))


def method(value, name, args, write):
    if name == "count" and isinstance(value, (list, tuple, str)) and len(args) == 1:
        return value.count(args[0])
    if name == "index" and isinstance(value, (list, tuple, str)) and 1 <= len(args) <= 3:
        return value.index(*args)
    if name == "copy" and type(value) in (dict, set, list) and not args:
        return value.copy()
    if name == "add" and type(value) is set and len(args) == 1 and scalar(args[0]):
        value.add(args[0])
        bounded(value)
        return None
    if type(value) is list:
        if name == "append" and len(args) == 1 and scalar(args[0]):
            if len(value) >= MAX_ITEMS:
                raise Limit
            write(value)
            value.append(args[0])
            return None
        if name == "pop" and len(args) <= 1:
            write(value)
            return value.pop(*args)
        if name in ("sort", "reverse") and not args:
            write(value)
            if name == "sort":
                value.sort()
            else:
                value.reverse()
            return None
    raise Unsupported
