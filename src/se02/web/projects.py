"""Preview local files or a ZIP and send only the approved scope to the agents."""

from base64 import b64decode
from binascii import Error as Base64Error
from functools import partial
import json
from uuid import uuid4

from se02.domain import ProviderError, ValidationError
from se02.domain.base import utc_now
from se02.projects.acceptance import ProjectSuite
from se02.projects.archive import LIMITS, ProjectZip, digest, selection
from se02.projects.changes import checked_text, file_delta, keys
from se02.projects.example import DEMO_FILES, DEMO_TASK, ExampleProvider, sample, sample_acceptance
from se02.projects.routing import validate_options
from se02.projects.workflow import ProjectWorkflow
from .designer import DecisionInbox
from .errors import ApiError
from .project_store import ProjectStore


def _decode(value):
    if not isinstance(value, str) or len(value) > (LIMITS["archive"] + 2) // 3 * 4:
        raise ValidationError("上传文件合计不能超过 20 MiB。")
    try:
        return b64decode(value, validate=True)
    except (ValueError, Base64Error):
        raise ValidationError("上传内容无效，请重新选择文件。") from None


def _source(body, secret):
    if "uploads" not in body:
        raw = _decode(body["archive"])
        return ProjectZip.read(raw, secret=secret), digest(raw), "zip"
    uploads = body["uploads"]
    if not isinstance(uploads, list) or not 1 <= len(uploads) <= LIMITS["entries"]:
        raise ValidationError("请选择 1 至 2000 个文件。")
    parts = []
    for item in uploads:
        keys(item, ("path", "data"))
        parts.append((item["path"], _decode(item["data"])))
    project = ProjectZip.from_files(parts, secret=secret)
    # Bind the preview to the exact paths, order and contents, including unchecked resources.
    manifest = [[path, digest(data)] for path, data in parts]
    fingerprint = digest(json.dumps(manifest, separators=(",", ":")).encode("ascii"))
    return project, fingerprint, "single" if len(parts) == 1 else "multiple"


def _direct_label(project):
    first = next(iter(project.entries)).rsplit("/", 1)[-1]
    return first if len(project.entries) == 1 else f"{first} 等 {len(project.entries)} 个文件"


class ProjectJobs(ProjectStore):
    def __init__(self, root, settings):
        super().__init__(root)
        self.settings = settings
        self.decisions = DecisionInbox()

    def preview(self, body):
        try:
            keys(body, ("uploads",) if isinstance(body, dict) and "uploads" in body else ("archive",))
            archive, fingerprint, kind = _source(body, self.settings.api_key)
            files = archive.catalog()
            return dict(sha256=fingerprint, source_kind=kind, files=files, count=len(files), limits=LIMITS,
                        expanded=sum(item["size"] for item in files))
        except ValidationError as error:
            raise ApiError(400, str(error)) from None

    def prepare(self, body, provider_factory):
        try:
            if not isinstance(body, dict):
                raise ValidationError("无效的项目任务。")
            allowed = ("acceptance", "rule")
            if body.get("example") is not True:
                allowed += ("change_request",)
            optional = tuple(key for key in allowed if key in body)
            rule, change = body.get("rule", "progress"), body.get("change_request")
            validate_options(rule, change, self.settings.api_key)
            if body.get("example") is True:
                keys(body, ("example", *optional))
                raw = sample()
                archive, fingerprint, kind = ProjectZip.read(raw, secret=self.settings.api_key), digest(raw), "zip"
                name, task, files, additions, limit = "shop.zip", DEMO_TASK, list(DEMO_FILES), [], 1
                mode, model, provider_factory = "demo", "offline", ExampleProvider
            else:
                direct = isinstance(body, dict) and "uploads" in body
                source = ("uploads",) if direct else ("archive", "filename")
                keys(body, (*source, "sha256", "files", "task", "additions", "max_repairs", *optional))
                if provider_factory is None:
                    raise ApiError(400, "在线修改需要先配置模型和服务端密钥。")
                secret = self.settings.api_key
                if not direct:
                    name = checked_text(body["filename"], limit=180, secret=secret)
                    if (not name.lower().endswith(".zip") or any(c in name for c in "/\\:\r\n")
                            or name in (".zip", "..zip")):
                        raise ValidationError("请提供不含目录的 ZIP 文件名。")
                task = checked_text(body["task"], limit=6000, secret=secret)
                files, additions, limit = body["files"], body["additions"], body["max_repairs"]
                if type(limit) is not int or limit not in (0, 1, 2):
                    raise ValidationError("返工次数应为 0、1 或 2。")
                if not isinstance(additions, list):
                    raise ValidationError("新增文件清单无效。")
                for path in additions:
                    checked_text(path, limit=512, secret=secret)
                archive, fingerprint, kind = _source(body, secret)
                if direct:
                    name = _direct_label(archive)
                if body["sha256"] != fingerprint:
                    raise ValidationError("文件与预览不一致，请重新选择。")
                mode, model = "live", self.settings.model
            scope = selection(archive, files, additions)
            row = dict(id=uuid4().hex, created_at=utc_now().isoformat(), mode=mode, model=model,
                       filename=name, task=task, status="pending", input_sha256=fingerprint, source_kind=kind,
                       count=len(archive.catalog()), selected=len(files), additions=additions,
                       summary="等待开始", max_repairs=limit, repairs=0, files=[], steps=[], rule=rule)
            if change:
                row["change_request"] = change
            if "acceptance" in body or mode == "demo":
                raw_cases = body["acceptance"] if "acceptance" in body else sample_acceptance()
                suite = ProjectSuite.parse(raw_cases, scope, self.settings.api_key)
                row.update(acceptance=raw_cases, acceptance_sha256=suite.digest(), scope=list(scope))
            self.create(row)
            return row["id"], partial(self._execute, row, archive, scope, provider_factory)
        except ValidationError as error:
            raise ApiError(400, str(error)) from None

    def snapshot(self, ident):
        row = super().snapshot(ident)
        if row["status"] == "running":
            decision = self.decisions.view(ident)
            if decision:
                row["pending_decision"] = decision
        return row

    def answer(self, ident, body):
        try:
            keys(body, ("ticket", "choice"))
            self.decisions.answer(ident, body["ticket"], body["choice"])
            return {"id": ident}
        except ValidationError as error:
            raise ApiError(400, str(error)) from None

    def _execute(self, row, archive, scope, factory):
        def decide(version, route, files):
            changes = [dict(path=p, **file_delta(scope[p], text)) for p, text in files.items()
                       if scope[p] != text]
            return self.decisions.wait_for(row["id"], version, route | {"changes": changes})

        def progress(steps):
            row.update(status="running", steps=steps, summary="正在处理项目",
                       repairs=sum(step["role"] == "fixer" for step in steps))
            self.save(row)

        try:
            workflow = ProjectWorkflow(factory(), secret=self.settings.api_key)
            result = workflow.run(row["task"], scope, additions=row["additions"],
                                  max_repairs=row["max_repairs"], progress=progress, acceptance=row.get("acceptance"),
                                  rule=row["rule"], change_request=row.get("change_request"), decide=decide)
            self.finish(row, archive, scope, result)
            return
        except ValidationError as error:
            message = str(error)
        except ProviderError:
            message = "模型服务请求失败，请检查连接和配置后重试。"
        except Exception:
            message = "未能完成项目处理。请检查文件和本地存储。"
        row.update(status="failed", summary=message)
        try:
            self.save(row)
        except (ApiError, OSError, ValueError):
            with self.lock:
                self.records[row["id"]] = row
