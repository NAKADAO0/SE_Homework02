"""Static checks over the selected snapshot. Never import or execute a submitted module."""

import ast
from dataclasses import dataclass
from inspect import Parameter, Signature
import json
from pathlib import PurePosixPath
import tomllib

from .links import direct_call, imports, is_test_path, module_name


def _signature(node):
    if node.decorator_list:
        return None
    args = node.args
    params = []
    positional = args.posonlyargs + args.args
    for i, arg in enumerate(positional):
        kind = Parameter.POSITIONAL_ONLY if i < len(args.posonlyargs) else Parameter.POSITIONAL_OR_KEYWORD
        optional = i >= len(positional) - len(args.defaults)
        params.append(Parameter(arg.arg, kind, default=None if optional else Parameter.empty))
    if args.vararg:
        params.append(Parameter(args.vararg.arg, Parameter.VAR_POSITIONAL))
    for arg, default in zip(args.kwonlyargs, args.kw_defaults):
        params.append(Parameter(arg.arg, Parameter.KEYWORD_ONLY,
                                default=Parameter.empty if default is None else None))
    if args.kwarg:
        params.append(Parameter(args.kwarg.arg, Parameter.VAR_KEYWORD))
    return Signature(params)


@dataclass
class _Module:
    tree: ast.Module
    exports: dict
    dynamic: bool

    @classmethod
    def parse(cls, path, text):
        tree = ast.parse(text)
        # Syntax such as a repeated keyword or a top-level return survives AST parsing.
        # Validate the module without running the resulting code.
        compile(tree, "<project>", "exec", dont_inherit=True)
        exports, dynamic = {}, False
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                exports[node.name] = _signature(node)
                dynamic |= node.name == "__getattr__"
            elif isinstance(node, ast.ClassDef):
                exports[node.name] = None
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                for name in node.targets if isinstance(node, ast.Assign) else [node.target]:
                    if isinstance(name, ast.Name):
                        exports[name.id] = None
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for item in node.names:
                    dynamic |= item.name == "*"
                    exports[item.asname or item.name.split(".")[0]] = None
        return cls(tree, exports, dynamic)


@dataclass
class Inspection:
    findings: list
    links: list


def _expecting_type_error(path, tree):
    """Only the direct, single call of a unittest TypeError check is a negative example."""
    if not is_test_path(path) or not any(
        isinstance(node, ast.Import) and any(i.name == "unittest" and not i.asname for i in node.names)
        for node in tree.body
    ):
        return
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef) or not any(
            isinstance(base, ast.Attribute) and base.attr == "TestCase"
            and isinstance(base.value, ast.Name) and base.value.id == "unittest" for base in cls.bases
        ):
            continue
        for method in cls.body:
            if not isinstance(method, ast.FunctionDef) or not method.name.startswith("test"):
                continue
            for stmt in method.body:
                if not isinstance(stmt, ast.With) or len(stmt.items) != 1 or len(stmt.body) != 1:
                    continue
                guard, body = stmt.items[0].context_expr, stmt.body[0]
                if (isinstance(guard, ast.Call) and isinstance(guard.func, ast.Attribute)
                        and isinstance(guard.func.value, ast.Name) and guard.func.value.id == "self"
                        and guard.func.attr == "assertRaises" and len(guard.args) == 1
                        and isinstance(guard.args[0], ast.Name) and guard.args[0].id == "TypeError"
                        and isinstance(body, ast.Expr) and isinstance(body.value, ast.Call)):
                    yield body.value


def _dependencies(path, module, modules, names, definitions, inspection):
    """Bind direct calls to signatures and preserve evidence for each selected caller."""
    bindings = {}
    for node in module.tree.body:
        for alias, target, name in imports(path, node, names):
            if not target or name == "*":
                continue
            dest = modules[target]
            if name and name not in dest.exports and not dest.dynamic:
                inspection.findings.append(dict(path=path, line=node.lineno, kind="import",
                                                target=target, symbol=name[:128],
                                                reason=f"{target} 中未找到导入的 {name[:128]}。"))
            else:
                bindings[alias] = target, name

    expected = set(_expecting_type_error(path, module.tree))
    for call in ast.walk(module.tree):
        if not isinstance(call, ast.Call):
            continue
        reference = direct_call(call.func, bindings)
        if not reference:
            continue
        target, name = reference
        dest = modules[target]
        signature = dest.exports.get(name)
        status, problem = "unknown", None
        keywords = [kw.arg for kw in call.keywords]
        if name not in dest.exports and not dest.dynamic:
            status, problem = "missing", f"{target} 中未找到调用的 {name[:128]}。"
        elif (signature is not None and None not in keywords
              and not any(isinstance(a, ast.Starred) for a in call.args)):
            try:
                signature.bind(*([None] * len(call.args)), **dict.fromkeys(keywords))
                status = "matched"
            except TypeError:
                if call in expected:
                    status = "expected_error"
                else:
                    status, problem = "mismatch", f"调用 {target} 的 {name[:128]} 时，实参与函数签名不匹配。"
        if problem:
            inspection.findings.append(dict(path=path, line=call.lineno, kind="interface",
                                            target=target, symbol=name[:128], reason=problem))
        inspection.links.append(dict(caller=path, line=call.lineno, target=target, name=name,
                                     definition=definitions.get((target, name)), signature=status,
                                     parameters=list(signature.parameters) if signature else [],
                                     positional=len(call.args), keywords=keywords))


def _reject_constant(_):
    raise ValueError("Non-standard JSON constant")


def inspect_sources(files):
    parsed = {}
    inspection = Inspection([], [])
    for path, text in files.items():
        ext = PurePosixPath(path).suffix.lower()
        try:
            if ext in {".py", ".pyi"}:
                parsed[path] = _Module.parse(path, text)
            elif ext == ".json":
                json.loads(text, parse_constant=_reject_constant)
            elif ext == ".toml":
                tomllib.loads(text)
        except (ValueError, SyntaxError, OverflowError, RecursionError) as exc:
            line = getattr(exc, "lineno", None)
            location = f"第 {line} 行" if line else "文件"
            inspection.findings.append(dict(path=path, line=line, kind="syntax",
                                            reason=f"{location}无法解析，请检查 {ext} 语法。"))
    names = {path: module_name(path) for path in parsed}
    definitions = {(path, node.name): node.lineno for path, module in parsed.items()
                   for node in module.tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
    for path, module in parsed.items():
        _dependencies(path, module, parsed, names, definitions, inspection)
    inspection.links.sort(key=lambda row: (row["caller"], row["line"], row["target"], row["name"]))
    return inspection


def inspect_candidate(original, updated, baseline):
    after = inspect_sources(updated)
    before = {(row["path"], row["reason"]) for row in baseline.findings}
    after.findings = [row for row in after.findings if original.get(row["path"]) != updated.get(row["path"])
                      or (row["path"], row["reason"]) not in before]
    return after


def integration_checks(original, updated):
    findings = inspect_candidate(original, updated, inspect_sources(original)).findings
    return [{"path": path, "reason": message} for path, message in
            sorted({(r["path"], r["reason"]) for r in findings})[:20]]
