# 运行目录与数据契约

项目 ZIP 的独立记录位于 `runs/web/projects/<id>/`，详见[项目记录和接口](PROJECTS.md)。本页其余内容介绍单文件工作流。

从项目根目录运行 `python -m se02 demo --scenario repair_pass --json`。若没有安装本项目，先按 [README](../README.md) 设置 `PYTHONPATH`。

| 路径 | 应当核对的内容 |
| --- | --- |
| run.json | 本次运行 ID、工作流版本、任务或上传入口、修复上限、本地检查类别和可选编排图 |
| task.json | 任务 ID、初始题面和语言 |
| task_update.json | 仅在有初稿后补充要求时出现，保留原任务 ID，供分析、审查和修复读取 |
| criteria.json | 仅在开启需求分析并成功生成后出现，包括目标函数和固定用例 |
| state.json | 当前状态、节点、已开始的修复次数、产物及消息引用 |
| code/vN.py 与 code/vN.json | UTF-8 原文、版本、父版本、生成说明 |
| reviews/review_I.json | 审查结论、问题列表及可选的用例依据，所指代码版本为 I+1 |
| fixes/fix_vN.json | 修复后的代码及按问题 ID 索引的修改说明 |
| messages.jsonl 与 messages/ | 顺序日志与单条消息，二者通过 message_id 关联 |
| events.jsonl | `phase` 区分节点状态 `node`、单次请求 `provider` 和图的分流决策 `route` |

`run.json` 不含题面、源码、服务地址、密钥或自定义函数名称。如果旧运行目录缺少该文件，就无法从实际修复次数推断用户原先设置的上限。

## 约束

1. [不可变领域对象](../src/se02/domain/models.py) 使用严格类型校验，拒绝未知字段。v1 没有父版本，后续版本只允许引用上一版。
2. 审查失败时必须至少包含一条问题。标记通过时不得有 blocker 或 major。修复说明必须覆盖对应报告的全部问题 ID。
3. 单次运行的消息只传递已登记的相对路径。运行目录之间不共享可变状态。单个目录由一个写入者管理。
4. 新产物以独占方式发布，已有版本不会被覆盖。状态文件按允许的状态转换更新。运行日志可能包含代码及任务文本，默认排除在 Git 和课程打包之外。

## 检查点和完整工作流

[存储示例](../examples/infrastructure_demo.py) 写入初稿、首次审查报告和角色消息后退出。输出中的 `current_node` 为 `awaiting_workflow`，`workflow_complete` 为 `false`。状态文件保留 `running` 表示流程尚未得出终态，此时没有后台任务在继续执行。

要查看修复和复审，请运行 `python -m se02 demo --scenario repair_pass`。它会新建一次完整运行。对这次运行使用 `inspect` 可核对最终代码、审查结果及消息引用。
