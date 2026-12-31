# 验收与交付计划

离线用例覆盖工作流和本地 HTTP 测试服务。真实模型验收需单独配置，使用前确认源码可发送。

## 1. 核心验收矩阵

| 场景 | 对应需求 | 预期证据 |
| --- | --- | --- |
| 空任务、超长任务或无效路径 | F01 | Agent 未启动，退出码 2，明确错误 |
| 首次审查直接通过 | F02、F03、F05 | 编码和审查完成，修复 skipped，退出码 0 |
| 审查拒绝、一次修复后通过 | F02—F07 | 三角色协作、v1/v2、两份版本匹配报告，状态 succeeded |
| 持续拒绝 | F05 | 恰好两次修复、三次审查，needs_attention，退出码 3 |
| 审查报告格式无效或版本错配 | F03、F10 | 不进入错误的下游节点，failed，退出码 1 |
| 超时后重试成功 | F09、F10 | 同节点两次尝试，不重复增加 repair_count |
| 超时重试仍失败或鉴权失败 | F09、F10 | 前者最多两次尝试，后者一次；失败定位清楚 |
| 保存产物时失败 | F07、F10 | 非零退出，不输出 succeeded；已有产物可检查 |
| 两次独立运行 | F06、F07 | 不同运行目录、消息与代码版本均不串线 |
| 替换模型实现 | F09 | 相同角色与编排契约下分别使用 Mock、真实 Provider |
| 模型配置缺失 | F09 | 配置错误退出码 2，不静默使用 Mock |

## 2. 人工语义验收

准备三个小型 Python 纯函数任务：空列表求和、括号配对校验、保留顺序的列表去重。每个任务明确正常、边界和无效输入的预期行为。检查候选代码与需求是否相符、报告能否指出可复现问题、修复是否对应问题 ID。

Mock 场景使用预置响应验证调度；人工语义验收使用真实模型产物并记录判断理由。固定场景通过不能证明模型能力，也不能证明任意代码正确。

## 3. 课程评分映射

| 维度 | 权重 | 展示证据 |
| --- | --- | --- |
| 流程完整性 | 40% | 端到端 CLI 演示、成功与异常终态、完整产物 |
| Agent 协作 | 30% | 结构化消息、输入输出版本关联、审查驱动修复 |
| 可扩展性 | 20% | 统一 Agent/Provider 契约、角色注册及依赖隔离说明 |
| 文档 | 10% | README、流程图、架构、使用方法、验收结果 |


## 4. 版本与分发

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

验收覆盖四种离线场景、零修复预算、桌面与窄屏、恢复历史记录、从 v1 视图下载已通过复审的 v2、UTF-8 上传及原始字节保留。
