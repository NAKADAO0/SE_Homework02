# 三角色工作流的迭代记录

## 0.5.0 · 可核对的运行过程

1. [087db6c](https://github.com/NAKADAO0/SE_Homework02/commit/087db6cc413814790dd7f5557726ee7692d0a157) 拆分单次运行记录，完成事件等待产物、消息和状态保存。
2. [fcedff7](https://github.com/NAKADAO0/SE_Homework02/commit/fcedff7ad4a269ad4a20f2c79215ca6bfb984db1) 将审查分支、预算和角色调用分开。每次复审绑定一个代码版本。
3. [285146d](https://github.com/NAKADAO0/SE_Homework02/commit/285146df54148ee6f6a382db07257117d2eed91c) 新增 `run.json`，记录运行 ID、程序版本、入口、检查类别与修复预算。0.4.0 的运行目录可以继续查看。
4. [f986433](https://github.com/NAKADAO0/SE_Homework02/commit/f986433f02a4ea457ddcee1d35a37434ad1bd9f7) 统一 CLI 和 Web 的配置装配，在写入之前检查输入。
5. [1cd2276](https://github.com/NAKADAO0/SE_Homework02/commit/1cd227673864aed7506fd5525ed0b72e9fb24934) 增加 Windows 和 Linux 的解压包验收。可核对[两套环境的实际运行记录](https://github.com/NAKADAO0/SE_Homework02/actions/runs/52885252995)。

相关运行使用离线响应和本地 HTTP 测试服务。真实模型的回答质量不在这次验证范围内。

## 0.4.0 · 导入基线

本仓库从已有的三角色工作流开始记录。保留任务输入、上传源码、审查与修复循环、文件持久化、离线示例和标准库 HTTP 接口。运行日志、个人提交包和服务凭据独立保存。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m unittest discover -s tests -q
python -m se02 demo --scenario repair_pass
```

基线验收要求第一版被退回，第二版审查通过。固定响应仅用于验证流程。每个版本分别保存源代码与审查报告。
