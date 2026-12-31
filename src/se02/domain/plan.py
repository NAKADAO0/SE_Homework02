"""Pure review decisions. The policy never reads or writes a run directory."""

from dataclasses import dataclass, field
import re
from typing import Literal

from .base import Contract, identifier
from .errors import ValidationError
from .graph import FlowGraph, validate_parallel
from .parallel import AgentSpec
from .models import ReviewReport

Decision = Literal["repair", "succeeded", "needs_attention"]


@dataclass(frozen=True, slots=True)
class ReviewRound:
    version: int
    sender: Literal["user", "coder", "fixer"]
    can_repair: bool

    @property
    def review_node(self) -> str:
        # External artifacts use one-based versions and zero-based review indices.
        return f"review_{self.version - 1}"

    @property
    def repair_node(self) -> str | None:
        return f"repair_{self.version}" if self.can_repair else None

    def decide(self, report: ReviewReport) -> Decision:
        if report.artifact_version != self.version:
            raise ValidationError("review does not match the current round")
        if report.verdict == "pass":
            return "succeeded"
        return "repair" if self.can_repair else "needs_attention"


@dataclass(frozen=True, kw_only=True)
class RunPlan(Contract):
    """The bounded schedule. Provider retries never consume a repair slot."""

    entry: Literal["task", "upload"]
    max_repairs: Literal[0, 1, 2]
    review_checks: tuple[Literal["python_syntax", "custom"], ...] = ()
    schema_version: Literal[1] = 1
    with_analyst: bool = field(default=False, metadata={"omit_default": True})
    graph: FlowGraph | None = field(default=None, metadata={"omit_default": True})
    amended: bool = field(default=False, metadata={"omit_default": True})
    suite_sha256: str | None = field(default=None, metadata={"omit_default": True})
    parallel_agents: tuple[AgentSpec, ...] = field(default=(), metadata={"omit_default": True})
    acceptance_engine: Literal["bounded-python-v1", "bounded-python-v2"] = field(
        default="bounded-python-v1", metadata={"omit_default": True})

    def validate(self):
        names = tuple(spec.role for spec in self.parallel_agents)
        validate_parallel(names)
        if self.graph and self.graph.parallel_agents != names:
            raise ValidationError("The review branches do not match the graph")
        if self.suite_sha256 is None and self.acceptance_engine != "bounded-python-v1":
            raise ValidationError("An acceptance engine requires a suite")
        if self.suite_sha256 is not None and not re.fullmatch(r"[a-f0-9]{64}", self.suite_sha256):
            raise ValidationError("Invalid acceptance digest")
        if self.graph and (self.graph.max_repairs != self.max_repairs or self.graph.entry != self.entry
                           or ("analyst" in self.graph.intro) != self.with_analyst):
            raise ValidationError("Run settings and the graph must agree")
        if self.amended and not (self.graph and self.graph.can_amend):
            raise ValidationError("A change request requires coding before analysis")

    @property
    def intro(self):
        if self.graph:
            return self.graph.intro
        source = "upload" if self.entry == "upload" else "coder"
        return ("analyst", source) if self.with_analyst else (source,)

    def rounds(self) -> tuple[ReviewRound, ...]:
        first = "user" if self.entry == "upload" else "coder"
        return tuple(
            ReviewRound(version=index + 1, sender=first if index == 0 else "fixer",
                        can_repair=index < self.max_repairs)
            for index in range(self.max_repairs + 1)
        )


@dataclass(frozen=True, kw_only=True)
class RunMetadata(Contract):
    """The small, portable part of a run's configuration safe to show in history."""

    run_id: str
    workflow_version: str
    plan: RunPlan
    resumed_from: str | None = field(default=None, metadata={"omit_default": True})
    reused_nodes: tuple[str, ...] = field(default=(), metadata={"omit_default": True})

    def validate(self):
        identifier(self.run_id, "run_id")
        if self.resumed_from is not None:
            identifier(self.resumed_from, "resumed_from")
            if self.resumed_from == self.run_id:
                raise ValidationError("a run cannot resume itself")
        elif self.reused_nodes:
            raise ValidationError("reused nodes require a source run")
        parts = self.workflow_version.split(".")
        if len(parts) != 3 or not all(p.isascii() and p.isdecimal() for p in parts):
            raise ValidationError("workflow_version: expected major.minor.patch")
