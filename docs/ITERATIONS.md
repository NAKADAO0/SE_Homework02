# 三角色工作流的迭代记录

## 0.6.0 · 历史核验与可操作的离线工作台

基于 [PR #1](https://github.com/NAKADAO0/SE_Homework02/pull/1) 的 [8162767](https://github.com/NAKADAO0/SE_Homework02/commit/8162767ad20669fed19277f6c8e4369448dfe10e) 继续开发。首轮工作流的[跨平台检查](https://github.com/NAKADAO0/SE_Homework02/actions/runs/52885975806)与本轮增量分别可查。

| 提交 | 本轮改动 | 验证 |
| --- | --- | --- |
| [882627d](https://github.com/NAKADAO0/SE_Homework02/commit/882627d7f2270751c5edc3c818528b3cb53f661d) | 限制历史文件名、大小和 JSONL 完整性 | test_run_reader.py |
| [497e7d8](https://github.com/NAKADAO0/SE_Homework02/commit/497e7d8f557d2333ad72b0a428d68d6138359492) | 核对源码、版本、报告和修复说明 | test_run_inspection.py |
| [8a30219](https://github.com/NAKADAO0/SE_Homework02/commit/8a302192bb29d4eff49522112919dedfa43a8196) | 核对消息路由、节点顺序和请求重试 | TimelineTests |
| [c6af9de](https://github.com/NAKADAO0/SE_Homework02/commit/c6af9de354331fd14f61ca5f7ac390ff61822bf3) | 从命令行查看已保存的运行 | test_inspect_cli.py |
| [bd47957](https://github.com/NAKADAO0/SE_Homework02/commit/bd47957ede61300d0179219fc9fe32b2c65ee316) | 网页使用同一份已核验记录决定能否下载 | test_web_inspection.py |
| [2fb95db](https://github.com/NAKADAO0/SE_Homework02/commit/2fb95db1c5c159f280b5d75d608568193f181d5c) | 对被拒绝的上传限时读取剩余数据，避免连接重置 | test_web.py |
| [35f8164](https://github.com/NAKADAO0/SE_Homework02/commit/35f8164674d2f3739f9af19440bbeba339ffb103) | 提供离线场景、版本对比、消息、事件和历史记录 | [操作步骤](WEB_UI.md) |
| [de78348](https://github.com/NAKADAO0/SE_Homework02/commit/de78348db960ec270031edc1b3c9041c7e4e3e5a) | 增加桌面与窄屏浏览器验收 | [验收脚本](../scripts/check_workbench.py) |

在独立目录运行 0.4.0 的四个离线场景，再交由新检查器读取。四种原始终态均能复核，旧记录的工作流版本和预算仍为空。可用 [CLI 指南](CLI_GUIDE.md) 在本地复现当前版流程。

## 0.5.0 · 可核对的运行过程

1. [087db6c](https://github.com/NAKADAO0/SE_Homework02/commit/087db6cc413814790dd7f5557726ee7692d0a157) 拆分单次运行记录，完成事件等待产物、消息和状态保存。
2. [fcedff7](https://github.com/NAKADAO0/SE_Homework02/commit/fcedff7ad4a269ad4a20f2c79215ca6bfb984db1) 将审查分支、预算和角色调用分开。每次复审绑定一个代码版本。
3. [285146d](https://github.com/NAKADAO0/SE_Homework02/commit/285146df54148ee6f6a382db07257117d2eed91c) 新增 `run.json`，记录运行 ID、程序版本、入口、检查类别与修复预算。0.4.0 的运行目录可以继续查看。
4. [f986433](https://github.com/NAKADAO0/SE_Homework02/commit/f986433f02a4ea457ddcee1d35a37434ad1bd9f7) 统一 CLI 和 Web 的配置装配，在写入之前检查输入。
5. [1cd2276](https://github.com/NAKADAO0/SE_Homework02/commit/1cd227673864aed7506fd5525ed0b72e9fb24934) 增加 Windows 和 Linux 的解压包验收。可核对[两套环境的实际运行记录](https://github.com/NAKADAO0/SE_Homework02/actions/runs/52885252995)。

相关运行使用离线响应和本地 HTTP 测试服务。真实模型的回答质量不在这次验证范围内。

## 0.4.0 · 导入基线

本仓库从已有的三角色工作流 [96fdcf5](https://github.com/NAKADAO0/SE_Homework02/commit/96fdcf582179c63027feef9700dc8642a63b36b8) 开始记录。保留任务输入、上传源码、审查与修复循环、文件持久化、离线示例和标准库 HTTP 接口。运行日志、个人提交包和服务凭据独立保存。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m unittest discover -s tests -q
python -m se02 demo --scenario repair_pass
```

基线验收要求第一版被退回，第二版审查通过。固定响应仅用于验证流程。每个版本分别保存源代码与审查报告。
