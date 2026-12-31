"""Read bounded ZIP members into memory. Archive paths are never used as disk paths."""

from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
from pathlib import PurePosixPath
import re
import stat
import struct
import unicodedata
import zipfile
import zlib

from se02.domain import ValidationError
from se02.domain.base import relative_ref

MAX_ARCHIVE = 20 * 1024 * 1024
MAX_TOTAL = 64 * 1024 * 1024
MAX_ENTRIES = 2000
MAX_TEXT = 64 * 1024
MAX_CONTEXT = 128 * 1024
MAX_SELECTION = 48
MAX_ADDITIONS = 12
LIMITS = dict(archive=MAX_ARCHIVE, expanded=MAX_TOTAL, entries=MAX_ENTRIES, text=MAX_TEXT,
              context=MAX_CONTEXT, selection=MAX_SELECTION, additions=MAX_ADDITIONS)

_CODE = frozenset(".py .pyi .js .jsx .ts .tsx .mjs .cjs .vue .svelte .html .css .scss .java .kt .kts "
                  ".c .cpp .h .hpp .cs .rs .go .rb .php .swift .scala .sql .lua .dart .r .sh .ps1".split())
_TEXT = _CODE | {".md", ".rst", ".txt", ".toml", ".ini", ".cfg", ".json", ".yaml", ".yml", ".xml"}
_LOCAL = {"node_modules", "__pycache__", "venv", "env", "site-packages", "vendor", "target", "dist", "build",
          "coverage", "secrets", "credentials", "keys", "id_rsa", "id_ed25519"}
_SENSITIVE = re.compile(r"(?:^|[_.-])(?:tokens?|passwords?|credentials?|secrets?|private[_-]?key|api[_-]?key)(?:$|[_.-])", re.I)
_KEY = re.compile(
    r"(?i)(?:\bsk-[a-z\d_-]{16,}|\bgh[pousr]_[a-z\d]{20,}|-----BEGIN [\w ]*PRIVATE KEY-----"
    r"|\b[a-z][a-z0-9+.-]*://[^\s/:@]{1,256}:[^\s/@]{1,512}@"
    r"|(?:password|passwd|api[_-]?key|client[_-]?secret|auth[_-]?token|access[_-]?token|secret[_-]?key"
    r"""|["'](?:token|secret))"""
    r"""["']?\s*[:=]\s*["'][^'"\r\n]{3,}["']|\bBearer\s+[A-Za-z0-9._~-]{12,})"""
)
_PLAIN_SETTING = re.compile(
    r"(?im)^[ \t]*(?:[-\w]*[_-])?(?:password|passwd|token|secret|api[_-]?key|private[_-]?key)"
    r"""[ \t]*[:=][ \t]*[^\s'"\x23]{3,}"""
)
BOM = b"\xef\xbb\xbf"


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def sensitive(text: str, secret: str | None = None) -> bool:
    return bool((secret and secret in text) or _KEY.search(text))


def _validate_path(path: str) -> str:
    if (not isinstance(path, str) or not path or len(path) > 512
            or any(unicodedata.category(c) in {"Cf", "Cc", "Cs"} for c in path)
            or len(path.encode("utf-8")) > 512):
        raise ValidationError("文件路径无效或过长。")
    normalized = unicodedata.normalize("NFKC", path)
    for name in (path, normalized):
        try:
            relative_ref(name)
        except ValidationError:
            raise ValidationError("项目只允许安全的相对路径，请检查目录、保留名称和特殊字符。") from None
        if any(len(part.encode("utf-8")) > 240 for part in name.split("/")) or name.count("/") > 40:
            raise ValidationError("项目路径的长度或深度超出限制。")
    return normalized.casefold()


def _validate_names(entries):
    files, directories, explicit = set(), set(), set()
    for path, is_dir in entries:
        key = _validate_path(path)
        if key in explicit or (key in directories and not is_dir):
            raise ValidationError("存在同名文件或目录冲突，请检查相对路径。")
        explicit.add(key)
        prefix = key
        while "/" in prefix:
            prefix = prefix.rpartition("/")[0]
            if prefix in files:
                raise ValidationError("文件与目录路径冲突。")
            directories.add(prefix)
        (directories if is_dir else files).add(key)


def local_reason(path: str, raw: bytes) -> str:
    name = PurePosixPath(path.casefold())
    if (any(part.startswith(".") or part in _LOCAL or _SENSITIVE.search(part) for part in name.parts)
            or name.name.endswith((".min.js", ".min.css", "-lock.json", ".lock", ".lock.yaml"))):
        return "配置、依赖或生成文件"
    if name.suffix not in _TEXT or b"\0" in raw:
        return "资源或其他文件"
    if len(raw) > MAX_TEXT:
        return "超过单文件上限"
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        return "非 UTF-8 文件"
    if name.suffix in {".yaml", ".yml", ".ini", ".cfg", ".toml", ".txt"} and _PLAIN_SETTING.search(text):
        return "疑似凭据"
    return "疑似凭据" if sensitive(text) or sensitive(path) else ""


def _check_credential(name, data, secret):
    if secret and (secret in name or secret.encode("utf-8") in data):
        raise ValidationError("项目包含当前服务凭据，请移除后重新提交。")


@dataclass(frozen=True)
class Member:
    name: str
    data: bytes
    directory: bool
    timestamp: tuple
    mode: int
    reason: str


@dataclass
class ProjectZip:
    entries: dict[str, Member]

    @classmethod
    def from_files(cls, files: list[tuple[str, bytes]], *, secret=None):
        """Keep all directly chosen files, including unselected assets, in input order."""
        if not 0 < len(files) <= MAX_ENTRIES:
            raise ValidationError("请选择 1 至 2000 个文件。")
        _validate_names((name, False) for name, _ in files)
        if sum(len(data) for _, data in files) > MAX_ARCHIVE:
            raise ValidationError("直接上传的文件合计不能超过 20 MiB。")
        entries = {}
        for name, data in files:
            if name.casefold().endswith(".zip"):
                raise ValidationError("ZIP 请单独上传，不能与其他文件混选。")
            _check_credential(name, data, secret)
            entries[name] = Member(name, data, False, (1980, 1, 1, 0, 0, 0), 0o644, local_reason(name, data))
        return cls(entries)

    @classmethod
    def read(cls, raw: bytes, *, secret=None):
        if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_ARCHIVE:
            raise ValidationError("请选择不超过 20 MiB 的非空 ZIP 文件。")
        result = {}
        try:
            with zipfile.ZipFile(BytesIO(raw)) as archive:
                infos = archive.infolist()
                if not 0 < len(infos) <= MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_TOTAL:
                    raise ValidationError("项目超过 2000 个条目或解压后超过 64 MiB。")
                _validate_names((i.orig_filename.removesuffix("/"), i.is_dir()) for i in infos)
                for info in infos:
                    directory = info.is_dir()
                    name = info.filename.removesuffix("/")
                    mode = info.external_attr >> 16
                    if (info.filename != info.orig_filename or info.flag_bits & 1
                            or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
                            or stat.S_IFMT(mode) not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                            or info.external_attr & 0x400 or (directory and info.file_size)):
                        raise ValidationError("只支持普通 ZIP 文件和目录，请移除加密项、链接或特殊条目。")
                    with archive.open(info) as stream:
                        data = stream.read(info.file_size + 1)
                    if len(data) != info.file_size:
                        raise ValidationError("ZIP 条目大小与目录不符。")
                    _check_credential(name, data, secret)
                    result[name] = Member(name, data, directory, info.date_time, mode & 0o777,
                                          "" if directory else local_reason(name, data))
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, OSError,
                UnicodeError, OverflowError, struct.error, zlib.error):
            raise ValidationError("无法读取 ZIP，请检查文件是否完整、使用标准压缩方式且未加密。") from None
        if not any(not item.directory for item in result.values()):
            raise ValidationError("压缩包不包含项目文件。")
        return cls(result)

    def catalog(self):
        return [{"path": p, "size": len(m.data), "editable": not m.reason, "reason": m.reason,
                 "code": PurePosixPath(p.lower()).suffix in _CODE}
                for p, m in self.entries.items() if not m.directory]

    def export(self, changes: dict[str, str], scope: dict[str, str]) -> bytes:
        if not changes or not changes.keys() <= scope.keys():
            raise ValidationError("未生成有效修改或修改超出了所选范围。")
        selection(self, [p for p in scope if p in self.entries], [p for p in scope if p not in self.entries])
        members = self.entries.copy()
        for path, text in changes.items():
            previous = members.get(path)
            if not isinstance(text, str) or text == scope[path]:
                raise ValidationError("文件没有实际修改。")
            data = text.encode("utf-8")
            if previous and previous.data.startswith(BOM):
                data = BOM + data
            if local_reason(path, data):
                raise ValidationError("修改结果包含无效内容、疑似凭据或超过文件大小限制。")
            members[path] = Member(path, data, False, previous.timestamp if previous else (1980, 1, 1, 0, 0, 0),
                                   previous.mode if previous else 0o644, "")
        if sum(len(m.data) for m in members.values()) > MAX_TOTAL:
            raise ValidationError("修改后项目超过解压大小上限。")
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as out:
            for item in members.values():
                info = zipfile.ZipInfo(item.name + ("/" if item.directory else ""), item.timestamp)
                info.create_system = 3
                if item.directory:
                    info.external_attr = ((stat.S_IFDIR | (item.mode or 0o755)) << 16) | 0x10
                else:
                    info.external_attr = (stat.S_IFREG | (item.mode or 0o644)) << 16
                out.writestr(info, item.data, compress_type=zipfile.ZIP_DEFLATED)
        output = buf.getvalue()
        with zipfile.ZipFile(BytesIO(output)) as checked:
            if len(checked.infolist()) != len(members) or any(
                    checked.read(m.name + ("/" if m.directory else "")) != m.data for m in members.values()):
                raise ValidationError("重新打包后内容核对失败。")
        return output


def selection(archive: ProjectZip, files: list[str], additions: list[str]) -> dict[str, str]:
    if (not isinstance(files, list) or not files or not isinstance(additions, list)
            or len(files) + len(additions) > MAX_SELECTION or len(additions) > MAX_ADDITIONS
            or not all(isinstance(p, str) for p in files + additions)
            or len(set(files)) != len(files) or len(archive.entries) + len(additions) > MAX_ENTRIES):
        raise ValidationError("至少选择一个现有文件。最多选择 48 个文件，其中新增文件最多 12 个。")
    context = {}
    for path in files:
        entry = archive.entries.get(path)
        if not entry or entry.reason or entry.directory:
            raise ValidationError("仅可选择项目中允许修改的文本文件。")
        context[path] = entry.data.decode("utf-8-sig")
    if additions:
        _validate_names([(m.name, m.directory) for m in archive.entries.values()] +
                        [(p, False) for p in additions])
        for path in additions:
            if local_reason(path, b""):
                raise ValidationError("新增文件只能使用允许修改的源码或文本路径。")
            context[path] = ""
    if sum(len(s.encode("utf-8")) for s in context.values()) > MAX_CONTEXT:
        raise ValidationError("所选文件内容合计超过 128 KiB，请缩小修改范围。其余文件将原样保留。")
    return context
