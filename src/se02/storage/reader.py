"""Read bounded, fixed-format files from a completed workflow directory."""

import json
from pathlib import Path
import re
import stat

from se02.domain import ValidationError

MAX_BYTES = 2 * 1024 * 1024
_LIMITS = {"messages.jsonl": 32, "events.jsonl": 128}
_ALLOWED = re.compile(
    r"(?:task|task_update|run|state|criteria|acceptance)\.json|code/v[1-3]\.(?:py|json)|reviews/review_[0-2]\.json"
    r"|(?:checks|parallel)/v[1-3]\.json|fixes/fix_v[23]\.json|messages/[a-f0-9]{32}\.json|(?:messages|events)\.jsonl"
)


def _unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValidationError("Duplicate JSON field")
        result[key] = value
    return result


def _invalid_constant(_):
    raise ValidationError("Non-finite JSON value")


def _object(raw: bytes) -> dict:
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique, parse_constant=_invalid_constant)
    except (ValueError, RecursionError, OverflowError):
        raise ValidationError("Invalid UTF-8 JSON artifact") from None
    if not isinstance(value, dict):
        raise ValidationError("Expected a JSON object")
    return value


def _regular(path: Path, *, directory: bool = False):
    info = path.lstat()
    matches = stat.S_ISDIR if directory else stat.S_ISREG
    if (not matches(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
        raise ValidationError("Expected a regular directory or file without links")
    if not directory and (info.st_size > MAX_BYTES or info.st_nlink > 1):
        raise ValidationError("Oversized or linked artifact")


class RunReader:
    """No creation, repair, model calls, code imports or path discovery."""

    def __init__(self, directory: str | Path):
        self.root = Path(directory).absolute()
        try:
            _regular(self.root, directory=True)
        except OSError:
            raise ValidationError("Run directory is missing or unreadable") from None

    def _path(self, ref: str) -> Path:
        if not isinstance(ref, str) or not _ALLOWED.fullmatch(ref):
            raise ValidationError("Unknown artifact reference")
        path = self.root / ref
        if path.parent != self.root:
            _regular(path.parent, directory=True)
        _regular(path)
        return path

    def exists(self, ref: str) -> bool:
        try:
            self._path(ref)
            return True
        except FileNotFoundError:
            return False
        except OSError:
            raise ValidationError("Cannot check artifact") from None

    def read(self, ref: str) -> bytes:
        try:
            with self._path(ref).open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
        except OSError:
            raise ValidationError("Artifact missing or unreadable") from None
        if len(raw) > MAX_BYTES:
            raise ValidationError("Artifact exceeds size limit")
        return raw

    def document(self, ref: str) -> dict:
        return _object(self.read(ref))

    def records(self, ref: str) -> list[dict]:
        if ref not in _LIMITS:
            raise ValidationError("Unknown journal")
        raw = self.read(ref)
        if not raw.endswith(b"\n") or raw.count(b"\n") > _LIMITS[ref]:
            raise ValidationError("Incomplete or oversized journal")
        return [_object(line) for line in raw[:-1].split(b"\n")]
