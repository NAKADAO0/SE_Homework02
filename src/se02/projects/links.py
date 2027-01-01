"""Resolve explicit Python imports inside a selected project, without importing it."""

import ast
from pathlib import PurePosixPath


def is_test_path(path):
    p = PurePosixPath(path)
    return (p.suffix == ".py" and (p.stem.startswith("test_") or p.stem.endswith("_test")
                                   or any(s in ("tests", "test") for s in p.parts[:-1])))


def module_name(path):
    parts = PurePosixPath(path).with_suffix("").parts
    return parts[:-1] if parts[-1] == "__init__" else parts


def resolve(modules, name, relative=0, caller=""):
    """An absolute import may have a unique source-root prefix, e.g. src/."""
    parts = tuple(name.split(".")) if name else ()
    if relative:
        parent = PurePosixPath(caller).parent.parts
        if relative > len(parent):
            return None
        parts = parent[:len(parent) + 1 - relative] + parts
    if not parts:
        return None
    matches = [path for path, mod in modules.items()
               if (mod == parts if relative else mod[-len(parts):] == parts)]
    return matches[0] if len(matches) == 1 else None


def imports(path, node, modules):
    """Yield bound name, file and optional symbol for each explicit import."""
    if isinstance(node, ast.Import):
        for item in node.names:
            yield item.asname or item.name, resolve(modules, item.name), None
    elif isinstance(node, ast.ImportFrom):
        dest = resolve(modules, node.module, node.level, path)
        for item in node.names:
            name = item.asname or item.name
            child = ".".join(filter(None, (node.module, item.name)))
            nested = resolve(modules, child, node.level, path)
            yield name, nested or dest, None if nested else item.name


def direct_call(fn, bindings):
    """Map an imported function or an attribute of an imported module to its definition."""
    if isinstance(fn, ast.Name):
        value = bindings.get(fn.id)
        return value if value and value[1] is not None else None
    if isinstance(fn, ast.Attribute):
        pieces, parent = [], fn.value
        while isinstance(parent, ast.Attribute):
            pieces.append(parent.attr)
            parent = parent.value
        if isinstance(parent, ast.Name):
            owner = ".".join([parent.id, *reversed(pieces)])
            target = bindings.get(owner)
            if target and target[1] is None:
                return target[0], fn.attr
    return None
