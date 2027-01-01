"""Serialize incoming actions. Only offline comparison branches run concurrently."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
from threading import RLock
from uuid import uuid4

from se02 import __version__
from se02.agents import ReviewRegistry
from se02.application import DEMO_TASK, build_http_provider, check_input, parse_acceptance
from se02.comparison import LIMITS, comparison_report, run_parallel
from se02.config import Settings
from se02.domain import CodeArtifact, ExecutionEvent, Task, ValidationError
from .designer import DecisionInbox, compile_preview, job_plan, normalize_graph
from .errors import ApiError
from .projects import ProjectJobs
from .projection import completed_view, public_event
from se02.providers import MockProvider
from se02.providers.mock import SCENARIOS
from se02.workflow.recovery import load_recovery
from se02.workflow import Workflow, WorkflowConfig

INTERRUPTED = 'Server interrupted the run. Only a verified checkpoint can resume.'
ID = re.compile(r'[a-f0-9]{32}\Z')
TERMINAL = {'succeeded','failed','needs_attention'}


def _shared_bytes(path):
    """Allow core atomic replacement while UI reads snapshots on Windows."""
    if os.name == 'nt':
        import ctypes
        from ctypes import wintypes
        import msvcrt
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        create = kernel.CreateFileW
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        create.restype = wintypes.HANDLE
        handle = create(str(path), 0x80000000, 7, None, 3, 0x80, None)
        if handle == ctypes.c_void_p(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        with os.fdopen(descriptor, 'rb') as stream:
            value = stream.read(2 * 1024 * 1024 + 1)
    else:
        with path.open('rb') as stream:
            value = stream.read(2 * 1024 * 1024 + 1)
    if len(value)>2*1024*1024:
        raise ValueError('artifact too large')
    return value


class JobManager:
    def __init__(self, *, root='runs/web', settings=None, provider_factory=None, registry=None):
        self.registry = registry if registry is not None else ReviewRegistry()
        self.root = Path(root).resolve()
        self.settings = settings or Settings()
        self._secret = self.settings.api_key
        self._factory = provider_factory
        self._provider = (build_http_provider(self.settings)
                          if provider_factory is None and self.settings.has_http_settings else None)
        self._lock = RLock()
        self._jobs = {}
        self.decisions = DecisionInbox()
        self._active = self._closed = False
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix='se02-web')
        self._directory('ui_metadata').mkdir(parents=True, exist_ok=True)
        self._directory('artifacts').mkdir(parents=True, exist_ok=True)
        self.projects = ProjectJobs(self._directory("projects"), self.settings)
        self._restore()

    def _directory(self, *parts):
        candidate = self.root
        for part in parts:
            if not isinstance(part, str) or part in ('', '.', '..') or '/' in part or '\\' in part:
                raise ApiError(400, 'Unsafe artifact reference')
            candidate = candidate / part
            # Avoid resolving a live file: Windows realpath briefly opens it without
            # delete sharing and can block the core atomic state replacement.
            if candidate.is_symlink() or (hasattr(candidate, 'is_junction') and candidate.is_junction()):
                raise ApiError(400, 'Unsafe artifact reference')
        return candidate

    def safe(self, value):
        if isinstance(value, str):
            return value.replace(self._secret, '[REDACTED]') if self._secret else value
        if isinstance(value, list):
            return [self.safe(v) for v in value]
        if isinstance(value, dict):
            return {k:self.safe(v) for k,v in value.items()}
        return value

    def catalog(self):
        return self.safe({"agents": [spec.to_dict() for spec in self.registry.specs]})

    def config(self):
        return self.safe({'model':self.settings.model, 'live_available': self._provider is not None or self._factory is not None,
            'max_repairs': self.settings.max_repairs, 'version': __version__})

    def _save(self, job):
        target = self._directory('ui_metadata', job['id'] + '.json')
        temporary = self._directory('ui_metadata', job['id'] + '.tmp')
        temporary.write_text(json.dumps(self.safe(job), ensure_ascii=False), encoding='utf-8')
        os.replace(temporary, target)

    def _read_json(self, path):
        if path.stat().st_size > 2 * 1024 * 1024:
            raise ValueError('artifact too large')
        return json.loads(_shared_bytes(path).decode('utf-8'))

    def _restore(self):
        for path in self._directory('ui_metadata').glob('*.json'):
            if not ID.fullmatch(path.stem):
                continue
            try:
                job = self._read_json(self._directory('ui_metadata', path.name))
                required = {'id','title','task','mode','scenario','status','created_at','repair_count','current_node','core_run_id','error','result','max_repairs'}
                if not isinstance(job, dict) or type(job.get("with_analyst", False)) is not bool:
                    continue
                names = set(job) - {"with_analyst", "recovery", "comparison", "graph", "change_request",
                                    "acceptance", "acceptance_engine", "review_specs"}
                if "comparison" in job and (
                    not isinstance(job["comparison"], str) or not ID.fullmatch(job["comparison"])
                    or job.get("mode") != "mock" or job.get("task") != DEMO_TASK or "with_analyst" not in job
                    or "uploaded_source" in job or "recovery" in job
                ):
                    continue
                if "recovery" in job:
                    origin = job["recovery"]
                    if (not isinstance(origin, dict) or set(origin) != {"job", "run", "task"}
                            or any(not isinstance(v, str) or not ID.fullmatch(v) for v in origin.values())):
                        continue
                if names not in (required, required | {"filename", "uploaded_source"}) or job["id"] != path.stem:
                    continue
                if job['mode'] not in ('http','mock') or job['scenario'] not in SCENARIOS or job['status'] not in TERMINAL | {'pending','running'}:
                    continue
                if job['core_run_id'] is not None and not ID.fullmatch(job['core_run_id']):
                    continue
                Task(task_id=job['id'], description=job['task'])
                if type(job['repair_count']) is not int or not 0 <= job['repair_count'] <= 2 or type(job['max_repairs']) is not int or not 0 <= job['max_repairs'] <= 2:
                    continue
                if not isinstance(job['title'],str) or not isinstance(job['created_at'],str):
                    continue
                if 'uploaded_source' in job and (not isinstance(job['uploaded_source'],str)
                        or not isinstance(job['filename'],str) or len(job['uploaded_source'].encode('utf-8'))>32768):
                    continue
                job_plan(job, self._secret)
                # Stored references are never accepted as paths; derived artifacts use fixed names.
                job['result'] = None
                if job['status'] in ('running','pending'):
                    job.update(status='failed', error=INTERRUPTED)
                self._jobs[job['id']] = self.safe(job)
                self._save(job)
            except (OSError, ValueError, TypeError, RecursionError, ValidationError, ApiError):
                continue

    def runs(self):
        with self._lock:
            rows = []
            for job in sorted(self._jobs.values(), key=lambda item: item["created_at"], reverse=True):
                row = {key: job[key] for key in ("id", "title", "status", "mode", "scenario",
                                                "created_at", "repair_count", "max_repairs")}
                row["filename"] = job.get("filename")
                if "graph" in job:
                    row["designed"] = True
                if "comparison" in job:
                    row["comparison"] = job["comparison"]
                rows.append(row)
            return self.safe({"runs": rows})

    def _checkpoint(self, job):
        if job["status"] != "failed" or not job.get("core_run_id"):
            raise ApiError(400, "Only failed jobs with saved progress can resume")
        if job["mode"] == "http" and not self.config()["live_available"]:
            raise ApiError(400, "Configure the model before retrying an online job")
        try:
            task_id = job.get("recovery", {}).get("task", job.get("comparison", job["id"]))
            original_task = Task(task_id=task_id, description=job["task"])
            folder = self._artifact(job, "state.json").parent
            record, _ = load_recovery(folder, credential=self._secret, expected_task=original_task)
            plan = job_plan(job, self._secret)
            update = original_task.amended(job["change_request"]) if plan.amended else None
            if self.registry.select(tuple(s.role for s in plan.parallel_agents)) != plan.parallel_agents:
                raise ValidationError("Checkpoint requires the original registered reviewers")
            if (plan != record.metadata.plan or record.updated_task != update
                    or (plan.entry == "upload" and record.versions[0].source != job["uploaded_source"])):
                raise ValidationError("checkpoint differs from this job")
            if job["error"] != INTERRUPTED and record.state.status != job["status"]:
                raise ValidationError("unexpected checkpoint status")
            return {"job": job["id"], "run": record.state.run_id, "task": task_id}
        except (OSError, ValueError, TypeError, RecursionError, OverflowError):
            raise ApiError(400, "The checkpoint cannot be verified") from None

    def _retry(self, identifier):
        with self._lock:
            if not isinstance(identifier, str) or identifier not in self._jobs:
                raise ApiError(404, "Run not found")
            previous = deepcopy(self._jobs[identifier])
        origin = self._checkpoint(previous)
        # A retry removes the simulated outage. The original demonstration retains its failure.
        if previous["mode"] == "mock" and previous["scenario"] in {"call_failure", "repair_failure"}:
            previous["scenario"] = "repair_pass"
        previous.pop("comparison", None)
        previous["recovery"] = origin
        return self._enqueue(previous)

    def preview(self, body):
        try:
            return compile_preview(body, self.registry)
        except (ValidationError, TypeError, RecursionError) as error:
            message = str(error) if isinstance(error, ValidationError) else "无效的流程图。"
            raise ApiError(400, message) from None

    def submit_project(self, body):
        with self._lock:
            if self._closed:
                raise ApiError(503, "Worker closed")
            if self._active:
                raise ApiError(409, "已有工作流运行中，请在结束后提交。")
            factory = self._factory
            if factory is None and self._provider is not None:
                factory = self._configured_provider
            ident, execute = self.projects.prepare(body, factory)
            self._active = True
            self._executor.submit(self._run_project, execute)
            return {"id": ident}

    def _configured_provider(self):
        return self._provider

    def _run_project(self, execute):
        try:
            execute()
        finally:
            with self._lock:
                self._active = False

    def submit(self, body):
        if isinstance(body, dict) and set(body) == {"decide", "ticket", "choice"}:
            try:
                self.decisions.answer(body["decide"], body["ticket"], body["choice"])
                return {"id": body["decide"]}
            except ValidationError as error:
                raise ApiError(400, str(error)) from None
        if isinstance(body, dict) and "compare" in body:
            return self._compare(body)
        if isinstance(body, dict) and set(body) == {"resume"}:
            return self._retry(body["resume"])
        allowed = {"task", "mode", "scenario", "max_repairs", "filename", "source", "with_analyst",
                   "graph", "change_request", "acceptance"}
        if not isinstance(body, dict) or set(body) - allowed:
            raise ApiError(400,'Unknown request fields or invalid JSON object')
        if "graph" in body:
            try:
                body = normalize_graph(body, self.registry)
            except ValidationError as error:
                raise ApiError(400, str(error)) from None
        with_analyst = body.get("with_analyst", False)
        if type(with_analyst) is not bool:
            raise ApiError(400, "with_analyst must be a boolean")
        uploaded = 'filename' in body or 'source' in body
        if uploaded:
            filename, source = body.get('filename'), body.get('source')
            if (not isinstance(filename,str) or not re.fullmatch(r'[^/\\\x00-\x1f:]{1,120}\.py',filename,re.I)
                    or filename in ('.py','..py') or not isinstance(source,str) or not source.strip()
                    or len(source.encode('utf-8',errors='replace')) > 32768):
                raise ApiError(400,'Upload a nonempty UTF-8 .py file of at most 32 KiB')
            if body.get("mode", "http") != "http" or "scenario" in body or ("task" in body and not with_analyst):
                raise ApiError(400,'Uploaded files use the CLI HTTP model configuration only')
            try:
                check_input(source, self._secret, "File")
                check_input(filename, self._secret, "Filename")
            except ValidationError as error:
                raise ApiError(400, str(error)) from None
            if with_analyst:
                task = body.get("task")
                if not isinstance(task, str) or not task.strip():
                    raise ApiError(400, "Describe the expected function and behavior for the analyst")
            else:
                task = (f"审查上传的 Python 文件 {filename}。核对核心逻辑、边界条件和运行时异常。"
                        "用中文给出有依据的结论，修复时保留原有功能及公开接口。")
            body = dict(body, mode="http", task=task)
        mode, scenario = body.get('mode','mock'), body.get('scenario','direct_pass')
        repairs = body.get('max_repairs', self.settings.max_repairs)
        if not isinstance(mode,str) or not isinstance(scenario,str) or mode not in ('mock','http') or scenario not in SCENARIOS or type(repairs) is not int or not 0 <= repairs <= 2:
            raise ApiError(400,'Invalid mode, scenario or repair budget')
        supplied = body.get('task','')
        if not isinstance(supplied,str) or len(supplied)>10000:
            raise ApiError(400,'Task must be text of at most 10000 characters')
        description = DEMO_TASK if mode == 'mock' else supplied
        try:
            check_input(supplied, self._secret, "Task")
            Task(task_id='validation', description=description)
        except ValidationError as error:
            raise ApiError(400, str(error)) from None
        if mode == 'http' and not self.config()['live_available']:
            raise ApiError(400,'Real model is not configured; set server configuration and SE02_API_KEY')
        job = {"title": description.strip().splitlines()[0][:80], "task": description,
               "mode": mode, "scenario": scenario, "max_repairs": repairs}
        if with_analyst:
            job["with_analyst"] = True
        if uploaded:
            job.update(title=filename, filename=filename, uploaded_source=source)
        for key in ("graph", "change_request", "acceptance", "review_specs"):
            if key in body:
                job[key] = body[key]
        if "acceptance" in job:
            job["acceptance_engine"] = "bounded-python-v2"
        try:
            job_plan(job, self._secret)
        except ValidationError as error:
            raise ApiError(400, str(error)) from None
        return self._enqueue(job)

    def _compare(self, body):
        scenario = body.get("scenario", "repair_pass")
        analyst = body.get("with_analyst", False)
        if (body["compare"] is not True or set(body) - {"compare", "scenario", "with_analyst"}
                or type(analyst) is not bool or not isinstance(scenario, str) or scenario not in SCENARIOS):
            raise ApiError(400, "A comparison accepts only an offline scenario and optional analyst")
        group = uuid4().hex
        jobs = [
            {"comparison": group, "mode": "mock", "scenario": scenario, "with_analyst": analyst,
             "max_repairs": limit, "title": DEMO_TASK.splitlines()[0][:80], "task": DEMO_TASK}
            for limit in LIMITS
        ]
        self._schedule(jobs)
        return {"comparison": group}

    def comparison(self, group):
        if not isinstance(group, str) or not ID.fullmatch(group):
            raise ApiError(404, "Comparison not found")
        with self._lock:
            rows = [job for job in self._jobs.values() if job.get("comparison") == group]
            if len(rows) != len(LIMITS) or len({(j["scenario"], j["with_analyst"]) for j in rows}) != 1:
                raise ApiError(404, "Comparison not found or incomplete")
            identifiers = [job["id"] for job in rows]
        try:
            return comparison_report([self.snapshot(ident) for ident in identifiers])
        except ValidationError:
            raise ApiError(404, "Inconsistent comparison records") from None

    def _enqueue(self, job):
        self._schedule([job])
        return {"id": job["id"]}

    def _schedule(self, jobs):
        with self._lock:
            if self._closed:
                raise ApiError(503, "Worker closed")
            if self._active:
                raise ApiError(409, "A workflow is already running")
            # No task starts until every branch has an independent, persisted identity.
            created = []
            try:
                for job in jobs:
                    identifier = uuid4().hex
                    job.update(id=identifier, status="pending", created_at=datetime.now(timezone.utc).isoformat(),
                               repair_count=0, current_node=None, core_run_id=None, error=None, result=None)
                    for suffix in (".tmp", ".json"):
                        target = self._directory("ui_metadata", identifier + suffix)
                        if target.exists():
                            raise ApiError(500, "Job identifier collision")
                        created.append(target)
                    self._save(job)
            except (OSError, ApiError):
                for target in created:
                    target.unlink(missing_ok=True)
                raise ApiError(500, "Cannot persist UI job") from None
            self._jobs.update({job["id"]: job for job in jobs})
            self._active = True
            self._executor.submit(self._run_group, jobs)

    def _run_group(self, jobs):
        try:
            if len(jobs) == 1:
                self._execute(jobs[0]["id"])
            else:
                ids = {job["max_repairs"]: job["id"] for job in jobs}
                run_parallel(lambda limit: self._execute(ids[limit]))
        finally:
            with self._lock:
                self._active = False

    def _execute(self, identifier):
        try:
            with self._lock:
                job = self._jobs[identifier]
                job['status'] = 'running'
                self._save(job)
            provider = MockProvider(job['scenario']) if job['mode']=='mock' else self._factory() if self._factory else self._provider
            def event_callback(event):
                with self._lock:
                    job.update(core_run_id=event.run_id,current_node=event.node)
                    if event.node.startswith('repair_') and event.status != 'skipped':
                        job['repair_count'] = max(job['repair_count'],int(event.node.split('_')[1]))
                    self._save(job)
            plan = job_plan(job, self._secret)
            workflow = Workflow(provider, root=self._directory("artifacts", identifier), on_event=event_callback,
                                registry=self.registry,
                                decide=lambda report, code: self.decisions.wait(identifier, report, code))
            if "recovery" in job:
                origin = job["recovery"]
                folder = self._directory("artifacts", origin["job"], origin["run"])
                task = Task(task_id=origin["task"], description=job["task"])
                update = task.amended(job["change_request"]) if plan.amended else None
                result = workflow.resume(folder, credential=self._secret, expected_task=task,
                                         expected_plan=plan, expected_update=update)
            else:
                code = None
                if "uploaded_source" in job:
                    code = CodeArtifact(artifact_id="upload-" + identifier, version=1,
                                        source=job["uploaded_source"], explanation="Original uploaded Python source")
                result = workflow.run(
                    Task(task_id=job.get("comparison", identifier), description=job["task"]),
                    WorkflowConfig(max_repairs=plan.max_repairs, with_analyst=plan.with_analyst, graph=plan.graph,
                                   parallel_agents=tuple(s.role for s in plan.parallel_agents)),
                    initial_code=code, change_request=job.get("change_request"),
                    acceptance=parse_acceptance(job["acceptance"], self._secret) if "acceptance" in job else None,
                )
            with self._lock:
                job.update(core_run_id=result.state.run_id, status=result.state.status,repair_count=result.state.repair_count,
                    current_node=result.state.current_node,error='Workflow failed; inspect the timeline.' if result.state.error else None,
                    result={'status':result.state.status,'final_code_ref':result.final_code_ref,
                        'final_review_ref':result.final_review_ref,
                        'persistence_errors':['Artifact persistence failed.'] if result.persistence_errors else []})
                self._save(job)
        except Exception:
            with self._lock:
                self._jobs[identifier].update(status='failed',error='The workflow could not complete. Check server configuration and artifact storage.')
                try:
                    self._save(self._jobs[identifier])
                except (OSError, ApiError):
                    pass

    def _artifact(self, job, ref):
        core = job['core_run_id']
        if not core or not ID.fullmatch(core):
            raise ValueError('no core run')
        # refs only originate from fixed names below, never API parameters/metadata.
        return self._directory('artifacts',job['id'],core,*Path(ref).parts)

    def _active_events(self, job):
        """Read only complete journal lines while writers may still be publishing versions."""
        path = self._artifact(job, "events.jsonl")
        if not path.exists():
            return []
        rows = _shared_bytes(path).split(b"\n")[:-1]
        if len(rows) > 128:
            raise ValueError("Too many events")
        events = []
        for raw in rows:
            event = ExecutionEvent.from_dict(json.loads(raw.decode("utf-8")))
            if event.run_id != job["core_run_id"]:
                raise ValueError("Event belongs to a different run")
            events.append(public_event(event))
        return events

    def snapshot(self, identifier):
        if not ID.fullmatch(identifier):
            raise ApiError(404, "Run not found")
        with self._lock:
            if identifier not in self._jobs:
                raise ApiError(404, "Run not found")
            job = deepcopy(self._jobs[identifier])
        keys = ("id", "title", "task", "mode", "scenario", "status", "created_at",
                "repair_count", "max_repairs", "current_node", "error", "result")
        snapshot = {key: job[key] for key in keys}
        snapshot.update(with_analyst=job.get("with_analyst", False), criteria=None,
                        plan=None, workflow_version=None, filename=job.get("filename"),
                        inspection=None, events=[], versions=[], reviews=[], review=None,
                        messages=[], fixes=[], diff="", behavior=[], panels=[], has_acceptance="acceptance" in job)
        if "comparison" in job:
            snapshot["comparison"] = job["comparison"]
        for key in ("graph", "change_request", "acceptance"):
            if key in job:
                snapshot[key] = job[key]
        if job["status"] == "running":
            pending = self.decisions.view(identifier)
            if pending:
                snapshot["pending_decision"] = pending
        snapshot["can_resume"] = False
        if job["status"] == "failed":
            try:
                self._checkpoint(job)
                snapshot["can_resume"] = True
            except ApiError:
                pass
        if job["status"] == "failed" and job["result"] is None and job["error"] == INTERRUPTED:
            return self.safe(snapshot)
        try:
            if job["status"] not in TERMINAL:
                if job["core_run_id"]:
                    snapshot["events"] = self._active_events(job)
            elif job["core_run_id"]:
                folder = self._artifact(job, "state.json").parent
                snapshot.update(completed_view(folder, job))
            elif job["status"] != "failed":
                raise ValueError("Missing run identifier")
        except (OSError, ValueError, ApiError, TypeError, RecursionError, OverflowError):
            if job["status"] in TERMINAL:
                snapshot.update(status="failed", result=None, can_resume=False,
                                error="Stored artifacts are incomplete or invalid; download is unavailable.")
        return self.safe(snapshot)

    def download(self, identifier):
        snapshot = self.snapshot(identifier)
        if snapshot["has_acceptance"] and (not snapshot["behavior"] or snapshot["behavior"][-1]["status"] != "passed"):
            raise ApiError(409, "Independent functional checks must pass before download")
        if snapshot['status'] != 'succeeded' or not snapshot['versions'] or not snapshot['review'] or snapshot['review']['verdict']!='pass':
            raise ApiError(409,'Only a successfully completed run can be downloaded')
        return snapshot['versions'][-1]['source'].encode('utf-8')

    def close(self):
        with self._lock:
            self._closed = True
        self.decisions.close()
        self.projects.decisions.close()
        self._executor.shutdown(wait=True, cancel_futures=False)
