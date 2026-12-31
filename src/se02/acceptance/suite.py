"""A small, immutable, data-only test suite shared by all entry points."""

from dataclasses import dataclass
from hashlib import sha256
import json
from keyword import iskeyword
import re

from se02.domain import ValidationError

MAX_BYTES = 16 * 1024
MAX_ITEMS = 256
MAX_INT = 2**63 - 1


def encode(value) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def scalar(value) -> bool:
    return (value is None or type(value) is bool
            or (type(value) is int and -MAX_INT-1 <= value <= MAX_INT)
            or (type(value) is str and len(value) <= MAX_ITEMS))


def supported(value) -> bool:
    return scalar(value) or (type(value) is list and len(value) <= MAX_ITEMS and all(map(scalar, value)))


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValidationError("验收文件含重复字段。")
        result[key] = value
    return result


def _validate(data: dict):
    if (not isinstance(data, dict) or set(data) - {"function", "cases", "preserve_args", "new_result"}
            or not isinstance(data.get("function"), str)
            or not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_]{0,63}", data["function"])
            or iskeyword(data["function"])):
        raise ValidationError("请指定一个 Python 函数名和验收用例。")
    if type(data.setdefault("preserve_args", True)) is not bool or type(data.setdefault("new_result", False)) is not bool:
        raise ValidationError("preserve_args 和 new_result 必须是布尔值。")
    if not isinstance(data.get("cases"), list) or not 1 <= len(data["cases"]) <= 24:
        raise ValidationError("请提供 1 到 24 个验收用例。")
    seen = set()
    for case in data["cases"]:
        if (not isinstance(case, dict) or set(case) != {"id", "args", "expected"}
                or not isinstance(case["id"], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", case["id"])
                or case["id"] in seen):
            raise ValidationError("每条用例需要唯一的 id、参数数组 args 和期望值 expected。")
        seen.add(case["id"])
        if (not isinstance(case["args"], list) or len(case["args"]) > 4
                or not all(map(supported, case["args"])) or not supported(case["expected"])):
            raise ValidationError("每例最多 4 个参数。值仅限 64 位整数、布尔、短字符串、null 和一维列表。")
        if data["new_result"] and type(case["expected"]) is not list:
            raise ValidationError("new_result 仅适用于返回新列表的函数。")


@dataclass(frozen=True, slots=True)
class Suite:
    """The canonical representation is immutable. Each reader gets fresh containers."""

    _json: str

    def __post_init__(self):
        try:
            if not isinstance(self._json, str):
                raise ValidationError("验收用例必须以 JSON 文本传入，请保留文件原文。")
            if len(self._json.encode("utf-8")) > MAX_BYTES:
                raise ValidationError("验收文件不能超过 16 KiB。")
            obj = json.loads(self._json, object_pairs_hook=_unique)
            _validate(obj)
            normalized = encode(obj)
            if len(normalized.encode("utf-8")) > MAX_BYTES:
                raise ValidationError("验收文件规范化后不能超过 16 KiB。")
        except ValidationError:
            raise
        except (ValueError, RecursionError, OverflowError):
            raise ValidationError("验收文件必须是 UTF-8 JSON。") from None
        object.__setattr__(self, "_json", normalized)

    @classmethod
    def parse(cls, raw: str) -> "Suite":
        return cls(raw)

    def to_dict(self) -> dict:
        return json.loads(self._json)

    def digest(self) -> str:
        return sha256(self._json.encode("utf-8")).hexdigest()
