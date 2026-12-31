"""Portable projections of verified records. No prompt, source or provider response text."""

from hashlib import sha256
import json

from .archive import RunArchive


def behavior(archive: RunArchive, index: int, *, show_cases=False) -> dict:
    item = archive.evidence[index]
    result = {"status": item.status, "passed": item.passed, "total": len(item.results),
              "reviewer_verdict": item.reviewer.verdict, "engine": item.engine}
    if show_cases:
        data = archive.suite.to_dict()
        result["function"] = data["function"]
        result["cases"] = [{**case, **row.to_dict()} for case, row in zip(data["cases"], item.results, strict=True)]
    return result


def summarize(archive: RunArchive, *, show_cases=False) -> dict:
    versions = []
    for index, code in enumerate(archive.versions):
        report = archive.reviews[index] if index < len(archive.reviews) else None
        versions.append({
            "version": code.version,
            "parent_version": code.parent_version,
            "sha256": sha256(code.source.encode("utf-8")).hexdigest(),
            "verdict": report.verdict if report else None,
            "issues": [{"id": item.issue_id, "severity": item.severity} for item in report.issues]
            if report else [],
            # The fixer addresses a previous issue. Only the next review can accept the change.
            "addressed_ids": sorted(archive.fixes[index - 1].changes) if index else [],
        })
        if index < len(archive.evidence):
            versions[-1]["behavior"] = behavior(archive, index, show_cases=show_cases)
        if archive.criteria is not None and report:
            versions[-1]["cases"] = {item.case_id: item.status for item in report.assessments}
    state, metadata = archive.state, archive.metadata
    summary = {
        "run_id": state.run_id,
        "workflow_version": metadata.workflow_version if metadata else None,
        "plan": metadata.plan.to_dict() if metadata else None,
        "status": state.status,
        "current_node": state.current_node,
        "repair_count": state.repair_count,
        "message_count": len(archive.messages),
        "provider_attempts": sum(
            event.phase == "provider" and event.status == "running" for event in archive.events
        ),
        "versions": versions,
        "steps": [
            {"node": event.node, "status": event.status, "version": event.artifact_version,
             "elapsed_ms": round(event.elapsed_ms, 2) if event.elapsed_ms is not None else None}
            for event in archive.events if event.phase == "node" and event.status != "running"
        ],
    }
    usage = [e.usage for e in archive.events if e.usage]
    if usage:
        summary["usage"] = {"models": sorted({row.model for row in usage}), "recorded_calls": len(usage),
                            "prompt_tokens": sum(row.prompt_tokens for row in usage),
                            "completion_tokens": sum(row.completion_tokens for row in usage)}
    if metadata and metadata.plan.graph:
        summary["decisions"] = [
            {"version": e.artifact_version, **e.decision.to_dict(), "detail": e.detail}
            for e in archive.events if e.phase == "route"
        ]
    if metadata and metadata.resumed_from:
        summary.update(resumed_from=metadata.resumed_from, reused_nodes=list(metadata.reused_nodes))
    return summary


def render_text(data: dict) -> str:
    plan = data["plan"]
    budget = plan["max_repairs"] if plan else "?"
    version = data["workflow_version"] or "未记录版本"
    lines = [
        f'{data["run_id"]} · {version} · {data["status"]}',
        f'修复 {data["repair_count"]}/{budget}  消息 {data["message_count"]}  '
        f'模型请求尝试 {data["provider_attempts"]}',
    ]
    if data.get("usage"):
        usage = data["usage"]
        lines.append(f'已报告用量 {usage["recorded_calls"]} 次 · 输入 {usage["prompt_tokens"]} '
                     f'输出 {usage["completion_tokens"]} tokens')
    if data.get("resumed_from"):
        lines.append(f'恢复来源 {data["resumed_from"]} · 复用 {len(data["reused_nodes"])} 个节点')
    for item in data["versions"]:
        verdict = item["verdict"] or "尚未审查"
        labels = [f'v{item["version"]}', verdict, item["sha256"][:12]]
        if item["addressed_ids"]:
            labels.append("针对 " + ", ".join(item["addressed_ids"]))
        if item["issues"]:
            labels.append("审查发现 " + ", ".join(i["id"] for i in item["issues"]))
        if item.get("cases"):
            labels.append("验收 " + "  ".join(f"{key}={value}" for key, value in item["cases"].items()))
        check = item.get("behavior")
        if check:
            labels.append(f'独立功能验收 {check["status"]} {check["passed"]}/{check["total"]}'
                          f'  原审查 {check["reviewer_verdict"]}')
        else:
            labels.append("功能未验证")
        lines.append("  ".join(labels))
        for case in (check or {}).get("cases", []):
            details = json.dumps([case["args"], case["expected"]], ensure_ascii=False)
            lines.append(f'  {case["id"]}  {case["status"]}  [输入参数, 期望] {details}  '
                         f'实际 {case["actual_json"] or "—"}  {case["reason"]}')
    for row in data.get("decisions", []):
        lines.append(f'v{row["version"]} → {row["target"]}  {row["detail"]}')
    lines.extend(f'{step["node"]}  {step["status"]}' for step in data["steps"])
    return "\n".join(lines)
