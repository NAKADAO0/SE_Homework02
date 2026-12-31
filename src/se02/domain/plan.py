"""Pure review decisions. The policy never reads or writes a run directory."""

from dataclasses import dataclass, field
from typing import Literal

from .base import Contract, identifier
from .errors import ValidationError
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
