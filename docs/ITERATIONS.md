# 三角色工作流的迭代记录

## 0.4.0 · 导入基线

本仓库从已有的三角色工作流开始记录。保留任务输入、上传源码、审查与修复循环、文件持久化、离线示例和标准库 HTTP 接口。运行日志、个人提交包和服务凭据独立保存。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m unittest discover -s tests -q
python -m se02 demo --scenario repair_pass
```

基线验收要求第一版被退回，第二版审查通过。固定响应仅用于验证流程。每个版本分别保存源代码与审查报告。
