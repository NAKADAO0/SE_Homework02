# 工作流扩展与调试

## 以连线和条件选择执行路径

```python
from se02.domain.graph import template
from se02.workflow import WorkflowConfig

plan = WorkflowConfig.from_graph(template(analyst="after", limit=1, rule="major"))
```

把 `plan` 传给 `workflow.run(task, plan, change_request="并列时取最后一个下标。")`。补充要求仅用于先编码后分析的图。接入用户确认时，选用 `rule="ask"` 并为 `Workflow` 提供 `decide(report, code)` 回调，返回 `"repair"` 或 `"manual"`。无回调时转人工。分支决策和图格式见[编排指南](DESIGNER.md)。

## 本地规则如何接入复审

在仓库根目录设置好 `PYTHONPATH` 后，可以执行 `python examples/review_checks_demo.py`。该示例使用本地规则识别错误的空列表输出。打开两版源码与两份审查报告，检查第二版是否再次经过规则检查。

```python
from se02.domain import Task
from se02.providers import MockProvider
from se02.workflow import Workflow, WorkflowConfig, check_python_syntax

workflow = Workflow(
    MockProvider("repair_pass"),
    review_checks=(check_python_syntax,),
    on_event=lambda e: print(e.phase, e.node, e.status),
)
result = workflow.run(
    Task(task_id="sum", description="实现 total，空列表返回 0"),
    WorkflowConfig(max_repairs=1),
)
print(result.state.status, result.final_code_ref)
```

自定义检查接收 `Task` 和只读 `CodeArtifact`，返回一条 `ReviewIssue` 或 `None`。工作流依次调用注册规则，命中首条问题就生成失败报告。只有全部规则放行才会调用审查角色。语法检查只编译源码，不执行字节码。

## 如何添加一个核对角色

运行 `python examples/parallel_review.py`。完整[示例](../examples/parallel_review.py)定义了默认参数检查，声明 `AgentSpec` 中的标识、显示名、说明和修订号。`run(ctx)` 调用 `ctx.result(...)` 构造 `Findings`，可附带本版源码的非空行与结构化问题。该角色通过 `code` 输入端口和 `findings` 输出端口并入每一轮审查，不改变主流程中各角色的职责。

```python
from se02.agents import ReviewRegistry
from se02.domain.graph import template
from se02.providers import MockProvider
from se02.web.manager import JobManager
from se02.workflow import Workflow, WorkflowConfig

# DefaultsAgent 的定义见 examples/parallel_review.py
registry = ReviewRegistry({"defaults": DefaultsAgent()})
workflow = Workflow(MockProvider("repair_pass"), registry=registry)
plan = WorkflowConfig.from_graph(template(parallel_agents=("defaults", "signature")))
manager = JobManager(registry=registry)
```

把 `plan` 传给 `workflow.run(task, plan)`。网页应用将 `manager` 交给 `se02.web.server.make_server(manager=manager)` 后，画布可通过目录接口发现新角色。结束服务时调用 `manager.close()`。也可在程序中用 `Workflow(provider, agents={"defaults": DefaultsAgent()})` 注册，仅在选中后运行。注册表由可信的宿主程序构造，浏览器和流程图只能选择本机已注册的标识。

扩展在同一进程运行，请仅注册自己信任、能及时返回的实现。输入对象为不可变记录，没有提供凭据、独立用例或文件操作接口。进程本身不隔离插件权限。若多个任务共用注册表，扩展应保持无状态或自行同步。修改角色行为时更新 `revision`，避免旧任务使用不同的实现继续运行。

## 角色如何替换

通过 `Workflow(provider, agents={"reviewer": my_agent})` 注入角色。角色实现 `run(AgentInput)` 并暴露相匹配的 `role`。返回契约由 [validate_output](../src/se02/agents/base.py) 检查。

| 角色 | 收到 | 返回 |
| --- | --- | --- |
| analyst | 仅任务 | 含普通和边界用例的 AcceptancePlan |
| coder | 任务、可选验收标准 | CodeArtifact v1 |
| reviewer | 任务、当前代码、可选验收标准 | 含逐项依据的 ReviewReport |
| fixer | 任务、当前代码、失败报告、可选验收标准 | 下一版代码和逐项修改说明组成的 FixResult |

调用 `workflow.run(task, initial_code=artifact)` 可从上传的 v1 开始。使用 `WorkflowConfig(with_analyst=True)` 时先进行需求分析。上传入口将跳过编码，保存原稿后交给 reviewer 审查。原文件不会被覆盖。

## 如何定位没有通过的原因

1. 先查看 `state.json` 中的 `current_node` 和 `error`。
2. 在 `events.jsonl` 中区分节点失败与可重试的请求失败。
3. 按 `messages.jsonl` 的 `payload_ref` 打开当前版本及对应报告。
4. 若为 `needs_attention`，核对 `run.json` 中的预算与 `events.jsonl` 的分流原因，人工复核最后一版。此时没有通过审查。

示例测试见[计划分支](../tests/test_review_plan.py)、[实际节点调用](../tests/test_workflow.py)和[落盘顺序](../tests/test_run_journal.py)。
