# 独立功能验收

本页说明 Python 工作台与命令行的单函数用例。项目工作台支持按路径指定多个函数，使用带 `targets` 的[项目验收格式](PROJECTS.md)和[运费示例](../examples/acceptance/shop.json)。两种输入格式分别校验，均在本机求值。

需求分析角色提出的示例会交给审查和修复角色。独立验收采用另外一份由使用者维护的 JSON 文件，在收到每一版审查报告后，本机直接对该版函数的语法树求值。两个渠道都同意交付，流程才会成功。

## 用一份文件检查两版函数

在仓库根目录设置 `PYTHONPATH`，见[命令行说明](CLI_GUIDE.md)。以下例子在本机运行，不需要联网。

```powershell
$r = python -m se02 demo --scenario repair_pass --with-analyst --acceptance examples/acceptance/sum.json --quiet --json | ConvertFrom-Json
python -m se02 inspect $r.run_dir --show-cases
```

- 初稿有 5 项符合要求。空列表应得到整数 `0`，实际得到 `null`。
- 修复稿有 6 项符合要求。在 `--show-cases` 的 JSON 结果中，`actual_json` 保存结果的 JSON 文本，`"null"` 表示函数返回了 `None`。字段本身为 `null` 表示没有可用值。
- 要核对拦截逻辑，可复制用例文件，把空列表期望值改为 `7`，执行 `python -m se02 demo --scenario direct_pass --max-repairs 0 --acceptance <副本路径>`。原审查通过，本机验收失败，最终是 `needs_attention`。请先核实用例是否正确。

同样可以在[工作台](WEB_UI.md)导入文件或直接编辑 JSON。历史记录会保留本机输入，不要填写凭据、个人信息或保密数据。

## 文件格式

```json
{
  "function": "peak_index",
  "preserve_args": true,
  "cases": [
    {"id": "empty", "args": [[]], "expected": -1},
    {"id": "tie", "args": [[4, 1, 4]], "expected": 2}
  ]
}
```

- `args` 是位置参数数组。传入一个列表需使用两层方括号。可以使用零至四个参数。参数和期望值可以是有符号 64 位整数、布尔、字符串、`null` 或这些值的一维列表。字符串和列表最多 256 项。布尔和整数严格区分。
- `preserve_args` 默认开启。即使先修改输入后再恢复，也判定为修改过输入。若函数必须返回独立的新列表，可开启 `new_result`，默认关闭。
- 支持 1 到 24 例，文件上限为 16 KiB。用例 ID 长度为 1 到 40，限英文字母、数字、下划线和连字符，同一文件内必须唯一。
- 更多示例包括[求和](../examples/acceptance/sum.json)、[最大值取首次](../examples/acceptance/peak_first.json)、[最大值取末次](../examples/acceptance/peak_last.json)、[保序去重](../examples/acceptance/distinct.json)、[另一种去重接口](../examples/acceptance/unique.json)和[括号配对](../examples/acceptance/brackets.json)。期望值应按最终需求编写。

## 先在本机检查源码

```powershell
python -m se02 check --source draft.py --acceptance examples/acceptance/sum.json
```

这个命令不访问模型，也不创建工作流记录。加 `--json` 可读取用例 ID、状态和原因。全部通过返回 0，存在失败或受阻用例返回 3。在线任务启用本机验收后，编码和修复角色会提前收到关于函数结构和语法的约束。独立用例仍只在本机求值。

若出现 `unsupported`，工作台的“功能验收”和命令行会提示部分常见写法的位置。点击行号可定位到对应版本。命令行 JSON 的可选字段 `guidance` 最多列出三个建议检查的位置。行号来自静态扫描，执行时可能未经过该分支。建议不会改变保存的结果或放宽下载条件。

- 乘法仅支持两个整数。用 `[0 for _ in range(n)]` 构造固定长度的列表，避免 `[0] * n`。栈可用 `stack = []`、`stack.append(item)` 和 `stack.pop()`，弹出前先检查栈是否为空。
- 浮点除法超出范围。仅在需要向下取整时使用 `//`，不得为通过检查改变题目的运算含义。
- 函数依赖外部模块时，请按实际需求决定能否用内置操作表达，必要时保留原实现并人工核对。

## 支持的 Python 范围

[受限解释器](../src/se02/acceptance/interpreter.py)只接受一个同名的普通函数，允许文件说明字符串。函数可使用赋值、分支、`for` 和 `while` 循环、跳出和继续、比较、整数四则中的加减乘与整除、取余、索引、切片、列表、集合和字典的基本操作。常用内置函数包括 `sum`、`range`、`len`、`min`、`max`、`sorted`，循环支持 `enumerate` 和 `reversed`。完整操作见[语法检查](../src/se02/acceptance/syntax.py)与[值操作](../src/se02/acceptance/values.py)。

不会加载提交的模块、执行字节码或调用用户定义的外部函数。导入、装饰器、递归、文件读写、任意属性访问、独立生成器对象和 `yield` 等超出支持范围。源码最多 16 KiB，语法树最多 750 个节点，单条语句的嵌套上限 40，每例最多 10,000 步，单个结果的 JSON 文本最多 4 KiB。超出范围的正确程序也可能需要人工核验。

### 等价写法与限制

`sum(values)`、`sum([x for x in values])` 和 `sum(x for x in values)` 均可对整数列表求和。支持带条件的列表、集合和字典推导式。生成器表达式必须作为 `sum`、`min`、`max`、`any`、`all`、`sorted`、`set` 或 `list` 的唯一实参，`any` 和 `all` 会短路。各次推导共享该用例的步数预算，最多产出 256 项，元素必须为标量。旧的 `bounded-python-v1` 记录按原语法范围复核。

若使用 `sum(map(abs, values))` 等包含外部可调用对象的写法，可以改成 `sum(abs(x) for x in values)` 或用普通循环累加。若任务要求第三方库或多函数协作，请保留原始设计并单独验证这些行为。

## 结果和处理

| 状态 | 含义 | 对流程的影响 |
| --- | --- | --- |
| `passed` | 每条例子的输出、类型和指定约束均符合 | 仍需原审查通过 |
| `failed` | 结果不符、修改了输入、复用输入列表，或求值出错 | 交给当前分流策略决定修复或转人工 |
| `blocked` | 语法、操作或求值预算不支持 | 保留原因，禁止直接交付 |
| 功能未验证 | 没有配置此文件，或当前版本还没有验收结果 | 无用例时沿用原审查流程，未完成时禁止下载 |

`run.json` 保存用例摘要，`acceptance.json` 保存规范化输入，`checks/vN.json` 保存对应版本的代码摘要、原始审查和观测结果。`reviews/review_N.json` 的编号从 0 开始，记录分流所用的综合结论。验收输入和具体期望不附加到模型请求，综合报告只增加失败数量、类别和修改建议。使用“存在未满足的用例”分支时，角色判断和本机检查任一不满足均可触发修复。

读取历史、恢复或下载前，系统会用已保存的用例和源码重新计算每轮结果。恢复只复用已经核验的节点。核验能发现记录之间的不一致，无法证明所有文件的来源。通过有限用例只代表该范围内符合要求。
