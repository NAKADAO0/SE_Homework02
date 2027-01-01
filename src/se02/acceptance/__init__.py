"""Independent, bounded checks of small Python functions against user-supplied cases."""

from dataclasses import dataclass
from typing import Literal

from se02.domain.base import Contract
from .interpreter import Frame
from .suite import Suite, encode, supported
from .syntax import Limit, Unsupported, parse

__all__ = ["CaseResult", "Suite", "evaluate"]


@dataclass(frozen=True, kw_only=True)
class CaseResult(Contract):
    case_id: str
    status: Literal["passed", "failed", "error", "blocked"]
    reason: Literal["matched", "mismatch", "mutation", "alias", "runtime", "unsupported", "limit", "syntax"]
    actual_json: str | None = None


def check_case(frame_factory, data, item):
    def result(status, reason, actual=None):
        return CaseResult(case_id=item["id"], status=status, reason=reason, actual_json=actual)

    try:
        frame = frame_factory()
        value = frame.run()
        if not supported(value):
            raise Unsupported
        actual = encode(value)
        if len(actual.encode("utf-8")) > 4096:
            raise Limit
    except (Limit, RecursionError, OverflowError):
        return result("blocked", "limit")
    except Unsupported:
        return result("blocked", "unsupported")
    except (ArithmeticError, LookupError, TypeError, ValueError, RuntimeError):
        return result("error", "runtime")
    if data["preserve_args"] and frame.wrote_input:
        return result("failed", "mutation", actual)
    if data["new_result"] and frame.aliases_input(value):
        return result("failed", "alias", actual)
    # Canonical JSON keeps bool distinct from int, including inside arrays.
    if actual != encode(item["expected"]):
        return result("failed", "mismatch", actual)
    return result("passed", "matched", actual)


def evaluate(source: str, suite: Suite, *, engine="bounded-python-v2") -> tuple[CaseResult, ...]:
    if engine not in ("bounded-python-v1", "bounded-python-v2"):
        raise ValueError("Unknown acceptance engine")
    data = suite.to_dict()
    try:
        fn = parse(source, data["function"], comprehensions=engine == "bounded-python-v2")
    except (RecursionError, Limit, OverflowError):
        reason = "limit"
    except Unsupported:
        reason = "unsupported"
    except (SyntaxError, ValueError):
        reason = "syntax"
    else:
        return tuple(check_case(lambda row=item: Frame(fn, row["args"]), data, item) for item in data["cases"])
    return tuple(CaseResult(case_id=item["id"], status="blocked", reason=reason) for item in data["cases"])
