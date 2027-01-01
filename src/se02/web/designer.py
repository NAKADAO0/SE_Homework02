"""Compile diagrams without scheduling work and mediate one live, version-bound decision."""
from math import ceil
from threading import Condition
from time import monotonic
from uuid import uuid4

from se02.application import check_input, parse_acceptance
from se02.domain import Task, ValidationError
from se02.domain.graph import FlowGraph, template
from se02.domain.plan import RunPlan
from se02.domain.parallel import AgentSpec


def parse_graph(data):
    if (not isinstance(data, dict) or not isinstance(data.get("nodes"), list)
            or not isinstance(data.get("edges"), list) or len(data["nodes"]) > 8 or len(data["edges"]) > 9):
        raise ValidationError("流程图最多包含 8 个节点和 9 条连线。")
    return FlowGraph.from_dict(data)


def compile_preview(payload, registry):
    if not isinstance(payload, dict):
        raise ValidationError("需要流程图或模板。")
    if set(payload) == {"graph"}:
        graph = parse_graph(payload["graph"])
    elif (set(payload) == {"template"} and isinstance(payload["template"], dict)
          and not set(payload["template"]) - {"entry", "analyst", "limit", "rule", "parallel_agents"}):
        graph = template(**payload["template"])
    else:
        raise ValidationError("未知的流程设置。")
    registry.select(graph.parallel_agents)
    return {"graph": graph.to_dict(), "intro": list(graph.intro), "can_amend": graph.can_amend,
            "max_calls": graph.max_calls, "entry": graph.entry}


def normalize_graph(body, registry):
    """Project only validated, portable graph fields. Never take model settings from a drawing."""
    graph = parse_graph(body["graph"])
    uploaded = "source" in body or "filename" in body
    if (graph.entry == "upload") != uploaded:
        raise ValidationError("流程图与初稿来源不符。")
    settings = {"max_repairs": graph.max_repairs, "with_analyst": "analyst" in graph.intro}
    if any(key in body and (type(body[key]) is not type(value) or body[key] != value)
           for key, value in settings.items()):
        raise ValidationError("流程图与修复上限或角色设置不符。")
    specs = registry.select(graph.parallel_agents)
    if specs:
        settings["review_specs"] = [s.to_dict() for s in specs]
    return dict(body, graph=graph.to_dict(), **settings)


def job_plan(job, credential=None):
    """Rebuild the execution contract for submission, restart and history inspection."""
    graph = parse_graph(job["graph"]) if "graph" in job else None
    suite = parse_acceptance(job["acceptance"], credential) if "acceptance" in job else None
    specs = job.get("review_specs", [])
    if not isinstance(specs, list) or (specs and graph is None) or len(specs) > 4:
        raise ValidationError("Unexpected review extension metadata")
    plan = RunPlan(entry="upload" if "uploaded_source" in job else "task",
                   max_repairs=job["max_repairs"], with_analyst=job.get("with_analyst", False),
                   graph=graph, amended="change_request" in job,
                   parallel_agents=tuple(AgentSpec.from_dict(row) for row in specs),
                   suite_sha256=suite.digest() if suite else None,
                   acceptance_engine=job.get("acceptance_engine", "bounded-python-v1"))
    if plan.amended:
        change = job["change_request"]
        if job["mode"] != "http" or not isinstance(change, str) or not change.strip():
            raise ValidationError("补充要求仅用于先编码再分析的在线任务。")
        check_input(change, credential, "补充要求")
        Task(task_id="validation", description=job["task"]).amended(change)
    if "comparison" in job and (graph or suite):
        raise ValidationError("离线对照不接受自定义流程。")
    return plan


class DecisionInbox:
    """Only the live worker can open a gate. Tickets are single-use and never persisted."""

    def __init__(self, timeout=300):
        self.timeout = timeout
        self._changed = Condition()
        self._pending = None
        self._closed = False

    def wait(self, job_id, report, code):
        return self.wait_for(job_id, code.version, report.to_dict(), code.source)

    def wait_for(self, job_id, version, report, source=""):
        with self._changed:
            if self._closed:
                return "timeout"
            if self._pending is not None:
                raise ValidationError("Another decision is already pending")
            deadline = monotonic() + self.timeout
            self._pending = {"id": job_id, "ticket": uuid4().hex, "deadline": deadline, "choice": None,
                             "version": version, "report": report, "source": source}
            try:
                self._changed.wait_for(lambda: self._closed or self._pending["choice"] is not None,
                                       timeout=max(0, deadline - monotonic()))
                return self._pending["choice"] or "timeout"
            finally:
                self._pending = None

    def view(self, job_id):
        with self._changed:
            row = self._pending
            if row and row["id"] == job_id and row["choice"] is None and not self._closed:
                seconds = ceil(row["deadline"] - monotonic())
                if seconds > 0:
                    return {key: row[key] for key in ("ticket", "report", "version", "source")} | {
                        "seconds_left": seconds}
        return None

    def answer(self, job_id, ticket, choice):
        with self._changed:
            row = self._pending
            if (self._closed or not row or row["id"] != job_id or row["ticket"] != ticket
                    or row["choice"] is not None or monotonic() >= row["deadline"]
                    or choice not in ("repair", "manual")):
                raise ValidationError("此选择已失效，请查看最新的审查结果。")
            row["choice"] = choice
            self._changed.notify_all()

    def close(self):
        with self._changed:
            self._closed = True
            self._changed.notify_all()
