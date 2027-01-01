"""A small typed graph for review. Positions are presentation only, edges drive execution."""

from dataclasses import dataclass, field
import re
from typing import TYPE_CHECKING, Literal

from .base import Contract
from .errors import ValidationError

if TYPE_CHECKING:
    from .models import ReviewReport

Node = Literal["start", "analyst", "coder", "upload", "reviewer", "router", "fixer", "done", "manual"]
Port = Literal["next", "pass", "fail", "repair", "manual"]
Rule = Literal["always", "major", "blocker", "unmet", "progress", "ask"]
Choice = Literal["repair", "manual", "timeout"]
BehaviorChange = Literal["improved", "changed", "regressed", "stalled"]
Reason = Literal["passed", "budget", "automatic", "matched", "unmatched", "repeated",
                 "approved", "declined", "timeout", "improved", "changed", "regressed", "stalled"]
MESSAGES = {
    "passed": "审查通过，交付已核验的终稿。",
    "budget": "没有剩余修复次数，转人工处理。",
    "automatic": "审查退回，使用一次修复机会。",
    "matched": "符合自动修复条件，交给修复角色。",
    "unmatched": "未达到自动修复条件，转人工处理。",
    "repeated": "相同问题编号再次出现，停止重复修复。",
    "improved": "失败用例减少或求值障碍减轻，继续修复剩余问题。",
    "changed": "失败数量相同，但涉及的用例或失败类别已改变，继续修复。",
    "regressed": "失败用例增多或求值障碍加重，转人工处理。",
    "stalled": "失败用例及其类别均未变化，停止重复修复。",
    "approved": "已确认继续修复，修复后必须复审。",
    "declined": "已选择转人工处理，不再请求模型。",
    "timeout": "等待确认超时，转人工处理。",
}


def repair_choice(rule: Rule, *, choice: Choice | None, unmet: bool, severities: set[str],
                  repeated: bool, behavior_change: BehaviorChange | None) -> tuple[bool, str] | None:
    """Choose the repair port for an eligible rejection in either workbench."""
    if rule == "ask":
        if choice is None:
            return None
        reason = {"repair": "approved", "manual": "declined", "timeout": "timeout"}[choice]
        return choice == "repair", reason
    if rule == "progress":
        if behavior_change is not None:
            return behavior_change in ("improved", "changed"), behavior_change
        return not repeated, "repeated" if repeated else "matched"
    if rule == "always":
        return True, "automatic"
    if rule == "unmet":
        repair = unmet
    else:
        levels = {"blocker", "major"} if rule == "major" else {"blocker"}
        repair = not severities.isdisjoint(levels)
    return repair, "matched" if repair else "unmatched"


@dataclass(frozen=True, kw_only=True)
class Route(Contract):
    target: Literal["done", "manual", "fixer"]
    reason: Reason

    @property
    def choice(self) -> Choice | None:
        return {"approved": "repair", "declined": "manual", "timeout": "timeout"}.get(self.reason)

    @property
    def action(self):
        return {"done": "succeeded", "manual": "needs_attention", "fixer": "repair"}[self.target]


@dataclass(frozen=True, kw_only=True)
class GraphNode(Contract):
    id: Node
    x: int
    y: int

    def validate(self):
        if not (0 <= self.x <= 1032 and 0 <= self.y <= 512):
            raise ValidationError("节点超出画布范围，请重新摆放。")


@dataclass(frozen=True, kw_only=True)
class Edge(Contract):
    source: Node
    port: Port
    target: Node


_RESERVED = {"user", "workflow", "start", "analyst", "coder", "upload", "reviewer", "router",
             "fixer", "done", "manual", "code", "findings", "acceptance", "criteria", "task"}


def validate_parallel(roles: tuple[str, ...]) -> None:
    if len(roles) > 4 or len(set(roles)) != len(roles):
        raise ValidationError("最多可并行接入四个不同的核对角色。")
    if any(not re.fullmatch(r"[a-z][a-z0-9_]{0,31}", role) or role in _RESERVED for role in roles):
        raise ValidationError("核对角色标识无效或已占用。")


@dataclass(frozen=True, kw_only=True)
class FlowGraph(Contract):
    version: Literal[1]
    nodes: tuple[GraphNode, ...]
    edges: tuple[Edge, ...]
    max_repairs: Literal[0, 1, 2]
    rule: Rule
    parallel_agents: tuple[str, ...] = field(default=(), metadata={"omit_default": True})

    def target(self, source, port="next"):
        for edge in self.edges:
            if edge.source == source and edge.port == port:
                return edge.target
        raise ValidationError("输出端口没有连接，请补齐连线。")

    @property
    def intro(self) -> tuple[str, ...]:
        remaining = {node.id for node in self.nodes if node.id in ("analyst", "coder", "upload")}
        path = []
        current = self.target("start")
        while current != "reviewer":
            if current not in remaining:
                raise ValidationError("从开始依次连接初稿和可选的需求分析，再进入审查，不能回到前面的节点。")
            path.append(current)
            remaining.remove(current)
            current = self.target(current)
        if remaining:
            raise ValidationError("初稿和需求分析都必须接入首次审查前的路径。")
        return tuple(path)

    @property
    def entry(self):
        return "upload" if "upload" in self.intro else "task"

    @property
    def can_amend(self):
        return self.intro == ("coder", "analyst")

    @property
    def max_calls(self):
        """One logical request per role, excluding transport retries and local checks."""
        return len(self.intro) - int(self.entry == "upload") + 1 + self.max_repairs * 2

    def validate(self):
        validate_parallel(self.parallel_agents)
        names = {node.id for node in self.nodes}
        if len(names) != len(self.nodes):
            raise ValidationError("每种节点只能放置一个。")
        if not {"start", "reviewer", "done", "manual"} <= names:
            raise ValidationError("画布需要开始、审查、交付和人工处理节点。")
        if len(names & {"coder", "upload"}) != 1:
            raise ValidationError("请选择一种初稿来源，编码或载入源码。")
        if self.rule == "unmet" and "analyst" not in names:
            raise ValidationError("按验收用例分流需要先加入需求分析。")
        if not self.max_repairs and self.rule != "always":
            raise ValidationError("不允许修复时请移除分流条件。")
        if names & {"router", "fixer"} != ({"router", "fixer"} if self.max_repairs else set()):
            raise ValidationError("允许修复时需同时加入分流和修复节点，关闭修复时请移除这两个节点。")
        ports = {(edge.source, edge.port): edge.target for edge in self.edges}
        if len(ports) != len(self.edges):
            raise ValidationError("一个输出端口只能选择一个后继节点。")
        if any(e.source not in names or e.target not in names for e in self.edges):
            raise ValidationError("连线引用了画布外的节点。")
        intro = self.intro
        expected = {(name, "next"): target
                    for name, target in zip(("start", *intro), (*intro, "reviewer"), strict=True)}
        expected["reviewer", "pass"] = "done"
        expected["reviewer", "fail"] = "router" if self.max_repairs else "manual"
        if self.max_repairs:
            expected.update({("router", "manual"): "manual", ("router", "repair"): "fixer",
                             ("fixer", "next"): "reviewer"})
        if ports != expected:
            raise ValidationError("检查审查和分流出口。通过才能交付，退回后转人工或修复，修复后必须复审。")

    def route(self, report: "ReviewReport", previous: "ReviewReport | None" = None, *,
              choice: Choice | None = None, behavior_failed: bool = False,
              behavior_change: BehaviorChange | None = None) -> Route | None:
        """Resolve a real verdict. Only an eligible human gate may consume a new choice."""
        passed = report.verdict == "pass"
        exhausted = report.artifact_version > self.max_repairs
        if choice is not None and (passed or exhausted or self.rule != "ask" or
                                   choice not in ("repair", "manual", "timeout")):
            raise ValidationError("当前分支不能使用该人工选择。")
        exit_node = self.target("reviewer", "pass" if passed else "fail")
        if passed:
            return Route(target=exit_node, reason="passed")
        if exhausted:
            return Route(target="manual" if exit_node == "manual" else self.target(exit_node, "manual"),
                         reason="budget")
        before = {item.issue_id for item in previous.issues} if previous else set()
        pick = repair_choice(
            self.rule, choice=choice,
            unmet=behavior_failed or any(case.status in ("missed", "blocked") for case in report.assessments),
            severities={issue.severity for issue in report.issues},
            repeated=before == {item.issue_id for item in report.issues},
            behavior_change=behavior_change if previous is not None else None,
        )
        if pick is None:
            return None
        repair, reason = pick
        return Route(target=self.target(exit_node, "repair" if repair else "manual"), reason=reason)


def template(*, entry="task", analyst="before", limit=1, rule="always", parallel_agents=()) -> FlowGraph:
    """Canonical positions for a new canvas. User coordinates survive round trips unchanged."""
    if entry not in ("task", "upload") or analyst not in ("before", "after", "off"):
        raise ValidationError("未知的初稿来源或分析顺序。")
    intro = ["coder" if entry == "task" else "upload"]
    if analyst != "off":
        intro.insert(0 if analyst == "before" else 1, "analyst")
    positions = {"start": (24, 95), "reviewer": (662, 95), "done": (1000, 95),
                 "manual": (1000, 346)}
    for index, name in enumerate(intro):
        positions[name] = (230 + index * 215 if len(intro) == 2 else 336, 95)
    edges = [Edge(source=name, port="next", target=target)
             for name, target in zip(["start", *intro], [*intro, "reviewer"], strict=True)]
    edges += [Edge(source="reviewer", port="pass", target="done"),
              Edge(source="reviewer", port="fail", target="router" if limit else "manual")]
    if limit:
        positions.update(router=(662, 346), fixer=(336, 346))
        edges += [Edge(source="router", port="repair", target="fixer"),
                  Edge(source="router", port="manual", target="manual"),
                  Edge(source="fixer", port="next", target="reviewer")]
    nodes = tuple(GraphNode(id=name, x=x, y=y) for name, (x, y) in positions.items())
    return FlowGraph(version=1, nodes=nodes, edges=tuple(edges), max_repairs=limit, rule=rule,
                     parallel_agents=parallel_agents)
