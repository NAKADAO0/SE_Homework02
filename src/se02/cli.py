"""Command line delivery for the persisted three-role workflow."""
import argparse
import json
import os
from pathlib import Path
import sys
from uuid import uuid4
from se02 import __version__
from se02.config import load_config
from se02.domain import CodeArtifact, Task, ValidationError
from se02.domain.errors import DomainError
from se02.providers import MockProvider
from se02.workflow import RunResult, Workflow, WorkflowConfig, check_python_syntax

DEMO_TASK = 'Implement total(values) returning the sum of numbers; empty input must return 0.'

class CliParser(argparse.ArgumentParser):
    def error(self, message):
        # argparse normally echoes rejected argument values, including accidental secrets.
        self.exit(2, "se02: invalid or missing command-line arguments; use --help\n")

def parser():
    root = CliParser(prog='se02')
    root.add_argument('--version', action='version', version=f'%(prog)s {__version__}')
    commands = root.add_subparsers(dest='command', required=True)
    for command in ('run', 'demo'):
        sub = commands.add_parser(command)
        if command == 'run':
            sub.add_argument('--task', required=True, help='UTF-8 task description file')
            sub.add_argument('--source', type=Path, help='UTF-8 Python submission to review as version 1')
            sub.add_argument('--check-syntax', action='store_true',
                             help='check Python syntax before each review without executing the source')
        sub.add_argument('--config', help='TOML configuration file')
        sub.add_argument('--provider', choices=('http', 'mock'), default='mock' if command == 'demo' else None)
        sub.add_argument('--scenario', choices=('direct_pass', 'repair_pass', 'always_reject', 'call_failure'), default='direct_pass')
        sub.add_argument('--base-url')
        sub.add_argument('--model')
        sub.add_argument('--timeout', type=float)
        sub.add_argument('--max-retries', type=int)
        sub.add_argument('--retry-delay', type=float)
        sub.add_argument('--max-repairs', type=int)
        sub.add_argument('--output-dir')
        sub.add_argument('--json', action='store_true')
        sub.add_argument('--quiet', action='store_true')
    acm = commands.add_parser('acm-review', help='offline CSES 1643 review, repair and delivery')
    acm.add_argument('--source', required=True, help='UTF-8 CSES 1643 classroom submission')
    acm.add_argument('--output-dir', default='runs/maxsum')
    acm.add_argument('--json', action='store_true', help='print the persisted workflow result as JSON')
    acm.add_argument('--quiet', action='store_true', help='suppress progress on stderr')
    return root

def _submission(path):
    try:
        source = Path(path).read_bytes().decode('utf-8')
    except (OSError, UnicodeError):
        raise ValidationError('--source must be a readable UTF-8 file') from None
    secret = os.environ.get('SE02_API_KEY')
    if secret and secret in source:
        raise ValidationError('source contains the configured credential')
    return CodeArtifact(artifact_id='submitted-v1', version=1, source=source,
                        explanation='用户提交的初始源码。')

def _show_result(result: RunResult, args, safe) -> int:
    """Keep JSON, exit status, and persistence diagnostics common to all commands."""
    if args.json:
        print(safe(json.dumps(result.to_dict(), ensure_ascii=False)))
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

def main(argv=None):
    args = parser().parse_args(argv)
    secret = os.environ.get('SE02_API_KEY')
    def safe(value):
        rendered = str(value)
        return rendered.replace(secret, '[REDACTED]') if secret else rendered
    try:
        if args.command == 'acm-review':
            return _acm_review(args, safe)
        initial_code = None
        if args.command == 'demo':
            description = DEMO_TASK
        else:
            try:
                description = Path(args.task).read_text(encoding='utf-8')
            except (OSError, UnicodeError):
                raise ValidationError('task must be a readable UTF-8 file') from None
            if args.source is not None:
                initial_code = _submission(args.source)
        task = Task(task_id='task-' + uuid4().hex, description=description)
        names = ('provider', 'base_url', 'model', 'timeout', 'max_retries', 'retry_delay', 'max_repairs', 'output_dir')
        config = load_config({name: getattr(args, name) for name in names}, config_path=args.config)
        if config.provider == 'http':
            if not config.base_url or not config.model or not config.api_key:
                raise ValidationError('http requires base_url, model and SE02_API_KEY')
            from se02.providers import HttpProvider
            provider = HttpProvider(base_url=config.base_url, model=config.model, api_key=config.api_key, timeout=config.timeout,
                                    max_retries=config.max_retries, retry_delay=config.retry_delay)
        else:
            provider = MockProvider(args.scenario)
        def progress(event):
            if not args.quiet:
                print(safe(f'[{event.phase}] {event.node} {event.status} attempt={event.attempt}'), file=sys.stderr)
        checks = (check_python_syntax,) if args.command == 'run' and args.check_syntax else ()
        result = Workflow(provider, root=config.output_dir, on_event=progress, review_checks=checks).run(
            task, WorkflowConfig(max_repairs=config.max_repairs), initial_code=initial_code)
        return _show_result(result, args, safe)
    except (DomainError, OSError, ValueError) as exc:
        message = safe(exc)
        if args.json:
            print(json.dumps({'error': message}, ensure_ascii=False))
        else:
            print('Error: ' + message, file=sys.stderr)
        return 2 if isinstance(exc, (ValidationError, ValueError)) else 1

if __name__ == '__main__':
    raise SystemExit(main())
