"""Run an opt-in HTTP acceptance check. Use --config for TOML and SE02_API_KEY for the key."""

import json
from pathlib import Path
import shutil
import sys
from time import perf_counter

from se02.application import build_http_provider, check_input
from se02.cli import CliParser, read_task_file
from se02.config import load_config
from se02.domain import CodeArtifact, DomainError, Task, ValidationError
from se02.providers.mock import BAD_CODE
from se02.workflow import Workflow, WorkflowConfig


class KnownDefectCoder:
    """Supply the sum fixture locally so only the reviewer and fixer call the model."""
    role = "coder"

    def run(self, context):
        return CodeArtifact(artifact_id="injected-empty-sum", version=1, source=BAD_CODE,
                            explanation="Known-defect fixture, not model-generated initial code")


def run(args) -> int:
    settings = load_config(config_path=args.config)
    if settings.provider != "http":
        raise ValidationError("live acceptance requires the http provider")
    if not settings.has_http_settings:
        raise ValidationError("set SE02_API_KEY and supply base_url and model via --config "
                              "or SE02_BASE_URL and SE02_MODEL")
    if args.evidence is not None and args.evidence.exists():
        raise ValidationError("choose a new evidence directory")

    description = read_task_file(args.task)
    check_input(description, settings.api_key, "task")
    task = Task(task_id="live-acceptance", description=description)
    provider = build_http_provider(settings, reasoning_effort="low")
    check_input(provider.model, settings.api_key, "model")
    check_input(provider.base_url, settings.api_key, "base_url")
    agents = {"coder": KnownDefectCoder()} if args.inject_defect else None
    started = perf_counter()
    workflow = Workflow(provider, root=settings.output_dir, agents=agents)
    result = workflow.run(task, WorkflowConfig(max_repairs=settings.max_repairs, with_analyst=args.with_analyst))
    metadata = {
        "kind": "external-model-acceptance",
        "service_url": provider.base_url,
        "requested_model": provider.model,
        "reasoning_effort": provider.reasoning_effort,
        "initial_code": "known-defect-fixture" if args.inject_defect else "real-model",
        "status": result.state.status,
        "repair_count": result.state.repair_count,
        "run_id": result.state.run_id,
        "error": result.state.error,
        "elapsed_seconds": round(perf_counter() - started, 2),
        "generated_code_executed": False,
    }
    check_input(json.dumps(metadata, ensure_ascii=False), settings.api_key, "acceptance metadata")
    if args.evidence is not None:
        source = Path(result.run_dir)
        for path in source.rglob("*"):
            if path.is_file() and settings.api_key.encode() in path.read_bytes():
                raise ValidationError("credential found in candidate evidence")
        shutil.copytree(source, args.evidence)
        (args.evidence / "acceptance.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    print(json.dumps(metadata, ensure_ascii=True))
    return result.exit_code


def main(argv=None) -> int:
    parser = CliParser(description=__doc__)
    parser.add_argument("--with-analyst", action="store_true", help="plan and trace acceptance cases")
    parser.add_argument("--config", type=Path, help="TOML file with the same settings as se02 run")
    parser.add_argument("--task", type=Path, default=Path(__file__).parent / "tasks/sum.txt")
    parser.add_argument("--inject-defect", action="store_true", help="use the known empty-sum bug as v1")
    parser.add_argument("--evidence", type=Path, help="new directory for the run and acceptance metadata")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except ValidationError as exc:
        print(f"Invalid acceptance settings or input: {exc}", file=sys.stderr)
        return 2
    except (DomainError, OSError):
        print("Cannot complete acceptance. Check the output and evidence directories.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
