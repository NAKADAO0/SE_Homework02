"""A fresh frame and step budget for each concrete input."""

import ast

from . import values
from .suite import MAX_ITEMS, scalar
from .syntax import CONSUMERS, Limit, Unsupported


class _Return(Exception):
    pass


class _Break(Exception):
    pass


class _Continue(Exception):
    pass


class Frame:
    def __init__(self, fn: ast.FunctionDef, args: list, *, bindings=None):
        self.body = fn.body
        self.names = (dict(zip((arg.arg for arg in fn.args.args), args, strict=True))
                      if bindings is None else dict(bindings))
        self.inputs = [arg for arg in args if type(arg) is list]
        self.wrote_input = False
        self.steps = 10_000

    def _step(self):
        self.steps -= 1
        if self.steps < 0:
            raise Limit

    def run(self):
        try:
            self._block(self.body)
        except _Return as result:
            return result.args[0]
        return None

    def aliases_input(self, value):
        return any(value is arg for arg in self.inputs)

    def _write(self, target):
        if self.aliases_input(target):
            self.wrote_input = True

    def _assign(self, target, value):
        if isinstance(target, ast.Name):
            self.names[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)):
            for child, item in zip(target.elts, values.sequence(value), strict=True):
                self._assign(child, item)
        elif isinstance(target, ast.Subscript) and not isinstance(target.slice, ast.Slice):
            dest = self._expr(target.value)
            key = self._expr(target.slice)
            if type(dest) not in (dict, list) or not scalar(value) or not scalar(key):
                raise Unsupported
            self._write(dest)
            dest[key] = value
            values.bounded(dest)
        else:
            raise Unsupported

    def _iterate(self, node):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id == "enumerate" and 1 <= len(node.args) <= 2:
                args = [self._expr(arg) for arg in node.args]
                return enumerate(values.sequence(args[0]), *args[1:])
            if node.func.id == "reversed" and len(node.args) == 1:
                return reversed(values.sequence(self._expr(node.args[0])))
        return values.sequence(self._expr(node))

    def _comprehension(self, node):
        """Share budgets and list identities while isolating comprehension variables."""
        clauses = node.generators
        first = self._iterate(clauses[0].iter)
        outer = self.names
        self.names = outer.copy()
        for clause in clauses:
            for name in ast.walk(clause.target):
                if isinstance(name, ast.Name):
                    self.names.pop(name.id, None)

        def items(index, iterable):
            clause = clauses[index]
            for item in iterable:
                self._step()
                self._assign(clause.target, item)
                if not all(self._expr(test) for test in clause.ifs):
                    continue
                if index + 1 < len(clauses):
                    yield from items(index + 1, self._iterate(clauses[index + 1].iter))
                elif isinstance(node, ast.DictComp):
                    yield self._expr(node.key), self._expr(node.value)
                else:
                    yield self._expr(node.elt)

        try:
            for count, item in enumerate(items(0, first), 1):
                if count > MAX_ITEMS:
                    raise Limit
                if isinstance(node, ast.DictComp):
                    if not all(map(scalar, item)):
                        raise Unsupported
                elif not scalar(item):
                    raise Unsupported
                yield item
        finally:
            self.names = outer

    def _collect(self, node, consumer):
        stream = self._comprehension(node)
        try:
            return values.bounded(consumer(stream))
        finally:
            stream.close()  # any/all can stop before the last item.

    def _loop_body(self, body):
        self._step()
        try:
            self._block(body)
        except _Continue:
            pass
        except _Break:
            return False
        return True

    def _block(self, statements):
        for node in statements:
            self._step()
            if isinstance(node, ast.Return):
                raise _Return(self._expr(node.value))
            elif isinstance(node, ast.Assign):
                result = self._expr(node.value)
                for target in node.targets:
                    self._assign(target, result)
            elif isinstance(node, ast.AnnAssign) and node.value is not None:
                self._assign(node.target, self._expr(node.value))
            elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
                left = self.names[node.target.id]
                if type(left) is list:
                    raise Unsupported  # in-place concatenation is not ordinary reassignment
                self._assign(node.target, values.math(node.op, left, self._expr(node.value)))
            elif isinstance(node, ast.If):
                self._block(node.body if self._expr(node.test) else node.orelse)
            elif isinstance(node, ast.For):
                for item in self._iterate(node.iter):
                    self._assign(node.target, item)
                    if not self._loop_body(node.body):
                        break
            elif isinstance(node, ast.While):
                while self._expr(node.test) and self._loop_body(node.body):
                    pass
            elif isinstance(node, ast.Break):
                raise _Break
            elif isinstance(node, ast.Continue):
                raise _Continue
            elif isinstance(node, ast.Expr):
                self._expr(node.value)
            elif not isinstance(node, ast.Pass):
                raise Unsupported

    def _expr(self, node):
        self._step()
        if node is None:
            return None
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            return self.names[node.id]
        if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp)):
            return self._collect(node, {ast.ListComp: list, ast.SetComp: set, ast.DictComp: dict}[type(node)])
        if isinstance(node, (ast.List, ast.Set, ast.Tuple)):
            make = {ast.List: list, ast.Set: set, ast.Tuple: tuple}[type(node)]
            return values.bounded(make(self._expr(item) for item in node.elts))
        if isinstance(node, ast.Dict):
            if None in node.keys:
                raise Unsupported
            return values.bounded({self._expr(k): self._expr(v) for k, v in zip(node.keys, node.values)})
        if isinstance(node, ast.Call):
            return self._call(node)
        if isinstance(node, ast.IfExp):
            return self._expr(node.body if self._expr(node.test) else node.orelse)
        if isinstance(node, ast.Subscript):
            items = self._expr(node.value)
            part = node.slice
            if isinstance(part, ast.Slice):
                return items[self._expr(part.lower):self._expr(part.upper):self._expr(part.step)]
            return items[self._expr(part)]
        if isinstance(node, ast.UnaryOp):
            value = self._expr(node.operand)
            if isinstance(node.op, ast.Not):
                return not value
            if type(value) is int:
                return values.bounded(-value if isinstance(node.op, ast.USub) else value)
        if isinstance(node, ast.BinOp):
            return values.math(node.op, self._expr(node.left), self._expr(node.right))
        if isinstance(node, ast.BoolOp):
            for operand in node.values:
                value = self._expr(operand)
                if bool(value) == isinstance(node.op, ast.Or):
                    break
            return value
        if isinstance(node, ast.Compare):
            left = self._expr(node.left)
            for op, right_node in zip(node.ops, node.comparators):
                right = self._expr(right_node)
                if not values.compare(op, left, right):
                    return False
                left = right
            return True
        raise Unsupported

    def _call(self, node):
        fn = node.func
        if isinstance(fn, ast.Name):
            if len(node.args) == 1 and isinstance(node.args[0], ast.GeneratorExp):
                return self._collect(node.args[0], CONSUMERS[fn.id])
            return values.function(fn.id, [self._expr(arg) for arg in node.args])
        if (fn.attr == "fromkeys" and isinstance(fn.value, ast.Name)
                and fn.value.id == "dict" and len(node.args) == 1):
            return values.bounded(dict.fromkeys(values.sequence(self._expr(node.args[0]))))
        owner = self._expr(fn.value)
        return values.method(owner, fn.attr, [self._expr(arg) for arg in node.args], self._write)
