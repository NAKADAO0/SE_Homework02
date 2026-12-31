"""Apply a batch atomically, retaining untouched bytes and original line endings."""

from difflib import SequenceMatcher
import re

from se02.application import check_input
from se02.domain import ValidationError
from .archive import MAX_CONTEXT, MAX_TEXT, sensitive


def checked_text(value, *, limit, secret=None, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()) or len(value) > limit:
        raise ValidationError("文本缺失、为空或超出长度上限。")
    check_input(value, secret, "项目内容")
    if sensitive(value, secret):
        raise ValidationError("检测到疑似凭据，已停止处理。")
    return value


def keys(value, fields):
    if not isinstance(value, dict) or set(value) != set(fields):
        raise ValidationError("需要的字段为 " + "、".join(fields) + "。")


def _edit(text, edits, secret):
    if not isinstance(edits, list) or not 1 <= len(edits) <= 64:
        raise ValidationError("每个文件必须包含 1 至 64 个修改片段。")
    # Model text uses LF. Keep an offset table for original CRLF and mixed files.
    normalized, positions = [], []
    for match in re.finditer(r"\r\n?|\n|[^\r\n]", text):
        normalized.append("\n" if match[0] in ("\r\n", "\r") else match[0])
        positions.append(match.start())
    positions.append(len(text))
    view = "".join(normalized)
    newline = re.search(r"\r\n|\n|\r", text)
    sep = newline[0] if newline else "\n"
    spans = []
    for edit in edits:
        keys(edit, ("before", "after"))
        old, new = (checked_text(edit[k], limit=MAX_TEXT, secret=secret, empty=True)
                    .replace("\r\n", "\n").replace("\r", "\n") for k in ("before", "after"))
        start = view.find(old)
        if (not old and text) or start < 0 or view.find(old, start + 1) >= 0:
            raise ValidationError("before 片段必须逐字匹配当前文件中的唯一位置，必要时补充上下文。")
        if old == new:
            raise ValidationError("before 与 after 完全相同。")
        spans.append((positions[start], positions[start + len(old)], new.replace("\n", sep)))
    pieces, cursor = [], 0
    for start, end, new in sorted(spans):
        if start < cursor or (not text and len(spans) > 1):
            raise ValidationError("同一文件的修改片段不能重叠。")
        pieces.extend((text[cursor:start], new))
        cursor = end
    updated = "".join(pieces) + text[cursor:]
    checked_text(updated, limit=MAX_TEXT, secret=secret)
    if updated == text or len(updated.encode("utf-8")) > MAX_TEXT:
        raise ValidationError("没有有效修改，或修改后文件超过 64 KiB。")
    return updated


def apply_edits(current, changes, *, secret=None):
    if not isinstance(changes, list) or not 1 <= len(changes) <= len(current):
        raise ValidationError("需要至少一项修改，每个文件最多出现一次。")
    updated = {}
    for item in changes:
        keys(item, ("path", "reason", "edits"))
        path = item["path"]
        if not isinstance(path, str) or path not in current or path in updated:
            raise ValidationError("修改路径不在本次授权范围内或出现多次。")
        checked_text(item["reason"], limit=800, secret=secret)
        try:
            updated[path] = _edit(current[path], item["edits"], secret)
        except ValidationError as exc:
            raise ValidationError(f"{path} · {exc}") from None
    joined = current | updated
    if sum(len(s.encode("utf-8")) for s in joined.values()) > MAX_CONTEXT:
        raise ValidationError("修改后的上下文超过 128 KiB。")
    return joined


def file_delta(before: str, after: str) -> dict:
    """Number both sides independently. Include only three lines around each edit."""
    a, b = before.splitlines(keepends=True), after.splitlines(keepends=True)
    rows, added, removed, cursor = [], 0, 0, 0
    if a == b:
        return dict(rows=[], added=0, removed=0)
    # Cap quadratic matching for adversarial input; keep both full sources available.
    compact = max(len(a), len(b)) > 4000
    if compact:
        return dict(rows=[], added=len(b), removed=len(a), whole_file=True)
    for group in SequenceMatcher(None, a, b).get_grouped_opcodes(n=3):
        start = group[0][1]
        if start > cursor:
            rows.append(dict(kind="skip", count=start - cursor))
        for kind, i, j, k, end in group:
            if kind == "equal":
                for offset, line in enumerate(a[i:j]):
                    rows.append(dict(kind="same", old=i + offset + 1, new=k + offset + 1,
                                     text=line.rstrip("\r\n")))
            else:
                removed += j - i
                added += end - k
                for n in range(i, j):
                    rows.append(dict(kind="remove", old=n + 1, new=None, text=a[n].rstrip("\r\n")))
                for n in range(k, end):
                    rows.append(dict(kind="add", old=None, new=n + 1, text=b[n].rstrip("\r\n")))
            cursor = j
    if cursor < len(a):
        rows.append(dict(kind="skip", count=len(a) - cursor))
    return dict(rows=rows, added=added, removed=removed)
