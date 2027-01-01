"""Immutable, private business cases. Only aggregated failure hints can reach an agent."""

from copy import deepcopy
from dataclasses import dataclass
import json
import keyword
import re

from se02.acceptance import check_case
from se02.acceptance.suite import MAX_BYTES, encode, supported
from se02.domain import ValidationError
from .archive import digest
from .changes import checked_text, keys
from .program import Execution, ProjectProgram


def _unique(pairs):
    values = dict(pairs)
    if len(values) != len(pairs):
        raise ValidationError("项目验收 JSON 含重复字段。")
    return values


def _identifier(name):
    return (isinstance(name, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,63}", name)
            and not keyword.iskeyword(name))


def _validate(data, scope):
    keys(data, ("targets",))
    targets = data["targets"]
    if not isinstance(targets, list) or not 1 <= len(targets) <= 8:
        raise ValidationError("项目验收需要 1 到 8 个函数目标。")
    seen, ids = set(), set()
    for row in targets:
        if not isinstance(row, dict):
            raise ValidationError("验收目标应为对象。")
        row.setdefault("preserve_args", True)
        row.setdefault("new_result", False)
        keys(row, ("path", "function", "cases", "preserve_args", "new_result"))
        path, name = row["path"], row["function"]
        if (not isinstance(path, str) or path not in scope or not path.endswith(".py")
                or not _identifier(name) or (path, name) in seen):
            raise ValidationError("请指定已选择的 Python 文件和唯一的函数目标。")
        seen.add((path, name))
        if type(row["preserve_args"]) is not bool or type(row["new_result"]) is not bool:
            raise ValidationError("preserve_args 和 new_result 必须是布尔值。")
        if not isinstance(row["cases"], list) or not row["cases"]:
            raise ValidationError("每个函数至少需要一条验收用例。")
        for case in row["cases"]:
            if not isinstance(case, dict):
                raise ValidationError("验收用例应为对象。")
            case.setdefault("kwargs", {})
            keys(case, ("id", "args", "kwargs", "expected"))
            ident, args, kwargs = case["id"], case["args"], case["kwargs"]
            if (not isinstance(ident, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", ident)
                    or ident in ids or len(ids) >= 24):
                raise ValidationError("总计最多 24 例，id 在整个项目中必须唯一。")
            ids.add(ident)
            if (not isinstance(args, list) or not isinstance(kwargs, dict) or len(args) + len(kwargs) > 4
                    or not all(map(_identifier, kwargs)) or not all(map(supported, args))
                    or not all(map(supported, kwargs.values())) or not supported(case["expected"])
                    or row["new_result"] and type(case["expected"]) is not list):
                raise ValidationError("每例最多 4 个位置或关键字参数，仅支持短字符串、整数、布尔、null 和一维列表。")


@dataclass(frozen=True)
class ProjectSuite:
    _raw: str

    @classmethod
    def parse(cls, raw, scope, secret=None):
        try:
            checked_text(raw, limit=MAX_BYTES, secret=secret)
            if len(raw.encode("utf8")) > MAX_BYTES:
                raise ValidationError("项目验收文件最多 16 KiB。")
            data = json.loads(raw, object_pairs_hook=_unique)
            _validate(data, scope)
            canonical = encode(data)
            checked_text(canonical, limit=MAX_BYTES, secret=secret)
            if len(canonical.encode("utf8")) > MAX_BYTES:
                raise ValidationError("规范化后的项目验收文件不能超过 16 KiB。")
        except ValidationError:
            raise
        except (ValueError, TypeError, RecursionError, OverflowError):
            raise ValidationError("请提供有效的项目验收 JSON 文本。") from None
        return cls(canonical)

    def to_dict(self):
        return json.loads(self._raw)

    def digest(self):
        return digest(self._raw.encode("utf8"))


def snapshot_digest(files):
    return digest(encode(files).encode("utf8"))


def _evaluate(program, target, case):
    item = deepcopy(case)
    path, function = target["path"], target["function"]
    execution = Execution(program, [*item["args"], *item["kwargs"].values()])

    def frame():
        return execution.frame(path, function, item["args"], item["kwargs"])

    try:
        result = check_case(frame, target, item)
    except SyntaxError:
        return dict(**case, path=path, function=function, status="blocked", reason="syntax", calls=[])
    details = dict(**case, path=path, function=function, status=result.status,
                   reason=result.reason, calls=execution.calls)
    if result.actual_json is not None:
        details["actual"] = json.loads(result.actual_json)
    return details


def private_findings(evidence):
    """Group failures without revealing holdout inputs, labels, expected or actual values."""
    groups = {}
    for case in evidence["cases"]:
        if case["status"] != "passed":
            key = case["path"], case["reason"]
            groups.setdefault(key, []).append(case)
    labels = {"mismatch": "返回值或类型不符", "mutation": "修改了输入", "alias": "复用了输入",
              "runtime": "调用或计算出错", "unsupported": "超出可求值范围", "limit": "超过求值限额",
              "syntax": "语法错误"}
    return [dict(path=path, kind=reason, identity=reason, case_ids=[c["id"] for c in cases],
                 affected=list(dict.fromkeys(v["path"] for c in cases for v in c["calls"])),
                 reason=f"独立业务验收有 {len(cases)} 项{labels[reason]}，请核对需求和调用链。")
            for (path, reason), cases in groups.items()]


def verify_delivery(row, files):
    """Recompute the private result from the actual output, independent of model messages."""
    final = row["steps"][-1]["acceptance"]
    suite = ProjectSuite.parse(row["acceptance"], files)
    expected = evaluate_project(files, suite)
    if (suite.digest() != row["acceptance_sha256"] or expected["status"] != "passed"
            or encode(expected) != encode(final)):
        raise ValueError("The delivered project does not match its business checks.")


def evaluate_project(files, suite, *, first=()):
    if suite is None:
        return dict(status="not_configured", passed=0, total=0, cases=[])
    program = ProjectProgram(files)
    checks = [(target, case) for target in suite.to_dict()["targets"] for case in target["cases"]]
    # Re-test previously failed cases first, without omitting the rest of the suite.
    order = {case["id"]: i for i, (_, case) in enumerate(checks)}
    checks.sort(key=lambda item: item[1]["id"] not in first)
    cases = [_evaluate(program, target, case) for target, case in checks]
    # Persist canonical order so independent download verification is reproducible.
    cases.sort(key=lambda case: order[case["id"]])
    passed = sum(c["status"] == "passed" for c in cases)
    status = "passed" if passed == len(cases) else "failed"
    if any(c["status"] == "blocked" for c in cases):
        status = "blocked"
    return dict(status=status, passed=passed, total=len(cases), cases=cases,
                suite_sha256=suite.digest(), source_sha256=snapshot_digest(files))
