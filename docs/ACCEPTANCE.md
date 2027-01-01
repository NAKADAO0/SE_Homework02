# 验收矩阵与交付

[运费项目与求和实操](WALKTHROUGH.md) · [直接上传案例](FILE_EXAMPLES.md) · [架构与时序](../Design.md) · [首页](../README.md)

自动测试使用固定响应或本机 HTTP 服务。以下矩阵把输入、可观察的结果和对应测试分开列出。页面上的“复审通过”只覆盖当前流程启用的检查，下载后的项目还要用自己的测试验证。

## 文件与项目修改

| 场景 | 操作或输入 | 通过条件 | 对应测试 |
| --- | --- | --- | --- |
| 直接选择一个文件 | 上传带 BOM 和 CRLF 的 `去重.py`，预览后提交 | 预览时不调用模型。复审通过后直接下载原名文件，编码和换行保留 | [文件直传](../tests/test_direct_files.py) · [输入与断言](FILE_EXAMPLES.md) |
| 多文件共享一个任务 | 同时选择计费、调用、测试和两个原件，只勾选三个 Python 文件 | 计划涵盖三个相互依赖的文件。未选文本和二进制文件不进入模型请求，仍在完整包中 | [多文件范围](../tests/test_direct_files.py) · [调用与费率](FILE_EXAMPLES.md) |
| ZIP 项目 | 运行离线运费样例，对照旧包与新包 | 分析、编码、集成复审、修复、再次复审依次发生。7 个文件中 3 个变化，4 个未变化，空目录仍在 | [样例](../tests/test_project_example.py) · [归档](../tests/test_project_archive.py) |
| 重复或越界的路径 | 重名文件、目录冲突、ZIP 路径越界、链接、归档损坏、混选 ZIP 和普通文件 | 在调用模型前拒绝。合法的同名普通文件可分批添加并设置不同目录 | [输入检查](../tests/test_project_archive.py) · [浏览器](../scripts/check_workbench.py) |
| 预览后输入发生变化 | 变更文件名、字节、顺序或提交未获准的路径 | 拒绝不一致的摘要或范围，不能覆盖未选文件 | [摘要与范围](../tests/test_direct_files.py) · [范围及上限](PROJECTS.md) |
| 一批替换只有部分有效 | 返回不唯一、重叠或找不到的替换片段 | 整批不生效。允许返工时，修复角色仍收到最近一次有效快照 | [片段替换](../tests/test_project_edits.py) · [角色交接](../tests/test_project_agents.py) |
| 模型通过，本机发现遗漏 | 修改函数签名，调用处缺少必填参数 | 集成检查仍能要求修复。额度用尽进入 `needs_attention`，有效差异可看，不能下载 | [集成复审](../tests/test_project_agents.py) · [项目接口](../tests/test_project_web.py) |
| 查看差异与下载 | 切换“差异”“修改前”“修改后”，刷新后重新查看，再下载单个变更文件和完整 ZIP | 变更序号、旧行号与新行号能对应原文，单独下载的文件和包内成员字节一致 | [行号与换行](../tests/test_project_edits.py) · [下载核对](../tests/test_direct_files.py) |
| 记录或下载包异常 | 更换归档、损坏差异文件、模拟模型异常 | 不返回未通过核验的文件，请求异常不会把服务凭据写入失败说明 | [存储和下载](../tests/test_project_web.py) |
| 交付包中的文档 | 解压源码，从 [Desgin.md](../Desgin.md) 进入设计文档，再打开操作截图 | 正文仍由 [Design.md](../Design.md) 维护，兼容文件和图片可在包内找到 | [打包清单](../tests/test_packaging.py) · [解压检查](../tests/test_distribution.py) |

## 项目复审与独立业务验收

| 场景 | 可复现的操作 | 预期结果 | 核验入口 |
| --- | --- | --- | --- |
| 固定用例 | 为订单配置 99、100、101 元及会员订单，使用相对导入和函数别名 | 实际结算分别为 107、100、101 元，会员免运费。整数与布尔值区分比较 | [函数与调用链](../tests/test_project_acceptance.py) · [完整用例](../examples/acceptance/shop.json) |
| 接口正确、金额不符 | 在受控样例中将运费条件换为 `> 100`，复审给出通过 | `threshold` 所对应的 100 元边界实际收取 108 元。待处理状态保留差异，两种下载均拒绝 | [独立否决与下载重算](../tests/test_project_gate.py) |
| 不支持求值 | 目标使用动态调用、外部依赖、过深递归或超限循环 | 显示受阻或超限，保留原因，禁止放行。未配置用例显示未配置 | [求值边界](../tests/test_project_acceptance.py) · [停止条件](../tests/test_project_routing.py) |
| 分支并发 | 让角色复审、接口检查、引用统计与用例求值在同一屏障等待 | 四路都到达才能继续。每轮有起止时间、候选摘要和固定的合并顺序 | [协作追踪](../tests/test_project_trace.py) |
| 需求到文件 | 关联一条规则与多个文件，修复调用方的缺参问题 | 规则编号、文件差异行、符号、问题编号与解决状态可追溯。负向断言中预期的参数异常不会误伤普通调用 | [定位测试](../tests/test_project_trace.py) |
| 优先复测 | 通过初稿后补充要求改变计费门槛，首轮只失败一项 | 只授权有具体问题的文件，退回项先复测，再检查关联调用方和其他用例 | [在线结果](PROJECT_REVIEW.md) · [定向修复](../tests/test_project_routing.py) |
| 停止自动修复 | 使用默认规则，重复相同问题、返回越界修改或声明缺少授权 | 不再请求模型。未解决问题与最近有效差异可查，越界批次不覆盖已完成的工作 | [分流判定](../tests/test_project_routing.py) |
| 确认与超时 | 每轮人工确认，刷新后继续，拒绝、重复提交过期选择或关闭服务 | 只有当前有效选择能触发一次修复。拒绝和超时转人工，用过的凭据失效 | [同源接口](../tests/test_project_decision.py) · [浏览器](../scripts/check_workbench.py) |
| 交付完整性 | 更换已通过包的 100 元条件、用例或记录数据，再请求下载 | 重新校验被选成员、摘要和业务证据，单文件与完整包均不能绕过检查。已有未配置用例的记录仍可读 | [交付核验](../tests/test_project_gate.py) |

## 按功能运行测试

在仓库根目录先设置 `PYTHONPATH`。下列命令分别检查项目、直接上传、并行核对、工作流图和独立验收。使用 `discover -s tests` 可同时加载同目录的 HTTP 测试辅助模块。完整测试和浏览器命令在本文末尾。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m unittest discover -s tests -p "test_project*.py" -v
python -m unittest discover -s tests -p "test_direct_files.py" -v
python -m unittest discover -s tests -p "test_parallel*.py" -v
python -m unittest discover -s tests -p "test_graph*.py" -v
python -m unittest discover -s tests -p "test_acceptance*.py" -v
```

## 1. Python 工作流核心用例

| 场景 | 对应测试 | 预期结果 |
| --- | --- | --- |
| 任务为空、超长或路径无效 | [输入校验](../tests/test_cli.py) | 退出码 2，模型请求数为 0 |
| 首次审查通过 | [工作流分支](../tests/test_workflow.py) | 编码和审查完成，修复节点跳过，退出码 0 |
| 首次退回、修复后通过 | [HTTP 端到端测试](../tests/test_http_e2e.py) | 三个角色均参与，v1 和 v2 各有一份对应的审查报告 |
| 审查持续退回 | [修复预算](../tests/test_workflow.py) | 默认上限下修复两次、审查三次，状态为 `needs_attention`，退出码 3 |
| 审查报告格式无效或版本错配 | [角色契约](../tests/test_agents.py) 和 [节点调度](../tests/test_workflow.py) | 停止后续节点，状态为 `failed`，退出码 1 |
| 临时请求错误后恢复 | [请求重试](../tests/test_http_e2e.py) | 同一节点发起两次请求，`repair_count` 只统计工作流的修复次数 |
| 超时或鉴权失败 | [HTTP 客户端](../tests/test_http_provider.py) | 默认配置下超时最多尝试两次，鉴权失败只尝试一次 |
| 产物写入失败 | [持久化异常](../tests/test_workflow.py) | 返回非零退出码，已保存的产物可检查 |
| 两次独立运行 | [运行隔离](../tests/test_workflow.py) | 运行目录、消息与代码版本分别保存 |
| 配置不完整或任务含密钥 | [入口校验](../tests/test_entry_points.py) 和 [验收脚本](../tests/test_live_acceptance.py) | 报错退出，既不发送请求也不写入任务 |
| 从本机 HTTP 服务读取模型响应 | [模型验收](../tests/test_live_acceptance.py) | 环境变量优先于 TOML，按修复上限执行，导出内容不含测试凭据 |

## 验收标准与故障恢复

- [角色间的用例传递](../tests/test_analyst_workflow.py) 检查需求分析、编码、初审、修复和复审共用一份用例。对用例内容或源码的未授权改动会导致归档检查失败。
- [恢复测试](../tests/test_recovery.py) 验证中断恢复、受损文件拒绝、重启后重新读取、保留原记录和跳过已完成模型请求。

## 验证画布会改变执行

- [图的结构和分流规则](../tests/test_flow_graph.py)覆盖断线、重复出口、跳过复审和不同退回条件。[实际运行](../tests/test_graph_execution.py)核对顺序、消息引用、分支复算和中断恢复。
- [同一初稿的三条路径](../tests/test_changed_requirements.py)使用仓库中的去重题目和编排图，在本机 HTTP 服务上只改变补充要求或严重程度门槛，核对实际请求数分别是 3、5、3。
- [网页确认](../tests/test_web_designer.py)检查超时、重复操作和运行记录。[命令行](../tests/test_graph_cli.py)检查导出文件、无人确认和用量字段。
- [浏览器检查](../scripts/check_workbench.py)实际操作画布、运行并查看路径。手工复现步骤见[编排指南](DESIGNER.md)。

## 并行执行验收

- [角色注册](../tests/test_review_registry.py)覆盖端口、重复标识、行号和原稿签名。[并行调度](../tests/test_parallel_workflow.py)用同步屏障要求主审、独立用例和两个自定义角色同时进入同一轮，复核聚合顺序、拒绝无效输出和恢复行为。
- [动态分流](../tests/test_behavior_progress.py)在主审始终接受的条件下核对 2/6、5/6、6/6 三版独立结果，也覆盖停滞、退步和失败类别变化。
- [推导式测试](../tests/test_bounded_comprehensions.py)核对同义写法、短路、作用域、输入变更和资源上限。

- [调度和结果核对](../tests/test_comparison.py)用线程同步屏障验证三组任务同时开始，比较初稿与验收标准，并区分上限为 0、无解和中断三种情况。
- [网页对照测试](../tests/test_web_comparison.py)核对并发隔离、启动前写入失败、服务重启、单个分支损坏与独立恢复。浏览器测试切换各组结果，并核对下载权限。

同一初稿的实际运行如图。主审和独立功能验收分别指出空输入错误，接口核对和复杂度分析没有阻止交付的发现。进入修复后，四路分别检查下一版。

![并行核对页展示初稿四路结果、每路耗时和定位入口](screenshots/parallel-review.png)

## 2. 人工语义验收

选择 [空列表求和](../examples/tasks/sum.txt)、[括号配对](../examples/tasks/brackets.txt) 或 [按顺序去重](../examples/tasks/unique.txt) 的题面，按 [命令行说明](CLI_GUIDE.md) 配置模型。发送前确认题面与源码适合交给所选服务。

逐条核对正常输入和边界条件，检查报告中的问题能否复现、修复说明能否对应到问题 ID，并查看新版本的复审结论。固定响应测试只能验证流程，模型生成代码的业务正确性仍需单独检查。

### 两个实际模型样本

以下是 `deepseek-flash` 处理需求变更的两次观测。使用[先编码后分析](DESIGNER.md)的顺序，修复上限为 1，复审沿用初审的六项用例。重跑时模型生成的用例和代码可能不同。

| 原要求和补充要求 | 分流方式 | 初稿与终稿的具体差异 | 静态判断通过数 |
| --- | --- | --- | --- |
| [去重排序](../examples/tasks/distinct.txt)改为[保留首次出现顺序](../examples/tasks/distinct_change.txt) | 主要问题自动修复 | 输入 `[3,1,3,2,1]`，输出从 `[1,2,3]` 改为 `[3,1,2]` | 3/6 → 6/6 |
| [最大值首个下标](../examples/tasks/peak_index.txt)改为[末个下标](../examples/tasks/peak_change.txt) | 网页确认后修复 | 输入 `[4,1,4,0]`，输出由 0 改为 2。严格大于改为大于等于，并修正函数说明 | 4/6 → 6/6 |

去重样本的首次修复响应含有未声明字段，工作流拒绝该响应。恢复后仅重跑修复和复审。合计 6 次请求，其中 1 次未通过格式校验。最大值样本有 5 次请求，等待确认期间刷新网页，确认前未发起修复。

独立核对方法是先人工检查两份候选函数，再用可信的等价实现做有限枚举。用 `-7、-1、0、2、9` 组成长度 0 到 6 的所有列表，每题 19,531 组。去重的期望值按“当前元素不在左侧前缀中”筛选。最大值下标按“数值、下标”二元组取最大值，空列表期望为 −1。按新要求比较，两个初稿分别有 17,314 和 9,445 组输出不符，两个终稿在该集合均未发现反例。此检查独立于程序的静态审查，不覆盖其他题目或全部整数输入。

## 3. 独立功能验收

使用 `--acceptance` 加载[本机用例](BEHAVIOR.md)。本机检查与每轮主审并行求值，汇总前会核对格式，使用独立编写的输入和预期，不使用模型给出的用例作为真值。

| 需要验证的行为 | 可复现测试 | 预期结果 |
| --- | --- | --- |
| 边界值、输入修改、类型和资源上限 | [受限求值](../tests/test_behavioral_acceptance.py) | 区分布尔与整数，检测输入修改和对象复用，遇到不支持的操作停止求值 |
| 静态误判和分流 | [工作流](../tests/test_acceptance_workflow.py) | 即使静态判断全部通过，空列表求和返回 `None` 也必须修复或转人工 |
| 历史核验和终稿下载 | [命令行与网页](../tests/test_acceptance_entry_points.py) | 更换用例、篡改结果或缺失证据后无法下载，普通摘要不包含用例值 |

一次 `deepseek-flash` 需求变更实测使用[末次下标用例](../examples/acceptance/peak_last.json)，先生成取首次的初稿，再指定并列取末次。原始审查第一次响应给已满足的用例附加了缺陷编号，未通过格式校验。恢复时复用了初稿和分析结果，从审查节点继续，前后合计 6 次模型请求。静态判断由 3/5 变为 5/5，本机用例由 4/7 变为 7/7。另用上述 19,531 个输入直接检查这次生成的两个函数，初稿有 9,445 项不符，修复稿全部符合。该集合只覆盖有限输入。

作为独立对照，另一次请求保留同一初稿和取首次的题面，故意给本机用例指定取末次的规则，并将修复上限设为零。模型按原题面判断通过。本机仅通过 4/7 项，流程进入 `needs_attention`。这说明需求与测试不一致时也会停止交付，此时应首先核对需求。

## 4. 打包与解压检查

从项目根目录执行以下命令。Linux 或 macOS 请先设置 `export PYTHONPATH=src`。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m unittest discover -s tests -v
python scripts/build_release.py
Get-FileHash dist/SE_Homework02-source.zip -Algorithm SHA256
Get-Content dist/SE_Homework02-source.zip.sha256
```

两条命令报告的摘要应相同，大小写可以不同。解压包中的 `MANIFEST.json` 列出每个文件的大小和摘要。测试会连续打包两次，在独立目录运行四个离线场景，核对退出码、软件版本和修复次数。

[节点完成顺序](../tests/test_run_journal.py)、[不同预算的分支](../tests/test_review_plan.py)、[运行元数据与旧记录兼容](../tests/test_run_metadata.py)及[解压包测试](../tests/test_distribution.py)可分别复跑。

## 5. 检查运行历史与网页

运行 [记录一致性测试](../tests/test_run_inspection.py) 和 [Web 下载校验](../tests/test_web_inspection.py)。缺失版本、错配审查、伪造消息去向、乱序事件或截断的日志都应阻止下载。失败记录也可以复核，检查成功并不改变原终态。

浏览器检查是可选开发依赖，使用临时目录、随机本机端口和固定模型响应。应用启动和标准库测试不要求 Playwright。先按上文设置 `PYTHONPATH`。

```powershell
python -m pip install "playwright>=1.49,<2"
python -m playwright install chromium --only-shell
python scripts/check_workbench.py
```

浏览器验收覆盖独立用例导入、版本切换、未通过时禁用下载、五种离线场景、零修复预算、桌面与窄屏、恢复历史记录、用例行号定位、故障恢复、从 v1 视图下载已通过复审的 v2、UTF-8 上传及原始字节保留。项目工作台还检查文件追加、相对目录、取消勾选、逐文件下载以及 ZIP 中未选内容的保留。
