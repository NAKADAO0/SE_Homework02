# 验收与交付

自动测试使用固定响应和本机 HTTP 服务。下面的测试链接可以直接定位到对应实现。

## 1. 核心验收用例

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

## 并行执行验收

- [调度和结果核对](../tests/test_comparison.py)用线程同步屏障验证三组任务同时开始，比较初稿与验收标准，并区分上限为 0、无解和中断三种情况。
- [网页对照测试](../tests/test_web_comparison.py)核对并发隔离、启动前写入失败、服务重启、单个分支损坏与独立恢复。浏览器测试切换各组结果，并核对下载权限。

## 2. 人工语义验收

选择 [空列表求和](../examples/tasks/sum.txt)、[括号配对](../examples/tasks/brackets.txt) 或 [按顺序去重](../examples/tasks/unique.txt) 的题面，按 [命令行说明](CLI_GUIDE.md) 配置模型。发送前确认题面与源码适合交给所选服务。

逐条核对正常输入和边界条件，检查报告中的问题能否复现、修复说明能否对应到问题 ID，并查看新版本的复审结论。固定响应测试只能验证流程，模型生成代码的业务正确性仍需单独检查。

## 3. 课程评分映射

| 维度 | 权重 | 展示证据 |
| --- | --- | --- |
| 流程完整性 | 40% | 端到端 CLI 演示、成功与异常终态、完整产物 |
| Agent 协作 | 30% | 结构化消息、输入输出版本关联、审查驱动修复 |
| 可扩展性 | 20% | 统一 Agent/Provider 契约、角色注册及依赖隔离说明 |
| 文档 | 10% | README、流程图、架构、使用方法、验收结果 |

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

浏览器验收覆盖五种离线场景、零修复预算、桌面与窄屏、恢复历史记录、用例行号定位、故障恢复、从 v1 视图下载已通过复审的 v2、UTF-8 上传及原始字节保留。
