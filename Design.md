# 三个 Agent 如何围绕同一个版本协作

当前软件版本为 0.6.0。系统把编排、角色调用和落盘分开。每次执行都有独立目录，源码、审查报告和修复说明通过版本号关联。

## 一轮任务

```mermaid
flowchart TD
    T[任务描述] --> C[编码 Agent 生成 v1]
    U[上传的 Python 源文件] --> V[当前代码 vN]
    C --> V
    V --> L{本地规则是否发现问题}
    L -->|没有| R[审查 Agent]
    L -->|发现问题| F[保存本轮失败报告]
    R -->|退回| F
    R -->|通过| S[succeeded]
    F --> B{还有修复次数}
    B -->|有| X[修复 Agent 按问题 ID 逐项修改]
    X --> N[新版本 vN+1]
    N --> V
    B -->|无| A[needs_attention]
```

模型请求失败、输出与角色契约不匹配或文件写入失败时，执行会进入 `failed`。已生成的版本保留。工作流不执行上传或生成的 Python 源码。

## 依赖关系

| 模块 | 它回答的问题 |
| --- | --- |
| [应用入口](src/se02/application.py) | CLI 与 Web 如何使用同一份服务配置，输入能否安全送入流程？ |
| [RunPlan](src/se02/domain/plan.py) | 当前版本来自谁，还剩几轮修复，能否采用这份审查结果？ |
| [Workflow](src/se02/workflow/engine.py) | 本次需要哪些角色，下一步是修复、通过还是转交人工？ |
| [NodeRunner](src/se02/workflow/nodes.py) | 每个角色收到什么输入，输出是否符合版本和问题 ID 约束？ |
| [RunJournal](src/se02/workflow/journal.py) | 哪些产物和消息已经持久化，何时可以发布节点完成事件？ |
| [ArtifactStore](src/se02/storage/filesystem.py) | 如何隔离运行目录、保留历史并原子替换单个状态文件？ |

## 以一次修复为例

运行 `python -m se02 demo --scenario repair_pass`。编码角色先生成含有空输入缺陷的 `total`，审查角色指出空列表返回了 `None`。修复角色收到同一份任务、v1 与问题报告，随后生成 v2。审查角色对 v2 重新判断。

| 节点 | 读取 | 产物 |
| --- | --- | --- |
| coder | task.json | code/v1.py 与 code/v1.json |
| review_0 | 任务与 v1 | reviews/review_0.json |
| repair_1 | 任务、v1 与第一份失败报告 | fixes/fix_v2.json 与 v2 源码、元数据 |
| review_1 | 任务与 v2 | reviews/review_1.json |

每次产物发布后，工作流先保存对应消息及状态文件，最后发出节点完成事件。修复成功后立即清除指向旧报告的最终引用，直至新版本复审完成。通信日志可通过 `messages.jsonl` 中的 `payload_ref` 与磁盘文件一一核对。

## 查看一次已结束的运行

[RunReader](src/se02/storage/reader.py) 仅打开规定名称的常规文件，拒绝链接、超过 2 MiB 的单个文件和截断的 JSONL。消息最多 32 条，事件最多 128 条，足以覆盖内置流程的两次修复和模型重试。

1. [归档检查](src/se02/inspection/archive.py) 对照状态索引与实际产物，将源码和相应 JSON 逐字节核对。每份修复必须覆盖前一轮问题，并产生相同的下一个代码版本。
2. [顺序检查](src/se02/inspection/timeline.py) 复核角色之间的消息及节点顺序。每次模型尝试属于在运行的节点，重试不增加修复计数。
3. [命令行摘要](src/se02/inspection/summary.py) 只输出复核需要的字段。[网页](src/se02/web/projection.py) 另核对任务、上限和上传原稿，才允许浏览并下载通过审查的版本。

核对范围是多份本地记录之间的一致性。它无法证明所有文件都来自可信作者。执行中只显示已完整写入的事件行，不把中间产物当作交付版本。

## 失败与重试

- 修复上限为 0 至 2。设为 0 时只审查。一次 HTTP 重试仍属于当前节点，不占用修复次数。
- 状态文件只在写入成功后替换。多个文件之间没有事务保证。突然断电可能留下未被状态快照引用的文件。
- 无法记录失败时，返回值仍报告失败，并在 `persistence_errors` 中保留额外错误。
- 允许替换模型适配器、角色或增加本地检查。自定义角色仍须通过输出校验。示例可见[工作流说明](docs/WORKFLOW_GUIDE.md)。

更多说明见[目录与契约](docs/MODULE_GUIDE.md)、[命令行](docs/CLI_GUIDE.md)、[HTTP 模型适配](docs/HTTP_PROVIDER.md)、[Web 接口](docs/WEB_UI.md)及[验收矩阵](docs/ACCEPTANCE.md)。
