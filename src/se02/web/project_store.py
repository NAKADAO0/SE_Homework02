"""Local project records. Only fixed artifact names live under a generated job id."""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
from threading import RLock
from zipfile import BadZipFile, ZipFile

from se02.projects.acceptance import verify_delivery
from se02.projects.archive import MAX_CONTEXT, MAX_SELECTION, MAX_TEXT, MAX_TOTAL, digest
from se02.projects.changes import file_delta
from .errors import ApiError

_ID = re.compile("[a-f0-9]{32}")
_ARTIFACTS = ("state.json", "delta.json", "project.zip")
_METADATA = 4 * 1024 * 1024
_UNAVAILABLE = "项目文件缺失或校验失败，下载已停用。"


def _encode(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode("utf-8")


def _safe_entry(path: Path):
    try:
        mode = path.lstat()
    except FileNotFoundError:
        return
    if (stat.S_ISLNK(mode.st_mode) or getattr(mode, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or (not stat.S_ISDIR(mode.st_mode) and not stat.S_ISREG(mode.st_mode))):
        raise ApiError(409, _UNAVAILABLE)


def _read(path, limit, checksum=None):
    _safe_entry(path)
    with path.open("rb") as f:
        size = os.fstat(f.fileno()).st_size
        if size > limit:
            raise ApiError(409, _UNAVAILABLE)
        data = f.read(size + 1)
    if len(data) != size or (checksum is not None and digest(data) != checksum):
        raise ApiError(409, _UNAVAILABLE)
    return data


def _check_download(path, size, checksum):
    """Stream file verification for status and diff requests."""
    _safe_entry(path)
    if type(size) is not int or not 0 < size <= 2 * MAX_TOTAL:
        raise ApiError(409, _UNAVAILABLE)
    hashed = sha256()
    remaining = size
    with path.open("rb") as stream:
        while remaining:
            piece = stream.read(min(remaining, 256 * 1024))
            if not piece:
                raise ApiError(409, _UNAVAILABLE)
            remaining -= len(piece)
            hashed.update(piece)
        if stream.read(1) or hashed.hexdigest() != checksum:
            raise ApiError(409, _UNAVAILABLE)


def _check_project_cases(row, package):
    final = row["steps"][-1]
    evidence = final.get("acceptance")
    if "acceptance" not in row and "acceptance_sha256" not in row:
        # Older projects have no evidence. A partially removed contract is not a legacy record.
        if evidence is not None and evidence["status"] != "not_configured":
            raise ValueError
        return
    if (not evidence or evidence["source_sha256"] != final["trace"]["source_sha256"]
            or evidence["status"] != "passed" or evidence["total"] != evidence["passed"]
            or not evidence["total"] or evidence["suite_sha256"] != row["acceptance_sha256"]):
        raise ValueError
    if not package:
        return
    scope = row["scope"]
    if not 1 <= len(scope) <= MAX_SELECTION or len(set(scope)) != len(scope):
        raise ValueError
    with ZipFile(BytesIO(package)) as archive:
        entries = [archive.getinfo(name) for name in scope]
        if (sum(f.file_size for f in entries) > MAX_CONTEXT or
                any(f.file_size > MAX_TEXT for f in entries)):
            raise ValueError
        files = {f.filename: archive.read(f).decode("utf-8-sig") for f in entries}
    verify_delivery(row, files)


class ProjectStore:
    def __init__(self, root):
        self.root = Path(root)
        _safe_entry(self.root)
        self.root.mkdir(exist_ok=True, parents=True)
        self.lock = RLock()
        self.records = {}
        for folder in self.root.iterdir():
            if not _ID.fullmatch(folder.name):
                continue
            try:
                path = self._folder(folder.name)
                sealed = json.loads(_read(path / "state.json", _METADATA))
                row = sealed["data"]
                if (row["id"] != folder.name or digest(_encode(row)) != sealed["sha256"]
                        or row["status"] not in {"pending", "running", "succeeded", "needs_attention", "failed"}):
                    continue
                if row["status"] in {"pending", "running"}:
                    row.update(status="failed", summary="服务已中断，请重新选择原始项目。")
                    self.save(row)
                self.records[row["id"]] = row
            except (ApiError, ValueError, OSError, TypeError, RecursionError, KeyError):
                continue

    def _folder(self, ident):
        if not isinstance(ident, str) or not _ID.fullmatch(ident):
            raise ApiError(404, "项目记录不存在。")
        _safe_entry(self.root)
        folder = self.root / ident
        _safe_entry(folder)
        return folder

    def create(self, row):
        self._folder(row["id"]).mkdir(mode=0o700)
        self.save(row)

    def save(self, row):
        ident = row["id"]
        payload = _encode({"sha256": digest(_encode(row)), "data": row})
        if len(payload) > _METADATA:
            raise ValueError("Record too large")
        with self.lock:
            folder = self._folder(ident)
            temporary = folder / "state.tmp"
            with temporary.open("xb") as stream:
                stream.write(payload)
            os.replace(temporary, folder / "state.json")
            self.records[ident] = deepcopy(row)

    def finish(self, row, archive, scope, result):
        items, details = [], []
        for path, before in scope.items():
            if path not in result.changes:
                continue
            after = result.changes[path]
            delta = file_delta(before, after)
            items.append(dict(path=path, added=delta["added"], removed=delta["removed"],
                              whole_file=delta.get("whole_file", False), reason=result.reasons[path],
                              kind="modified" if path in archive.entries else "added"))
            details.append(dict(path=path, before=before, after=after))
        info = _encode(details)
        if len(info) > _METADATA:
            raise ValueError("Source comparison too large")
        folder = self._folder(row["id"])
        with (folder / "delta.json").open("xb") as f:
            f.write(info)
        ready = dict(status=result.status, summary=result.summary, steps=result.steps, repairs=result.repairs,
                     files=items, delta_sha256=digest(info),
                     untouched=row["count"] - sum(f["kind"] == "modified" for f in items))
        if result.status == "succeeded":
            package = archive.export(result.changes, scope)
            with (folder / "project.zip").open("xb") as f:
                f.write(package)
            ready.update(download_sha256=digest(package), download_size=len(package))
        self.save(row | ready)

    def history(self):
        with self.lock:
            keys = ("id", "filename", "status", "created_at", "count", "mode", "model")
            rows = [{k: row[k] for k in keys} for row in self.records.values()]
        return {"projects": sorted(rows, key=lambda x: x["created_at"], reverse=True)}

    def _verified(self, ident, *, with_package=False):
        if not isinstance(ident, str) or ident not in self.records:
            raise ApiError(404, "项目记录不存在。")
        row = deepcopy(self.records[ident])
        details, package = [], None
        if row["status"] in ("succeeded", "needs_attention"):
            try:
                folder = self._folder(ident)
                sealed = json.loads(_read(folder / "state.json", _METADATA))
                if sealed["data"] != row or sealed["sha256"] != digest(_encode(row)):
                    raise ValueError
                details = json.loads(_read(folder / "delta.json", _METADATA, row["delta_sha256"]))
                if [d["path"] for d in details] != [d["path"] for d in row["files"]]:
                    raise ValueError
                if row["status"] == "succeeded":
                    final = row["steps"][-1]
                    if (not details or final["role"] != "reviewer" or final["model_verdict"] != "pass"
                            or final["status"] != "pass" or final["local"] or final.get("items")
                            or ("route" in final and final["route"]["target"] != "done")):
                        raise ValueError
                    if with_package:
                        package = _read(folder / "project.zip", 2 * MAX_TOTAL, row["download_sha256"])
                        if len(package) != row["download_size"]:
                            raise ValueError
                    else:
                        _check_download(folder / "project.zip", row["download_size"], row["download_sha256"])
                    _check_project_cases(row, package)
            except (ApiError, OSError, ValueError, TypeError, KeyError, IndexError, RecursionError,
                    BadZipFile, RuntimeError):
                row.update(status="failed", summary=_UNAVAILABLE, files=[], download_sha256=None)
                return row, [], None
        return row, details, package

    def snapshot(self, ident):
        with self.lock:
            return self._verified(ident)[0]

    def diff(self, ident, index):
        with self.lock:
            row, details, _ = self._verified(ident)
        if row["status"] == "failed":
            raise ApiError(409, _UNAVAILABLE)
        if type(index) is not int or not 0 <= index < len(details):
            raise ApiError(404, "没有这一项修改。")
        item = details[index]
        return item | file_delta(item["before"], item["after"])

    def download(self, ident):
        with self.lock:
            row, _, package = self._verified(ident, with_package=True)
        if row["status"] != "succeeded" or not package:
            raise ApiError(409, "通过复审并完成文件校验后才能下载完整项目。")
        return package

    def download_file(self, ident, index):
        """Read a changed member of the approved ZIP, never a caller-provided path."""
        with self.lock:
            row, details, package = self._verified(ident, with_package=True)
        if row["status"] != "succeeded" or not package:
            raise ApiError(409, "通过复审并完成文件校验后才能下载修改稿。")
        if type(index) is not int or not 0 <= index < len(details):
            raise ApiError(404, "没有这一项修改。")
        path = details[index]["path"]
        try:
            with ZipFile(BytesIO(package)) as archive:
                data = archive.read(path)
            if data.decode("utf-8-sig") != details[index]["after"]:
                raise ValueError
        except (BadZipFile, OSError, ValueError, KeyError, RuntimeError):
            raise ApiError(409, _UNAVAILABLE) from None
        return path.rsplit("/", 1)[-1], data

    def discard(self, ident):
        with self.lock:
            folder = self._folder(ident)
            if ident not in self.records:
                raise ApiError(404, "项目记录不存在。")
            if self.records[ident]["status"] in ("pending", "running"):
                raise ApiError(409, "正在处理的项目不能移除。")
            if folder.exists():
                entries = list(folder.iterdir())
                for path in entries:
                    _safe_entry(path)
                    if path.name not in (*_ARTIFACTS, "state.tmp") or not path.is_file():
                        raise ApiError(409, "项目目录含其他内容，已取消移除。")
                for path in entries:
                    path.unlink()
                folder.rmdir()
            del self.records[ident]
        return {"discarded": True}
