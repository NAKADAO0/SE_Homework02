# 从一次拖拽到一次真实的分支决策

先按[网页说明](WEB_UI.md)启动服务。演示无需密钥。选择“在线需求”或“上传代码”时，运行会将相应内容发送给已配置的模型服务。

## 用一分钟验证连线生效

1. 选择“离线示例”和“修复后通过”。打开“编排工作流”，选择“先分析再编码”。
2. 把“需求分析”拖到“编码”上，或点“交换先后”。现在箭头从编码指向需求分析。把节点放到空白处只改变位置。
3. “最多修复”选 1 次，“退回后的处理”选“每轮人工确认”。点“应用到工作台”，再点“运行示例”。
4. 阅读第一版源码和 `EMPTY_SUM` 报告，选择“继续修复并复审”。用“查看执行路径”核对先后顺序、分支和审查节点的两次访问。再跑一次选择“转人工处理”，检查没有生成第二版且不能下载终稿。

从空白画布开始时，可以从节点库拖入或点击添加节点。拖动输出圆点到目标节点，或分别点击两端完成连接。选中连线可以断开。支持撤销、重做、自动布局和缩放。只有服务端确认流程完整后才可应用。

“保存到本机”按初稿来源保存到当前浏览器。导出 JSON 只包含节点、坐标、连线、规则与上限。换浏览器时可直接导入。导入期间不启动任务，不读取模型凭据。工作台的运行记录另存在本地，可能包含用户的源码和题面，请勿公开。

## 退回后谁来决定

服务端根据本轮报告、上一次报告和剩余额度选择出口。通过就交付，额度用尽就转人工，其余退回按下表处理。自动条件未命中也转人工。每次修复都要复审，修复上限为 0、1 或 2。

| 规则 | 什么时候调用修复角色 |
| --- | --- |
| `always` | 有额度就调用 |
| `major` | 至少有一个 `major` 或 `blocker` 问题 |
| `blocker` | 至少有一个 `blocker` 问题 |
| `unmet` | 至少一个用例为 `missed` 或 `blocked`，要求有需求分析节点 |
| `progress` | 首次退回，或问题 ID 集合与上轮不同。仅改变措辞不会触发第二次修复 |
| `ask` | 用户明确批准当前版本的一次修复 |

网页确认最多等待 5 分钟。同一服务进程内可刷新页面重新打开等待中的任务。每轮只有一张一次性确认凭据，过期或重复提交无法启动修复。超时转人工。CLI 没有交互审批，遇到 `ask` 直接转人工。运行使用启动时保存的图，编辑图只影响新任务。

## 让四个角色处理需求变更

“在线需求”中的“填入需求变更示例”可准备两段要求。也可在“先编码再补充需求”图中自己填写。第二段在提交时提供，初稿完成后才交给下游角色。示例用[初始题面](../examples/tasks/distinct.txt)要求去重排序，再用[补充要求](../examples/tasks/distinct_change.txt)改为保留首次出现的顺序。

| 节点 | 可核对的证据 |
| --- | --- |
| 编码 | 只收到 `task.json`，初稿存入 `code/v1.py` |
| 需求分析 | 只收到并入补充要求的 `task_update.json`，看不到初稿，输出 `criteria.json` |
| 初审 | 新题面、同一组用例与 v1，报告给出受影响的用例、依据行和问题 ID |
| 修复 | 修复说明逐项引用初审问题 ID，生成 v2 |
| 复审 | 重新判断 v2，沿用同一组用例，不接收初审结论 |

上传入口直接使用原稿，跳过编码。选择先分析时，编码角色可提前使用验收标准。上传或先分析的流程不接收补充要求。

## 从终端复现

先在项目根目录设置 `PYTHONPATH`，见[命令行说明](CLI_GUIDE.md)。以下两条命令完全离线。第一条将[示例图](../examples/flows/change.json)用于内置求和场景，第二条通过本机 HTTP 测试服务对照三条不同的去重任务路径。

```sh
python -m se02 demo --scenario repair_pass --graph examples/flows/change.json
python -m unittest discover -s tests -p "test_changed_requirements.py" -v
```

| 同一份去重初稿 | 角色请求 | 结果 |
| --- | ---: | --- |
| 保留升序要求 | 3 | v1 通过 |
| 改为保留首次出现顺序，修复主要问题 | 5 | 修复后 v2 通过 |
| 相同变更，只修复严重问题 | 3 | 初审为主要问题，转人工 |

[对照测试](../tests/test_changed_requirements.py)只替代模型的 HTTP 回答，实际运行 CLI、角色、调度与归档检查。要换成真实服务，先按[配置说明](CLI_GUIDE.md)在服务端设置密钥。下列命令会发送题面并产生模型用量。

```sh
python -m se02 run --provider http --config config.example.toml --task examples/tasks/distinct.txt --change examples/tasks/distinct_change.txt --graph examples/flows/change.json --check-syntax
```

用 `python -m se02 inspect <运行目录>` 核对实际分流、各轮结论和服务返回的用量。四个角色可以使用同一个模型，角色通过各自的输入、提示和输出契约分工。模型输出有随机性，同一任务不保证都需要修复。角色审查属于静态判断。给 `run` 增加 `--acceptance examples/acceptance/distinct.json` 可独立核对变更后的保序去重要求。使用“存在未满足的用例”时，本机验收失败也会触发修复。详见[功能验收说明](BEHAVIOR.md)。

## 图的边界

[FlowGraph](../src/se02/domain/graph.py) 限定合法路径，避免跳过审查和无界循环。文件为不超过 32 KiB 的 UTF-8 JSON。`version` 为 1，`nodes` 由 `id、x、y` 组成，`edges` 由 `source、port、target` 组成，另有 `rule` 和 `max_repairs`。坐标是整数，横向 0 到 1032，纵向 0 到 512。

- 从 `start` 沿 `next` 访问且只访问一个初稿来源 `coder` 或 `upload`。可在来源前后插入一个 `analyst`，随后进入 `reviewer`。
- `reviewer.pass` 连接 `done`。上限为 0 时 `reviewer.fail` 连接 `manual`，此时只允许 `always` 且没有分流和修复节点。
- 允许修复时，`reviewer.fail` 连接 `router`，其 `repair` 出口到 `fixer`，`manual` 出口到 `manual`。`fixer.next` 必须回到 `reviewer`。
- 不接受自定义脚本、额外的出口、悬空节点或重复的输出端口。[图校验](../tests/test_flow_graph.py)和[执行检查](../tests/test_graph_execution.py)分别覆盖输入和运行后的记录。并行对照使用独立的离线模板。
