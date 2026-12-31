# Lab2 · 三个 Agent 如何审查和修复同一份代码

编码 Agent 生成第一个 Python 版本，审查 Agent 决定是否退回，修复 Agent 根据问题清单产生下一版。每一次复审都绑定对应的代码版本。也可以直接上传自己的文件，保留原始代码，从审查开始。

[查看 0.5.0 的迭代与验证记录](docs/ITERATIONS.md) · [架构和数据契约](Design.md) · [使用文档](docs/CLI_GUIDE.md)

## 三分钟复现

在本仓库根目录打开 PowerShell。以下命令使用 Python 3.11 或以上版本和标准库，无需 API 密钥。Linux 或 macOS 下将第一行换成 `export PYTHONPATH=src`。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m se02 --version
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

## 流程和输出

```mermaid
flowchart TD
    T[任务描述] --> C[编码 Agent]
    C --> V[保存当前版本]
    U[上传原文件] --> V
    V --> L{本地规则是否发现问题}
    L -->|未启用或无问题| R[审查 Agent]
    L -->|有问题| F[记录失败报告]
    R -->|退回| F
    R -->|通过| S[succeeded]
    F --> B{还有修复次数}
    B -->|有| X[修复 Agent]
    X --> V
    B -->|无| N[needs_attention]
```

每次运行都会打印独立的运行目录。先读 `run.json` 核对软件版本、输入方式和允许的修复次数，再读 `state.json` 确认终态，沿 `messages.jsonl` 中的 `payload_ref` 找到对应版本。比较 `code/v1.py` 和 `code/v2.py`，再看 `reviews/review_0.json`、`fixes/fix_v2.json` 和 `reviews/review_1.json`。节点与模型尝试在 `events.jsonl` 中分开记录。运行失败会保留已完成的产物。

## 审查自己的代码

按 [CLI 说明](docs/CLI_GUIDE.md) 设置服务端环境变量 `SE02_API_KEY`。以下示例使用仓库自带的求和任务和有缺陷的第一版。换成自己的任务时，请同时替换 `--task` 和 `--source` 后面的路径。运行会把任务和代码发给配置的模型服务。省略 `--source` 可让编码 Agent 从任务生成 v1。

```powershell
python -m se02 run --task examples/tasks/sum.txt --source examples/sum_v1.py --check-syntax --config config.example.toml
python -m se02.web --port 8763 --config config.example.toml
```

`--check-syntax` 在每次审查前编译检查 Python 源码，不执行提交。发现语法错误时，该轮跳过模型审查，失败报告按原有预算交给修复 Agent。用 `--max-repairs 0` 可以只审查。通过命令行启用的检查仅作用于本次运行。

浏览器打开 [本地工作区](http://127.0.0.1:8763)，上传 UTF-8 的单个 Python 文件，最大 32 KiB。网页支持版本对照、报告、运行记录和下载。完整三角色演示请用 `demo` 或省略 `--source` 的 `run`。

## 回归测试与交付

```powershell
python -m unittest discover -s tests -v
python scripts/build_release.py
```

新源码包位于 `dist/SE_Homework02-source.zip`，随附 SHA-256 校验值和包内清单。课程备份提交需使用本人学号和姓名命名。

- [架构说明](Design.md) 和 [编排扩展](docs/WORKFLOW_GUIDE.md) 解释版本绑定、角色替换与本地检查。
- [Web 接口](docs/WEB_UI.md) 和 [模型适配](docs/HTTP_PROVIDER.md) 说明配置、超时与错误。
- [验收用例](docs/ACCEPTANCE.md) 和 [迭代记录](docs/ITERATIONS.md) 说明验证范围。
