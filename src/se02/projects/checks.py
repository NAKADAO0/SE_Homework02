"""Static checks over the selected snapshot. Never import or execute a submitted module."""

import ast
from dataclasses import dataclass
from inspect import Parameter, Signature
import json
from pathlib import PurePosixPath
import tomllib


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
    name: tuple
    tree: ast.Module
    exports: dict
    dynamic: bool

    @classmethod
    def parse(cls, path, text):
        tree = ast.parse(text)
        # Syntax such as a repeated keyword or a top-level return survives AST parsing.
        # Validate the module without running the resulting code.
        compile(tree, "<project>", "exec", dont_inherit=True)
        parts = PurePosixPath(path).with_suffix("").parts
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
        return cls(parts[:-1] if parts[-1] == "__init__" else parts, tree, exports, dynamic)


def _resolve(modules, name, relative=0, caller=""):
    parts = tuple(name.split(".")) if name else ()
    if relative:
        parent = PurePosixPath(caller).parent.parts
        if relative > len(parent):
            return None
        parts = parent[:len(parent) + 1 - relative] + parts
    if not parts:
        return None
    matches = [path for path, mod in modules.items()
               if (mod.name == parts if relative else mod.name[-len(parts):] == parts)]
    return matches[0] if len(matches) == 1 else None


def _dependencies(path, module, modules):
    """Check explicit imports and direct, unambiguous calls with known arity."""
    imported, aliases = {}, {}
    for node in module.tree.body:
        if isinstance(node, ast.ImportFrom):
            dest = _resolve(modules, node.module, node.level, path)
            for item in node.names:
                if item.name == "*":
                    continue
                name = item.asname or item.name
                nested = _resolve(modules, ".".join(filter(None, (node.module, item.name))), node.level, path)
                if nested:
                    aliases[name] = nested
                elif dest:
                    target = modules[dest]
                    if item.name not in target.exports and not target.dynamic:
                        yield f"{dest} 中未找到导入的 {item.name}。"
                    else:
                        imported[name] = (dest, item.name)
        elif isinstance(node, ast.Import):
            for item in node.names:
                dest = _resolve(modules, item.name)
                if dest:
                    aliases[item.asname or item.name] = dest
    for call in ast.walk(module.tree):
        if not isinstance(call, ast.Call) or any(isinstance(a, ast.Starred) for a in call.args):
            continue
        if any(kw.arg is None for kw in call.keywords):
            continue
        fn = call.func
        if isinstance(fn, ast.Name) and fn.id in imported:
            dest, name = imported[fn.id]
        elif isinstance(fn, ast.Attribute):
            pieces, parent = [], fn.value
            while isinstance(parent, ast.Attribute):
                pieces.append(parent.attr)
                parent = parent.value
            if not isinstance(parent, ast.Name):
                continue
            alias = ".".join([parent.id, *reversed(pieces)])
            if alias not in aliases:
                continue
            dest, name = aliases[alias], fn.attr
            if name not in modules[dest].exports and not modules[dest].dynamic:
                yield f"{dest} 中未找到调用的 {name}。"
        else:
            continue
        signature = modules[dest].exports.get(name)
        if signature is not None:
            try:
                signature.bind(*([None] * len(call.args)), **{kw.arg: None for kw in call.keywords})
            except TypeError:
                yield f"调用 {dest} 的 {name} 时，实参与函数签名不匹配。"


def _reject_constant(_):
    raise ValueError("Non-standard JSON constant")


def _scan(files):
    parsed, issues = {}, set()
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
            issues.add((path, f"{location}无法解析，请检查 {ext} 语法。"))
    for path, module in parsed.items():
        issues.update((path, reason) for reason in _dependencies(path, module, parsed))
    return issues


def integration_checks(original, updated):
    before = _scan(original)
    issues = _scan(updated)
    return [{"path": p, "reason": message} for p, message in sorted(issues)
            if (p, message) not in before or original.get(p) != updated.get(p)][:20]
