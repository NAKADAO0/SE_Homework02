"""Local hints for common unsupported operations, independent of stored verdicts."""

import ast

from . import CaseResult
from .suite import MAX_BYTES


def _sequence(node):
    return isinstance(node, (ast.List, ast.Tuple, ast.ListComp)) or (
        isinstance(node, ast.Constant) and isinstance(node.value, str)
    )


def _message(node):
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return "本机验收不加载模块。请在单个函数中使用受支持的内置操作。"
    if isinstance(node, ast.BinOp):
        if isinstance(node.op, ast.Mult) and (_sequence(node.left) or _sequence(node.right)):
            return "乘法只支持整数。构造列表可用推导式或 append，维护栈可用 append 和 pop。"
        if isinstance(node.op, ast.Div):
            return "不支持浮点除法。只有需求明确向下取整时才可改用整除 //。"
    return None


def guidance(source: str, results: tuple[CaseResult, ...]) -> list[dict]:
    """Report candidate lines, never an execution trace or any source or case text."""
    if not any(row.reason == "unsupported" for row in results):
        return []
    try:
        if len(source.encode("utf-8")) > MAX_BYTES:
            return []
        tree = ast.parse(source.removeprefix("\ufeff"))
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return []
    hints = {}
    for node in ast.walk(tree):
        message = _message(node)
        if message:
            hints.setdefault(node.lineno, message)
    return [{"line": line, "message": hints[line]} for line in sorted(hints)[:3]]
