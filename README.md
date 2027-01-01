# Lab2 · FlowReview 代码审查与修复工作流

FlowReview 可以直接修改一个文件、一组相关文件或整个 ZIP 项目。可以在浏览器里查看各个 Agent 的判断、检查代码差异，再下载通过复审的结果。

| 任务 | 工作台入口 | 可查看的结果 |
| --- | --- | --- |
| 修改源文件、联动调用方和测试，或处理完整项目 | **单文件 · 多文件 · ZIP** | 追踪需求、逐文件差异与退回项。可配置独立业务用例，复审通过后单独下载修改稿或打包全部文件 |
| 修改已有 Python 函数 | **上传代码** | 以原文件作为 v1，按问题修复并复审，可选独立功能验收 |
| 从题面生成代码 | **在线需求** | 拖拽编排分析和编码的先后顺序，按审查结论决定后续节点 |
| 不使用密钥体验协作 | **离线示例**或项目页的**运行离线样例** | 固定响应搭配实际工作流、检查和下载 |

[四个角色如何处理 100 元边界](docs/PROJECT_REVIEW.md) · [离线实操](docs/WALKTHROUGH.md) · [单文件与多文件实操](docs/FILE_EXAMPLES.md) · [架构与时序](Design.md) · [命令行说明](docs/CLI_GUIDE.md) · [验收矩阵](docs/ACCEPTANCE.md) · [工程笔记](工程笔记/README.md)

![项目工作台展示运费项目的三份文件差异，订单入口补传会员身份后通过复审](docs/screenshots/project-review.png)

## 在浏览器中修改项目

在仓库根目录运行以下命令，使用 Python 3.11 或以上版本。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m se02.web --port 8763
```

打开[项目工作台](http://127.0.0.1:8763/project)，点击“运行离线样例”。运费函数增加了必填参数，订单调用方漏传了参数。展开“复审依据”，切回第 1 轮查看缺参的调用行和 6 条受影响的用例。修复角色只改订单入口，复审时再核对运费定义和测试。第 2 轮通过 6/6 后，可逐个查看三份差异。

使用自己的文件时，先按[模型配置说明](docs/CLI_GUIDE.md)设置服务端密钥，再以 `python -m se02.web --port 8763 --config config.example.toml` 启动。上传后在本机预览目录，选择相关文件，填写需求并开始协作。只有所选内容、需求和协作所需的上下文会发给模型。复审通过后可以按需下载。

| 上传方式 | 如何选择 | 下载结果 |
| --- | --- | --- |
| 单文件 | 选择一个源码或文本文件，填写修改要求 | 保留文件名和扩展名的修改稿。指定新增文件时可下载完整 ZIP |
| 多文件 | 多选或拖入一组文件，也可逐次添加。用“目录”设置相对路径 | 可分别下载每个变更文件，也可打包下载所选和未选的全部文件 |
| ZIP 项目 | 单独上传一个 ZIP，选择要交给模型的文件 | 可逐个下载变更文件，或下载保留原目录及资源的完整 ZIP |

上传文件合计最多 20 MiB，ZIP 解压后最多 64 MiB。可选最多 48 个文件，文本合计 128 KiB。工作台不会运行上传项目，请检查差异并自行运行适用的测试。更多限制和接口见[项目使用指南](docs/PROJECTS.md)。

### 给项目加一份独立验收

展开“分流与独立验收”，选择“按修复进展决定”或“每轮人工确认”等规则。“载入运费规则样例”后，选择“运费示例”即可填入[六条业务用例](examples/acceptance/shop.json)。用例由本机在每轮对同一份候选代码求值，修复角色只收到文件、失败数量和原因等摘要。启用后，任一用例未通过或无法求值都会阻止下载。

一次 [DeepSeek Flash 多文件任务](docs/PROJECT_REVIEW.md)中，初稿完成后收到补充要求，普通订单满 100 元就应免邮。首轮接口检查通过，但恰好 100 元时实际收取 108 元。修复角色只修改了运费定义和边界测试。复审先重测失败项，再核对其余用例及订单调用方，最终 6/6 通过。

## 三分钟复现单文件工作流

在本仓库根目录打开 PowerShell。以下命令使用 Python 3.11 或以上版本和标准库，无需 API 密钥。Linux 或 macOS 下将第一行换成 `export PYTHONPATH=src`。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m se02 demo --scenario repair_pass
python examples/review_checks_demo.py
python -m se02 acm-review --source src/se02/examples/cses1643_v1.py
```

| 入口 | 看什么 | 应得到的结果 |
| --- | --- | --- |
| `demo` | 编码、审查、修复和复审四个节点 | 空列表求和由 `None` 改为 `0`，一次修复后成功 |
| `review_checks_demo.py` | 示例自定义规则如何参与每轮审查 | `SUM_RETURNS_NONE` 退回第一版，第二版交给审查 Agent |
| `acm-review` | 同一题目的两个版本 | v1 把全负数的最大子段和算成 0，v2 用首元素初始化，正确结果为 −3 |

三个入口都使用固定的离线示例。CSES 1643 演示只识别配套源码及修复版。审查通过表示当前检查接受了候选代码，业务正确性仍需独立测试。

## 检查函数的实际返回值

在工作台点“独立功能验收”，填入求和样例或导入[用例文件](examples/acceptance/sum.json)。运行后选择不同的代码版本，“功能验收”会显示每组输入、期望、实际结果和失败原因。“验收用例”展示需求分析和审查 Agent 的静态判断。

```powershell
$run = python -m se02 demo --scenario repair_pass --with-analyst --acceptance examples/acceptance/sum.json --quiet --json | ConvertFrom-Json
python -m se02 inspect $run.run_dir --show-cases
```

这份文件有 6 个用例。初稿的空列表结果为 `null`，只通过 5 项。修复稿返回 `0`，6 项均通过。指定独立用例后，原审查和本机验收都通过才可交付。未指定时显示“功能未验证”。本机只对受支持的单个纯函数做受限求值，不会导入提交的模块。支持范围与更多样例见[功能验收说明](docs/BEHAVIOR.md)。

## 同一版代码的并行审查

在画布上将“接口核对”和“复杂度分析”拖到审查节点，也可点击启用。每次审查时，主审、可选的本机用例和这些角色读取同一版源码。接口核对会阻止遗漏公开函数、意外修改调用签名的版本通过。复杂度分析给出循环与分支位置，供人工查看。两个内置核对角色均在本机运行。

```powershell
$run = python -m se02 demo --scenario repair_pass --with-analyst --parallel-agent signature --parallel-agent complexity --acceptance examples/acceptance/sum.json --quiet --json | ConvertFrom-Json
python -m se02 inspect $run.run_dir
python examples/parallel_review.py
```

“并行核对”页签按版本展示各路耗时、结论和可定位的源码行。第三条命令通过[注册示例](examples/parallel_review.py)新增一个检查可变默认参数的角色。[扩展说明](docs/WORKFLOW_GUIDE.md)介绍如何接入工作流和本机网页。

## 动手编排一条工作流

保持上面的 `PYTHONPATH` 设置，执行 `python -m se02.web --port 8763`，打开[本机工作台](http://127.0.0.1:8763)。

1. 选择“离线示例 → 修复后通过”，点“编排工作流”。选“先分析再编码”，把分析节点拖到编码节点上，观察箭头变为先编码、后分析。
2. 选择“每轮人工确认”并“应用到工作台”。点“运行示例”，在第一次退回时检查源码和报告。确认修复后，打开“查看执行路径”核对两次审查。
3. 把规则改为“仅严重问题”并应用。若已导入独立用例，先移除后再运行。此时主审的 `major` 问题会转人工，修复次数为 0，终稿不能下载。保留六条求和用例时，独立验收失败会引入 `blocker`，流程仍会修复。两种结果见[分流实操](docs/WALKTHROUGH.md)。

可导出 JSON，用 `python -m se02 demo --scenario repair_pass --graph examples/flows/change.json` 运行配套的[流程图](examples/flows/change.json)。[编排指南](docs/DESIGNER.md)还给出在线需求变更与离线对照实验。在 Python 工作台选择“上传代码”时，原稿直接进入审查，跳过编码角色。在项目工作台直接选择单个文件时仍会先分析再编码。

## 观察四个角色如何协作

```powershell
$run = python -m se02 demo --scenario repair_pass --with-analyst --quiet --json | ConvertFrom-Json
python -m se02 inspect $run.run_dir
```

| 角色 | 在本例中作出的决定 | 可核对的文件 |
| --- | --- | --- |
| 需求分析 | 把求和要求拆成混合整数、空列表和全负数三个用例 | `criteria.json` |
| 编码 | 生成实现并记录函数行为，单文件上传入口直接保留原稿 | `code/v1.py` |
| 审查 | 追踪空列表分支到第 2 行，给出 `EMPTY_SUM` 问题 | `reviews/review_0.json` |
| 修复 | 按问题编号修改空列表分支，交给审查角色复核 | `fixes/fix_v2.json`、`code/v2.py` |

再次审查使用原来的用例。输出中 `EMPTY=missed` 变为 `EMPTY=met`。这些判断来自对源码的静态分析，程序不会执行待审源码。离线求和示例的响应由固定数据提供，实际使用自己的代码时请配置模型服务。

## 用浏览器查看协作过程

在未应用自定义图的工作台中，先关闭可选的需求分析，保留 2 次修复额度。选择“修复后通过”并点击“运行示例”。

1. 初审指出 v1 在空列表时返回了 `None`。打开“差异”，可以看到 v2 去掉了错误的条件分支。
2. 在“角色消息”核对 11 条消息的收发方和产物路径。在“事件记录”检查第二次修复为什么跳过。
3. 勾选“需求分析 Agent”并再次运行。此时有 16 条消息。在“验收用例”中，分别点击空列表行的 v1 和 v2 标签定位源码。
4. 保留至少 1 次修复额度，切换到“修复时中断”。点击“从中断处继续”，新记录会复用已完成的分析、编码和初审，原记录保持不变。
5. 切换到“持续退回”，将修复上限设为 0。第一次退回就转为“待人工处理”，无法下载终稿。

页面上的离线示例使用固定响应，实际调用角色、写入版本并校验归档。完整说明见[网页操作和本机接口](docs/WEB_UI.md)。

## 并行对比修复上限

在“离线示例”选择“修复后通过”，勾选“需求分析 Agent”，点击“并行对比修复上限”。也可以运行 `python -m se02 compare --with-analyst`。三个独立流程使用同一道求和题，只改变允许的修复次数。

| 最多修复 | 实际修复 | 消息条数 | 结果 |
| ---: | ---: | ---: | --- |
| 0 次 | 0 次 | 7 | 初审发现空列表缺陷，转人工处理 |
| 1 次 | 1 次 | 16 | 修复后复审通过 |
| 2 次 | 1 次 | 16 | 复审已通过，第二次修复跳过 |

点选任意一组，检查它的代码、审查意见和角色消息。只在各组初稿、验收用例一致且记录均可核验时比较结果。模拟调用失败时，保留各组证据并停止推荐。对照功能只使用离线示例，不会上传代码或请求付费模型。

## 复核运行目录

```powershell
$run = python -m se02 demo --scenario repair_pass --quiet --json | ConvertFrom-Json
python -m se02 inspect $run.run_dir
python -m se02 inspect $run.run_dir --json
```

`inspect` 按运行 ID 核对版本、审查、修复、消息和事件，读取已结束的目录。有独立用例时重新核对每轮求值记录。退出码 0 表示记录通过核对。实际工作流结果见摘要中的 `status`。输出不含题面和源码正文。

## Python 工作流的执行与输出

```mermaid
flowchart TD
    T[题面与可选的需求分析] --> C[编码生成初稿]
    C --> V[当前代码]
    U[上传代码作为初稿] --> V
    V --> R[前置规则与代码审查]
    V --> E[可选的独立功能验收]
    V --> H[可选的并行核对]
    R --> D{汇总与分流}
    E --> D
    H --> D
    D -->|退回且允许修复| X[修复角色生成下一版]
    X --> V
    D -->|通过| S[交付终稿]
    D -->|转人工或额度用尽| N[保留报告并停止]
```

成功运行独立保存在各自的目录中。先读 `run.json` 核对软件版本、输入方式和允许的修复次数，再读 `state.json` 确认终态，沿 `messages.jsonl` 中的 `payload_ref` 找到对应版本。比较 `code/v1.py` 和 `code/v2.py`，再看 `reviews/review_0.json`、`fixes/fix_v2.json` 和 `reviews/review_1.json`。节点与模型尝试在 `events.jsonl` 中分开记录。使用编排图时还会记录每轮的分流目标和理由。运行失败会保留已完成的产物。

## 审查自己的代码

按 [CLI 说明](docs/CLI_GUIDE.md) 设置服务端环境变量 `SE02_API_KEY`。以下示例使用仓库自带的求和任务和有缺陷的第一版。换成自己的任务时，请同时替换 `--task` 和 `--source` 后面的路径。运行会把任务和代码发给配置的模型服务。省略 `--source` 可让编码 Agent 从任务生成 v1。

```powershell
python -m se02 run --task examples/tasks/sum.txt --source examples/sum_v1.py --check-syntax --config config.example.toml
python -m se02.web --port 8763 --config config.example.toml
```

`--check-syntax` 在每次审查前编译检查 Python 源码，不执行提交。发现语法错误时，该轮跳过模型审查，失败报告按原有预算交给修复 Agent。用 `--max-repairs 0` 可以只审查。通过命令行启用的检查仅作用于本次运行。

浏览器打开 [本地工作区](http://127.0.0.1:8763)，上传 UTF-8 的单个 Python 文件，最大 32 KiB。网页支持版本对照、报告、运行记录和下载。单文件上传入口跳过编码角色，直接以原文件作为 v1。

## 回归测试与交付

```powershell
python -m unittest discover -s tests -v
python scripts/build_release.py
```

新源码包位于 `dist/SE_Homework02-source.zip`，随附 SHA-256 校验值和包内清单。课程备份提交需使用本人学号和姓名命名。

- [架构说明](Design.md) 和 [编排扩展](docs/WORKFLOW_GUIDE.md) 解释版本绑定、角色替换与本地检查。
- [Web 接口](docs/WEB_UI.md) 和 [模型适配](docs/HTTP_PROVIDER.md) 说明配置、超时与错误。
- [验收用例](docs/ACCEPTANCE.md) 给出离线场景、对应测试和解压后的检查步骤。需要调用真实模型时，请按 [命令行说明](docs/CLI_GUIDE.md) 配置验收脚本。
- [存储示例](examples/infrastructure_demo.py) 在初审后保存检查点。要查看最终代码和复审结果，请使用上面的 `demo` 命令。
