"""Command line entry points for the persisted review workflow."""

import argparse
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

from se02 import __version__
from se02.acceptance import evaluate
from se02.acceptance.guidance import guidance
from se02.acceptance.suite import MAX_BYTES
from se02.application import DEMO_TASK, build_http_provider, check_input, parse_acceptance
from se02.config import load_config
from se02.domain import CodeArtifact, Task, ValidationError
from se02.domain.errors import DomainError
from se02.domain.graph import FlowGraph
from se02.providers import MockProvider
from se02.providers.mock import SCENARIOS
from se02.workflow import RunResult, Workflow, WorkflowConfig, check_python_syntax


class CliParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes rejected argument values, including accidental secrets.
        self.exit(2, "se02: invalid or missing command-line arguments; use --help\n")


def parser() -> CliParser:
    root = CliParser(prog='se02')
    root.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    commands = root.add_subparsers(dest='command', required=True)
    for command, help_text in (("run", "start from a task or an uploaded Python file"),
                               ("demo", "demonstrate the fixed summation workflow")):
        sub = commands.add_parser(command, help=help_text)
        if command == 'run':
            sub.add_argument('--task', required=True, help='UTF-8 task description file')
            sub.add_argument('--source', type=Path, help='UTF-8 Python submission to review as version 1')
            sub.add_argument("--change", type=Path, help="additional requirements after the first draft")
            sub.add_argument('--check-syntax', action='store_true',
                             help='check Python syntax before each review without executing the source')
        sub.add_argument("--acceptance", type=Path, help="independent data-only JSON function tests")
        sub.add_argument("--parallel-agent", action="append", metavar="ROLE",
                         help="add signature or complexity to each review, repeat once per role")
        sub.add_argument("--graph", type=Path, help="validated JSON exported from the workflow designer")
        sub.add_argument('--with-analyst', action='store_true',
                         help='derive acceptance cases before coding and trace them in every review')
        sub.add_argument('--config', help='TOML configuration file')
        sub.add_argument('--provider', choices=('http', 'mock'), default='mock' if command == 'demo' else None)
        sub.add_argument('--scenario', choices=SCENARIOS, default='direct_pass')
        sub.add_argument('--base-url')
        sub.add_argument('--model')
        sub.add_argument('--timeout', type=float)
        sub.add_argument('--max-retries', type=int)
        sub.add_argument('--retry-delay', type=float)
        sub.add_argument('--max-repairs', type=int, help='maximum repair rounds, 0 to 2')
        sub.add_argument('--output-dir')
        sub.add_argument('--json', action='store_true')
        sub.add_argument('--quiet', action='store_true', help='suppress progress on stderr')
    check = commands.add_parser("check", help="check a Python function locally, without a model",
                                description="Check one pure function using integers, flat lists, branches, "
                                            "bounded loops and comprehensions. No imports, recursion, I/O or "
                                            "external functions. See docs/BEHAVIOR.md for limits.")
    check.add_argument("--source", type=Path, required=True, help="a UTF-8 Python file")
    check.add_argument("--acceptance", type=Path, required=True, help="JSON inputs and expected results")
    check.add_argument("--json", action="store_true")
    compare = commands.add_parser("compare", help="compare offline repair limits 0, 1 and 2 in parallel")
    compare.add_argument("--scenario", choices=SCENARIOS, default="repair_pass")
    compare.add_argument("--with-analyst", action="store_true")
    compare.add_argument("--output-dir", type=Path, default=Path("runs"))
    compare.add_argument("--json", action="store_true")
    resume = commands.add_parser("resume", help="retry a failed or interrupted run in a new directory")
    resume.add_argument("directory", type=Path)
    resume.add_argument("--provider", choices=("http", "mock"), required=True)
    resume.add_argument("--config", type=Path, help="provider and storage settings")
    resume.add_argument("--scenario", choices=SCENARIOS, default="repair_pass")
    resume.add_argument("--output-dir")
    resume.add_argument("--json", action="store_true")
    resume.add_argument("--quiet", action="store_true")
    acm = commands.add_parser('acm-review', help='offline CSES 1643 review, repair and delivery')
    acm.add_argument('--source', required=True, help='UTF-8 CSES 1643 classroom submission')
    acm.add_argument('--output-dir', default='runs/maxsum')
    acm.add_argument('--json', action='store_true', help='print the persisted workflow result as JSON')
    acm.add_argument('--quiet', action='store_true', help='suppress progress on stderr')
    inspect = commands.add_parser("inspect", help="validate and summarize a saved workflow without rerunning it")
    inspect.add_argument("directory", type=Path, help="directory containing state.json")
    inspect.add_argument("--show-cases", action="store_true", help="include local case inputs and observations")
    inspect.add_argument("--json", action="store_true", help="print a summary without source or prompt text")
    return root


def _submission(path: str | Path) -> CodeArtifact:
    try:
        source = Path(path).read_bytes().decode('utf-8')
    except (OSError, UnicodeError):
        raise ValidationError('--source must be a readable UTF-8 file') from None
    secret = os.environ.get('SE02_API_KEY')
    check_input(source, secret, "source")
    return CodeArtifact(artifact_id='submitted-v1', version=1, source=source,
                        explanation='用户提交的初始源码。')


def _print_json(value, safe) -> None:
    """Mask string values before encoding so redaction never changes JSON syntax."""
    def clean(item):
        if isinstance(item, dict):
            return {k: clean(v) for k, v in item.items()}
        if isinstance(item, (list, tuple)):
            return [clean(v) for v in item]
        return safe(item) if isinstance(item, str) else item
    print(json.dumps(clean(value), ensure_ascii=False))


def _show_result(result: RunResult, args, safe) -> int:
    """Keep JSON, exit status, and persistence diagnostics common to all commands."""
    check = panel = None
    if result.state.status != "failed" and any(
            ref.startswith(("checks/", "parallel/")) for ref in result.state.artifact_refs):
        from se02.inspection import inspect_run
        from se02.inspection.summary import behavior, parallel

        record = inspect_run(result.run_dir)
        if record.evidence:
            check = behavior(record, -1)
        if record.panels:
            panel = parallel(record, -1)
    if args.json:
        data = result.to_dict()
        if panel:
            data["parallel"] = panel
        if check:
            data["behavior"] = check
        _print_json(data, safe)
        return result.exit_code

    directory = Path(result.run_dir)
    if args.command == 'acm-review':
        print(safe(f'工作流状态 {result.state.status} | 修复 {result.state.repair_count} 次\n运行目录 {directory}'))
        if result.state.status == 'succeeded':
            print(safe(f'交付源码 {directory / result.final_code_ref}\n复审报告 {directory / result.final_review_ref}'))
    else:
        print(safe(f'Status: {result.state.status}\nRun directory: {directory}\nRepairs: {result.state.repair_count}'))
        for label, reference in (('Final source', result.final_code_ref), ('Final review', result.final_review_ref)):
            if reference:
                path = directory / reference
                print(safe(f'{label}: {path}\n{path.read_text(encoding="utf-8")}'))
    if panel:
        print(safe("并行核对 · " + " / ".join(b["label"] for b in panel["branches"])))
    if check:
        print(f'独立功能验收 {check["status"]} · {check["passed"]}/{check["total"]}')
    elif args.command != "acm-review":
        print("功能未验证")
    if result.state.error:
        print(safe(result.state.error), file=sys.stderr)
    for diagnostic in result.persistence_errors:
        print(safe(f'Persistence diagnostic: {diagnostic}'), file=sys.stderr)
    return result.exit_code


def _acm_review(args, safe):
    from se02.providers.maxsum import MaxSumDemoProvider, TASK

    task = Task(task_id='cses-1643', description=TASK)
    submitted = _submission(args.source)

    def progress(event):
        if not args.quiet and event.status in ('completed', 'failed'):
            print(safe(f'[{event.node}] {event.detail}'), file=sys.stderr)

    if not args.quiet:
        print('CSES 1643 | 离线静态规则 | 用户提交 v1 | 模型调用 0 次', file=sys.stderr)
    result = Workflow(MaxSumDemoProvider(), root=args.output_dir, on_event=progress).run(
        task, WorkflowConfig(max_repairs=1), initial_code=submitted)
    return _show_result(result, args, safe)


def read_task_file(path: Path | str) -> str:
    """Read a task for a command-line entry point without echoing its path or contents."""
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        raise ValidationError("task must be a readable UTF-8 file") from None


def _load_graph(path: Path) -> FlowGraph:
    def unique(items):
        data = dict(items)
        if len(data) != len(items):
            raise ValueError("duplicate key")
        return data

    try:
        with path.open("rb") as stream:
            raw = stream.read(32769)
        if len(raw) > 32768:
            raise ValueError("graph too large")
        return FlowGraph.from_dict(json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique))
    except (OSError, ValueError, UnicodeError, RecursionError, OverflowError):
        raise ValidationError("Expected a valid designer JSON document of at most 32 KiB") from None


def _load_cases(path, secret):
    with path.open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValidationError("验收文件不能超过 16 KiB。")
    return parse_acceptance(raw.decode("utf-8-sig"), secret)


def _check(args, safe):
    suite = _load_cases(args.acceptance, os.environ.get("SE02_API_KEY"))
    source = _submission(args.source).source
    results = evaluate(source, suite)
    hints = guidance(source, results)
    passed = sum(row.status == "passed" for row in results)
    if args.json:
        details = [dict(case_id=row.case_id, status=row.status, reason=row.reason) for row in results]
        report = dict(passed=passed, total=len(results), results=details)
        if hints:
            report["guidance"] = hints
        _print_json(report, safe)
    else:
        print(f"本机功能验收通过 {passed}/{len(results)}")
        for row in results:
            print(safe(f"{row.case_id} · {row.status} · {row.reason}"))
        for hint in hints:
            print(f"建议检查第 {hint['line']} 行。{hint['message']}")
        if any(row.status == "blocked" for row in results):
            print("检查函数名、语法和资源上限。可用普通循环代替复杂调用，详见 docs/BEHAVIOR.md。")
    return 0 if passed == len(results) else 3


def _run(args, safe) -> int:
    initial_code = None
    if args.command == 'demo':
        description = DEMO_TASK
    else:
        description = read_task_file(args.task)
        if args.source is not None:
            initial_code = _submission(args.source)
    check_input(description, os.environ.get('SE02_API_KEY'), 'task')
    task = Task(task_id='task-' + uuid4().hex, description=description)
    names = ('provider', 'base_url', 'model', 'timeout', 'max_retries', 'retry_delay', 'max_repairs', 'output_dir')
    config = load_config({name: getattr(args, name) for name in names}, config_path=args.config)
    provider = build_http_provider(config) if config.provider == "http" else MockProvider(args.scenario)

    def progress(event):
        if not args.quiet:
            print(safe(f'[{event.phase}] {event.node} {event.status} attempt={event.attempt}'), file=sys.stderr)

    checks = (check_python_syntax,) if args.command == 'run' and args.check_syntax else ()
    selected = tuple(args.parallel_agent or ())
    plan = WorkflowConfig(max_repairs=config.max_repairs, with_analyst=args.with_analyst, parallel_agents=selected)
    if args.graph:
        plan = WorkflowConfig.from_graph(_load_graph(args.graph))
        if ((args.max_repairs is not None and args.max_repairs != plan.max_repairs)
                or (args.with_analyst and not plan.with_analyst)
                or (selected and selected != plan.parallel_agents)):
            raise ValidationError("Command-line settings disagree with the diagram")
    change = None
    if args.command == "run" and args.change:
        change = read_task_file(args.change)
        check_input(change, config.api_key, "change")
    suite = _load_cases(args.acceptance, config.api_key or os.environ.get("SE02_API_KEY")) if args.acceptance else None
    result = Workflow(provider, root=config.output_dir, on_event=progress, review_checks=checks).run(
        task, plan, initial_code=initial_code, change_request=change, acceptance=suite)
    return _show_result(result, args, safe)


def _resume(args, safe) -> int:
    from se02.inspection.archive import inspect_checkpoint

    try:
        record = inspect_checkpoint(args.directory)
    except (OSError, ValueError, RecursionError, OverflowError):
        raise ValidationError("A consistent failed or interrupted checkpoint is required") from None
    settings = load_config({"provider": args.provider, "output_dir": args.output_dir}, config_path=args.config)
    provider = build_http_provider(settings) if args.provider == "http" else MockProvider(args.scenario)
    checks = tuple(check_python_syntax for _ in record.metadata.plan.review_checks)
    if not args.quiet:
        print(safe(f"Resuming {record.state.current_node} in a new run"), file=sys.stderr)
    workflow = Workflow(provider, root=settings.output_dir, review_checks=checks)
    result = workflow.resume(args.directory, credential=settings.api_key, expected_task=record.task,
                             expected_plan=record.metadata.plan, expected_update=record.updated_task)
    return _show_result(result, args, safe)


def _inspect(args, safe) -> int:
    from se02.inspection import inspect_run
    from se02.inspection.summary import render_text, summarize

    try:
        summary = summarize(inspect_run(args.directory), show_cases=args.show_cases)
    except (OSError, ValueError, OverflowError, RecursionError):
        raise ValidationError("Run is missing, incomplete, or internally inconsistent") from None
    if args.json:
        _print_json(summary, safe)
    else:
        print(safe(render_text(summary)))
    # This command validates stored evidence, including evidence of unsuccessful workflows.
    return 0


def _compare(args, safe) -> int:
    from se02.comparison import compare_demo

    data = compare_demo(args.output_dir, args.scenario, args.with_analyst)
    if args.json:
        _print_json(data, safe)
    else:
        for item in data["branches"]:
            print(safe(f"上限 {item['max_repairs']} · {item['status']} · 修复 {item['repair_count']} 次"
                       f" · 消息 {item['messages']} 条 · {item['run_dir']}"))
        best = data["minimum_passing_budget"]
        if not data["comparable"]:
            print("运行失败或输入不一致，无法比较。")
        elif best is None:
            print("三个上限均未通过审查，需要人工处理。")
        else:
            print(f"本例通过审查的最小修复上限为 {best} 次。")
    return 0


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    secret = os.environ.get('SE02_API_KEY')

    def safe(value):
        rendered = str(value)
        return rendered.replace(secret, '[REDACTED]') if secret else rendered

    try:
        if args.command == "check":
            return _check(args, safe)
        if args.command == "compare":
            return _compare(args, safe)
        if args.command == "resume":
            return _resume(args, safe)
        if args.command == "inspect":
            return _inspect(args, safe)
        if args.command == 'acm-review':
            return _acm_review(args, safe)
        return _run(args, safe)
    except (DomainError, OSError, ValueError) as exc:
        message = safe(exc)
        if args.json:
            print(json.dumps({'error': message}, ensure_ascii=False))
        else:
            print('Error: ' + message, file=sys.stderr)
        return 2 if isinstance(exc, (ValidationError, ValueError)) else 1

if __name__ == '__main__':
    raise SystemExit(main())
