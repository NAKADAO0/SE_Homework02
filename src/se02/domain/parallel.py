"""Read-only ports on the review stage. Extensions cannot replace code or a primary verdict."""

from dataclasses import dataclass, replace
import json
from hashlib import sha256
from typing import Literal

from .base import Contract, identifier, text
from .criteria import AcceptancePlan
from .errors import ValidationError
from .graph import validate_parallel
from .models import CodeArtifact, ReviewIssue, ReviewReport, Task


@dataclass(frozen=True, kw_only=True)
class AgentSpec(Contract):
    role: str
    label: str
    description: str
    revision: str = "1"
    input_port: Literal["code"] = "code"
    output_port: Literal["findings"] = "findings"

    def validate(self):
        validate_parallel((self.role,))
        identifier(self.revision, "revision")
        for value, limit in ((self.label, 32), (self.description, 240)):
            text(value, "agent display text")
            if len(value) > limit or not value.isprintable():
                raise ValidationError("Invalid agent display text")


@dataclass(frozen=True, kw_only=True)
class ReviewInput(Contract):
    task: Task
    initial: CodeArtifact
    code: CodeArtifact
    criteria: AcceptancePlan | None = None

    def validate(self):
        if self.initial.version != 1 or (self.code.version == 1 and self.initial != self.code):
            raise ValidationError("Review input must retain the original version")
        if self.criteria:
            self.criteria.validate_for(self.task)

    @property
    def source_sha256(self):
        return sha256(self.code.source.encode("utf-8")).hexdigest()

    def result(self, role: str, summary: str, *, lines=(), issues=()) -> "Findings":
        return Findings(role=role, version=self.code.version, source_sha256=self.source_sha256,
                        summary=summary, lines=tuple(lines), issues=tuple(issues))


@dataclass(frozen=True, kw_only=True)
class Findings(Contract):
    role: str
    version: int
    source_sha256: str
    summary: str
    lines: tuple[int, ...] = ()
    issues: tuple[ReviewIssue, ...] = ()

    def validate(self):
        validate_parallel((self.role,))
        text(self.summary, "summary")
        if len(self.summary) > 1000 or len(self.lines) > 32 or len(self.issues) > 8:
            raise ValidationError("Parallel findings exceed the output limits")
        if len(set(self.lines)) != len(self.lines) or len({i.issue_id for i in self.issues}) != len(self.issues):
            raise ValidationError("Duplicate evidence lines or issue identifiers")
        if any(len(i.issue_id) > 64 or len(i.description) + len(i.suggestion) > 2048 for i in self.issues):
            raise ValidationError("Oversized parallel issue")

    def validate_for(self, ctx: ReviewInput, role: str):
        if self.role != role or self.version != ctx.code.version or self.source_sha256 != ctx.source_sha256:
            raise ValidationError("Parallel findings refer to a different role or artifact")
        lines = ctx.code.source.splitlines()
        if any(not 1 <= i <= len(lines) or not lines[i - 1].strip() for i in self.lines):
            raise ValidationError("Parallel findings must cite nonblank lines in this version")


@dataclass(frozen=True, kw_only=True)
class ReviewSpan(Contract):
    role: str
    start_ns: int
    end_ns: int

    def validate(self):
        if not 0 <= self.start_ns <= self.end_ns:
            raise ValidationError("Invalid review timing")


@dataclass(frozen=True, kw_only=True)
class ReviewPanel(Contract):
    """Original verdict and independent results, always in plan order."""

    reviewer: ReviewReport
    findings: tuple[Findings, ...]
    spans: tuple[ReviewSpan, ...]
    checksum: str

    @classmethod
    def collect(cls, ctx: ReviewInput, specs: tuple[AgentSpec, ...], suite_sha256: str | None,
                reviewer: ReviewReport, findings: tuple[Findings, ...], spans: tuple[ReviewSpan, ...]):
        reviewer.validate_criteria(ctx.code, ctx.criteria)
        if ctx.criteria and reviewer.criteria_sha256 != ctx.criteria.digest():
            raise ValidationError("Review does not retain the criteria digest")
        roles = tuple(spec.role for spec in specs)
        timing = ("reviewer",) + (("acceptance",) if suite_sha256 else ()) + roles
        if tuple(item.role for item in findings) != roles or tuple(x.role for x in spans) != timing:
            raise ValidationError("Parallel results do not match the selected roles")
        for role, item in zip(roles, findings, strict=True):
            item.validate_for(ctx, role)
        data = [ctx.to_dict(), [s.to_dict() for s in specs], suite_sha256, reviewer.to_dict(),
                [f.to_dict() for f in findings], [s.to_dict() for s in spans]]
        canonical = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return cls(reviewer=reviewer, findings=findings, spans=spans,
                   checksum=sha256(canonical.encode("utf-8")).hexdigest())

    def decision(self, base: ReviewReport) -> ReviewReport:
        """Only extend the existing review. A secondary opinion can never clear a failure."""
        merged = list(base.issues)
        used = {issue.issue_id for issue in merged}
        for item in self.findings:
            for issue in item.issues:
                prefix = f"{item.role}_{issue.issue_id}"
                candidate, suffix = prefix, 1
                while candidate in used:
                    suffix += 1
                    candidate = f"{prefix}_{suffix}"
                used.add(candidate)
                merged.append(replace(issue, issue_id=candidate))
        if len(merged) == len(base.issues):
            return base
        extra = len(merged) - len(base.issues)
        reject = base.verdict == "fail" or any(i.severity != "minor" for i in merged)
        return replace(base, verdict="fail" if reject else "pass", issues=tuple(merged),
                       summary=f"并行核对补充 {extra} 项意见。主审与功能验收结论见分项记录。")
