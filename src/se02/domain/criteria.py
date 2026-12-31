"""Acceptance examples are data for static review. They are never evaluated as Python."""

from dataclasses import dataclass
from hashlib import sha256
import json
import keyword
from typing import Literal

from .base import Contract, identifier, text
from .errors import ValidationError


@dataclass(frozen=True, kw_only=True)
class AcceptanceCase(Contract):
    case_id: str
    kind: Literal["normal", "boundary", "error"]
    example: str
    expected: str

    def validate(self):
        identifier(self.case_id, "case_id")
        text(self.example, "example")
        text(self.expected, "expected")
        if max(len(self.example), len(self.expected)) > 500:
            raise ValidationError("acceptance examples and outcomes are limited to 500 characters")


@dataclass(frozen=True, kw_only=True)
class AcceptancePlan(Contract):
    task_id: str
    function_name: str
    cases: tuple[AcceptanceCase, ...]

    def validate(self):
        identifier(self.task_id, "task_id")
        if not self.function_name.isidentifier() or keyword.iskeyword(self.function_name):
            raise ValidationError("function_name must be a Python function name")
        if not 2 <= len(self.cases) <= 6:
            raise ValidationError("provide two to six acceptance cases")
        if not {"normal", "boundary"} <= {case.kind for case in self.cases}:
            raise ValidationError("normal and boundary cases are both required")
        if len({case.case_id for case in self.cases}) != len(self.cases):
            raise ValidationError("duplicate acceptance case ID")
        if len({case.example.strip() for case in self.cases}) != len(self.cases):
            raise ValidationError("duplicate acceptance input")

    def validate_for(self, task):
        if self.task_id != task.task_id:
            raise ValidationError("acceptance plan belongs to a different task")

    def digest(self) -> str:
        data = json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return sha256(data.encode("utf-8")).hexdigest()


@dataclass(frozen=True, kw_only=True)
class CaseAssessment(Contract):
    case_id: str
    status: Literal["met", "missed", "blocked"]
    reason: str
    line: int | None = None
    issue_id: str | None = None

    def validate(self):
        identifier(self.case_id, "case_id")
        text(self.reason, "reason")
        if len(self.reason) > 1000:
            raise ValidationError("assessment reason is too long")
        if self.status == "blocked":
            if self.line is not None:
                raise ValidationError("a blocked case has no source evidence")
        elif self.line is None or self.line < 1:
            raise ValidationError("case assessment requires a positive source line")
        if self.status == "met":
            if self.issue_id is not None:
                raise ValidationError("a satisfied case cannot cite a defect")
        else:
            identifier(self.issue_id, "issue_id")
