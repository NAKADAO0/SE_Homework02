# 命令行使用说明

需要 Python 3.11 或以上版本。PowerShell 设置 `$env:PYTHONPATH = (Resolve-Path .\src).Path`。Linux 和 macOS 设置 `export PYTHONPATH=src`。运行程序和单元测试只用标准库。可选的浏览器验收需要 Playwright。

## 不调用外部服务

```sh
python -m se02 --version
python -m se02 demo --scenario direct_pass
python -m se02 demo --scenario repair_pass --json --quiet
python -m se02 demo --scenario always_reject --max-repairs 1
python -m se02 demo --scenario call_failure
python -m se02 acm-review --source src/se02/examples/cses1643_v1.py
```

`demo` 默认使用固定求和示例。可选场景有直接通过、修复后通过、持续拒绝、首次调用失败和修复时中断。后三种场景在默认预算下按设计返回非零退出码。课堂题目的 `acm-review` 仅识别配套源码及修复版。

| 退出码 | 含义 |
| --- | --- |
| 0 | 审查及已配置的功能验收均通过 |
| 1 | 调用、执行或存储失败 |
| 2 | 参数、输入或配置错误 |
| 3 | 预算耗尽、规则未命中或确认未获批准，需人工处理 |

`--json` 将结果输出到标准输出。进度使用标准错误流，添加 `--quiet` 可隐藏进度。用 `run_dir` 与 `final_code_ref` 拼接最终源码路径，并查看 `final_review_ref` 的版本和结论。

## 指定本机验收用例

`run` 和 `demo` 接受 `--acceptance <文件>`。例如用 `python -m se02 demo --scenario repair_pass --acceptance examples/acceptance/sum.json` 检查每版求和函数。`inspect <运行目录> --show-cases` 可展开独立验收的输入、期望和实际结果。默认摘要只列出通过数量、状态、原审查判断与求值器名称。不要公开含有敏感样例的本机记录。更多命令见[功能验收说明](BEHAVIOR.md)。

## 复用工作台导出的图

```sh
python -m se02 demo --scenario repair_pass --graph examples/flows/change.json
```

`demo` 与 `run` 接受 `--graph`，图中的修复额度及角色顺序生效。请勿同时指定冲突的 `--max-repairs` 或 `--with-analyst`。上传流程需要配套的 `--source`，编写初稿的流程不接受上传。命令行遇到每轮人工确认直接转人工。`run --change` 指定补充要求文件，限先编码再分析的计划。完整的在线命令与对照测试见[编排指南](DESIGNER.md)。

## 先核对文件或并行审查

`python -m se02 check --source draft.py --acceptance examples/acceptance/sum.json` 在本机逐例检查给定函数，不访问模型或写入任务目录。`python -m se02 check --help` 可查看语法提示。

`run` 和 `demo` 可重复指定 `--parallel-agent signature --parallel-agent complexity`，分别启用接口核对与复杂度分析。选项必须与导入图中的角色及顺序一致。`inspect` 的每个版本包含各分支耗时、问题数、证据行和汇总结论。未启用附加角色和独立用例时保持单路审查。

## 并行比较离线结果

```powershell
$trial = python -m se02 compare --scenario repair_pass --with-analyst --output-dir runs/compare --json | ConvertFrom-Json
$trial.branches | Format-Table max_repairs,repair_count,status,versions,messages
python -m se02 inspect $trial.branches[1].run_dir
```

`compare` 支持五种离线场景，不接收任务文件、上传源码或在线提供者。`comparable` 表示三份结果能否用于比较，`minimum_passing_budget` 表示本次示例通过复审所需的最小上限，可能为 0。模拟失败、证据不一致或没有分支通过时该值为 `null`。退出码 0 表示成功生成对照报告，具体结论需查看各分支状态。

## 复核一次已完成的运行

在 PowerShell 中用同一份记录生成两种报告。

```powershell
$run = python -m se02 demo --scenario repair_pass --quiet --json | ConvertFrom-Json
python -m se02 inspect $run.run_dir
python -m se02 inspect $run.run_dir --json
```

`inspect` 读取保存的目录，不加载模型设置，不调用角色。有独立用例时会使用本机受限解释器逐版复算。目录名应保留原始运行 ID。摘要列出每版源码的 SHA-256、对应审查结论、问题 ID、修复针对的问题、节点耗时、消息数与服务请求尝试次数。自定义流程提供 `decisions`。服务返回有效用量时，`usage` 汇总已报告的请求次数和输入输出 token 数。摘要省略题面、源码正文和原始错误文本。

上例应有 11 条消息。v1 被退回，v2 针对 `EMPTY_SUM` 修改并通过复审。`addressed_ids` 只说明修复针对的问题，是否通过要看新一版的 `verdict`。

检查器的退出码与工作流本身分开。记录相互一致时返回 0，原始运行仍可能显示 `failed` 或 `needs_attention`。目录缺失、执行尚未结束、记录截断或版本关系矛盾时返回 2。旧记录缺少的版本和预算会留空。

## 运行自己的任务

确认题面与代码适合发给所选的模型服务。下列 PowerShell 命令只在当前终端设置密钥。

```powershell
$credential = Read-Host 'API key' -AsSecureString
$env:SE02_API_KEY = [System.Net.NetworkCredential]::new('', $credential).Password
python -m se02 run --task examples/tasks/sum.txt --config config.example.toml
python -m se02 run --task examples/tasks/sum.txt --source examples/sum_v1.py --check-syntax --config config.example.toml
```

仅提供题面时，编码角色生成第一版。提供 `--source` 时，上传内容按原始换行保存为 v1。添加 `--check-syntax` 后，每一次审查都先做编译检查。用 `--max-repairs 0` 只审查，用 `--output-dir` 指定运行父目录。

命令行显式参数优先，随后读取同名的 `SE02_` 环境变量、TOML 与默认值。服务密钥只从 `SE02_API_KEY` 获取。完整配置范围见 [HTTP 模型适配](HTTP_PROVIDER.md)。

## 在命令行验收模型

[验收脚本](../examples/live_acceptance.py) 与 `se02 run` 共用配置、HTTP 客户端和修复次数上限。它只接受 `http` 服务，模型请求使用 `reasoning_effort=low`。先确认服务支持这一参数，并按上文设置密钥。下面的命令会发送题面和代码，可能产生费用。

```powershell
python examples/live_acceptance.py --config config.example.toml --task examples/tasks/sum.txt
python examples/live_acceptance.py --config config.example.toml --inject-defect --evidence runs/sum-check
```

第一条命令由模型生成初稿。第二条使用求和样例的已知缺陷，模型负责审查和修复。脚本不会执行生成的 Python 代码。

省略 `--config` 时通过 `SE02_BASE_URL`、`SE02_MODEL` 和 `SE02_API_KEY` 配置。`--evidence` 必须指向尚不存在的目录，脚本向其中复制运行文件和 `acceptance.json`。分享前请检查文件中的题面、源码及服务地址。

## 逐项验收与中断恢复

给 `demo`、`run` 或 `examples/live_acceptance.py` 添加 `--with-analyst` 即可开启需求分析。在线模式下会增加一次模型请求。请在题面写清函数名、参数、正常行为和边界条件。开启后可以在 `criteria.json` 查看用例，在每份审查报告的 `assessments` 查看对应依据。

以下示例完全离线。第一条命令在修复时模拟中断，按设计返回退出码 1。第二条继续未完成的节点，第三条核对复用范围和复审结果。

```powershell
$failed = python -m se02 demo --scenario repair_failure --with-analyst --quiet --json | ConvertFrom-Json
$retry = python -m se02 resume $failed.run_dir --provider mock --quiet --json | ConvertFrom-Json
python -m se02 inspect $retry.run_dir
```

`resume` 要求明确选择 `--provider`。在线任务请确认原任务及代码可以继续发送，再传入 `--provider http --config config.example.toml`。只对已经停止、记录完整的任务执行此命令。原文件保持不变，修复上限沿用原计划。离线模型只适用于内置求和样例。
