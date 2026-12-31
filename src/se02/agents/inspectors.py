"""Local read-only agents. Examine syntax trees without loading the submission."""

import ast
from collections import Counter

from se02.domain import ReviewIssue
from se02.domain.parallel import AgentSpec, Findings, ReviewInput


def _tree(source):
    try:
        return ast.parse(source.removeprefix("\ufeff"))
    except (SyntaxError, ValueError, RecursionError, OverflowError):
        return None


def _functions(tree):
    return [node for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and not node.name.startswith("_")]


def _signature(fn):
    args = fn.args
    defaults = tuple(ast.dump(value) if value is not None else None
                     for value in args.defaults + args.kw_defaults)
    return (type(fn), tuple(a.arg for a in args.posonlyargs), tuple(a.arg for a in args.args),
            args.vararg.arg if args.vararg else None, tuple(a.arg for a in args.kwonlyargs),
            args.kwarg.arg if args.kwarg else None, defaults)


class SignatureAgent:
    role = "signature"
    spec = AgentSpec(role=role, label="接口核对", description="对照初稿的公开函数，拦截参数、默认值或同步方式的意外变化。")

    def run(self, ctx: ReviewInput) -> Findings:
        def block(reason, lines=()):
            issue = ReviewIssue(issue_id="API", severity="blocker", description=reason,
                                suggestion="保持初稿公开函数的名称、参数、默认值和同步方式，修正函数体。")
            return ctx.result(self.role, reason, lines=lines, issues=(issue,))

        current = _tree(ctx.code.source)
        if current is None:
            return block("当前版本无法解析，不能确认公开函数的接口。")
        original = _tree(ctx.initial.source)
        if original is None:
            return ctx.result(self.role, "初稿无法解析，没有可供核对的接口基准。")
        before, now = _functions(original), _functions(current)
        if not before:
            return ctx.result(self.role, "初稿未声明顶层公开函数。")
        counts = Counter(fn.name for fn in now)
        index = {fn.name: fn for fn in now}
        broken = sorted({fn.name for fn in before if counts[fn.name] != 1
                         or _signature(fn) != _signature(index[fn.name])})
        if broken:
            names = "、".join(broken)[:360]
            lines = tuple(fn.lineno for fn in now if fn.name in broken)[:32]
            return block(f"初稿中的公开函数缺失、重复或调用签名改变。涉及 {names}。", lines)
        return ctx.result(self.role, f"已核对初稿的 {len(before)} 个公开函数，调用签名一致。",
                          lines=tuple(index[fn.name].lineno for fn in before)[:32])


class ComplexityAgent:
    role = "complexity"
    spec = AgentSpec(role=role, label="复杂度分析", description="定位循环、嵌套和分支，提供结构线索，不单凭计数驳回代码。")

    def run(self, ctx: ReviewInput) -> Findings:
        tree = _tree(ctx.code.source)
        if tree is None:
            return ctx.result(self.role, "源码无法解析，未生成结构统计。")
        stack = [(tree, 0)]
        loops, branches, deepest = 0, 0, 0
        lines = set()
        while stack:
            node, depth = stack.pop()
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                depth = 0
            if isinstance(node, (ast.If, ast.IfExp, ast.Match)):
                lines.add(node.lineno)
                branches += 1
            if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                count = len(node.generators)
                branches += sum(len(part.ifs) for part in node.generators)
            else:
                count = int(isinstance(node, (ast.For, ast.AsyncFor, ast.While)))
            if count:
                depth += count
                loops += count
                deepest = max(deepest, depth)
                lines.add(node.lineno)
            stack.extend((child, depth) for child in ast.iter_child_nodes(node))
        hint = "可检查内层是否重复扫描同一输入。" if deepest >= 2 else "调用成本需结合输入规模判断。"
        return ctx.result(self.role, f"循环 {loops} 处，语法嵌套最深 {deepest} 层，条件分支 {branches} 处。{hint}",
                          lines=sorted(lines)[:32])
