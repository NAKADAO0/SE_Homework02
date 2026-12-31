"""Cross-check node order, provider attempts and message routing without rerunning agents."""

from typing import TYPE_CHECKING

from se02.domain import ValidationError
from se02.domain.graph import MESSAGES

if TYPE_CHECKING:
    from .archive import RunArchive


def _node_events(events, *, interrupted=False):
    """Provider attempts are nested inside a node. Their count never increases the repair count."""
    active, attempt, completed = None, 0, False
    waiting = False
    for event in events:
        if event.phase == "provider":
            if event.node != active or active == "upload" or event.artifact_version is not None:
                raise ValidationError("Provider event outside its node")
            if event.status == "running":
                if waiting or completed or event.attempt != attempt + 1:
                    raise ValidationError("Invalid provider attempt sequence")
                waiting, attempt = True, event.attempt
            else:
                if not waiting or event.attempt != attempt or event.status not in {"failed", "completed"}:
                    raise ValidationError("Unpaired provider result")
                waiting, completed = False, event.status == "completed"
            continue

        if event.attempt != 1 or waiting:
            raise ValidationError("Invalid node boundary")
        if event.status == "running":
            if active is not None:
                raise ValidationError("Overlapping nodes")
            active, attempt, completed = event.node, 0, False
        elif event.status == "completed":
            if active != event.node or (attempt and not completed):
                raise ValidationError("Node completed without its input or provider result")
            active = None
        elif event.status == "failed":
            if active not in (None, event.node):
                raise ValidationError("Failure belongs to another node")
            active = None
        yield event.node, event.status, event.artifact_version
    if (active or waiting) and not interrupted:
        raise ValidationError("Unfinished node in terminal history")


def _verify_branches(record: "RunArchive"):
    """Match every routing choice against the review immediately before it and the frozen graph."""
    plan = record.metadata.plan if record.metadata else None
    graph = plan.graph if plan else None
    pending = None
    decisions = []
    for event in record.events:
        if event.phase == "route":
            if not graph or not pending or pending.node != event.node or not pending.artifact_version:
                raise ValidationError("unexpected routing event")
            version = pending.artifact_version
            if (version != len(decisions) + 1 or version > len(record.reviews)
                    or event.artifact_version != version or event.detail != MESSAGES[event.decision.reason]):
                raise ValidationError("routing event does not match the saved version")
            prior = record.reviews[version - 2] if version > 1 else None
            current = record.evidence[version - 1] if record.evidence else None
            previous = record.evidence[version - 2] if current and version > 1 else None
            change = current.change_since(previous) if current else None
            failed = bool(current and current.status != "passed")
            expected = graph.route(record.reviews[version - 1], prior, choice=event.decision.choice,
                                   behavior_failed=failed, behavior_change=change)
            if expected != event.decision:
                raise ValidationError("routing decision conflicts with review evidence")
            decisions.append(expected)
            pending = None
        else:
            if pending and not (event.status == "failed" and event.node == pending.node):
                raise ValidationError("missing routing event after review")
            pending = (event if graph and event.phase == "node" and event.node.startswith("review_")
                       and event.status == "completed" else None)
    if not graph:
        return
    for i, decision in enumerate(decisions):
        if i < record.state.repair_count and decision.target != "fixer":
            raise ValidationError("repair was not authorized by the review branch")
    if len(decisions) < record.state.repair_count:
        raise ValidationError("repair missing its branch")
    if record.state.status in ("succeeded", "needs_attention"):
        if (len(decisions) != len(record.reviews) or not decisions
                or decisions[-1].action != record.state.status):
            raise ValidationError("terminal state does not match the selected graph branch")


def validate_timeline(record: "RunArchive") -> None:
    state = record.state
    interrupted = state.status == "running"
    _verify_branches(record)
    nodes = list(_node_events((e for e in record.events if e.phase != "route"), interrupted=interrupted))
    if record.metadata and record.metadata.resumed_from:
        previous = record.metadata.reused_nodes
        started = tuple(name for name, status, _ in nodes if status == "running")
        if (previous != started[:len(previous)]
                or any(e.phase == "provider" and e.node in previous for e in record.events)):
            raise ValidationError("recovery history must be a prefix without repeated model calls")
    routes = [(m.sender, m.receiver, m.kind, m.payload_ref) for m in record.messages]
    if state.status == "failed" and state.current_node == "setup":
        if nodes != [("setup", "failed", None)] or record.versions or routes or state.repair_count:
            raise ValidationError("Inconsistent setup failure")
        return

    plan = record.metadata.plan if record.metadata else None
    uploaded = plan.entry == "upload" if plan else nodes[0][0] == "upload"
    first = "upload" if uploaded else "coder"
    expected, messages = [], []
    missing = None

    def stage(name, start, end, done):
        nonlocal missing
        expected.append((name, "running", start))
        if done:
            expected.append((name, "completed", end))
        else:
            missing = name

    def send_criteria(receiver):
        if record.criteria is not None:
            messages.append(("analyst", receiver, "criteria", "criteria.json"))

    intro = plan.intro if plan else (first,)
    current_task = "task.json"
    criteria_ready = False
    for name in intro:
        if missing:
            break
        if name == "analyst":
            if record.updated_task:
                current_task = "task_update.json"
            messages.append(("user", "analyst", "task", current_task))
            criteria_ready = record.criteria is not None
            stage("analyst", None, None, criteria_ready)
        else:
            if not uploaded:
                messages.append(("user", "coder", "task", current_task))
                if criteria_ready:
                    send_criteria("coder")
            stage(first, 1 if uploaded else None, 1, bool(record.versions))
    for code in record.versions:
        if missing:
            break
        v = code.version
        sender = ("user" if uploaded else "coder") if v == 1 else "fixer"
        ref = f"code/v{v}.py"
        report = f"reviews/review_{v-1}.json"
        messages.extend([("workflow", "reviewer", "task", current_task),
                         (sender, "reviewer", "code", ref)])
        send_criteria("reviewer")
        stage(f"review_{v-1}", v, v, v <= len(record.reviews))
        if missing:
            break
        messages.append(("reviewer", "workflow", "review", report))
        if v <= len(record.fixes) or state.current_node == f"repair_{v}":
            if record.reviews[v-1].verdict != "fail" or v > state.repair_count:
                raise ValidationError("Repair was not authorized by a matching rejection")
            messages.extend([("workflow", "fixer", "task", current_task),
                             (sender, "fixer", "code", ref),
                             ("reviewer", "fixer", "review", report)])
            send_criteria("fixer")
            stage(f"repair_{v}", v, v+1, v <= len(record.fixes))
            if not missing:
                messages.append(("fixer", "workflow", "fix", f"fixes/fix_v{v+1}.json"))

    if state.status == "failed" or interrupted:
        if state.current_node != (missing or expected[-1][0]):
            raise ValidationError("Failure node does not match the recorded outputs")
        attempted = len(record.fixes) + int(bool(missing and missing.startswith("repair_")))
        if state.repair_count != attempted:
            raise ValidationError("Failed repair number does not match the history")
        if not interrupted:
            expected.append((state.current_node, "failed", None))
    elif state.status == "succeeded":
        last = len(record.versions)
        skipped = (f"repair_{last}", "skipped", last)
        if (plan and last <= plan.max_repairs) or (not plan and last <= 2 and nodes[-1] == skipped):
            expected.append(skipped)
    if nodes != expected:
        raise ValidationError("Node order or version does not match the saved run")
    if routes != messages:
        raise ValidationError("Message route does not match the saved workflow")
