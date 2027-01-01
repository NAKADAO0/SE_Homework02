# 从需求到交付的两次离线操作

用两份小任务分别检查跨文件修改和 Python 函数的实际行为。截图来自本地浏览器。两次运行的角色都使用配套的固定响应，调度、规则检查、逐文件差异、用例求值和下载走工作台的真实实现。无需配置密钥。

在仓库根目录用 Python 3.11 或以上版本启动。Linux 或 macOS 下将第一行换为 `export PYTHONPATH=src`。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m se02.web --port 8763
```

| 想做的事 | 从这里开始 | 可以检查的结果 |
| --- | --- | --- |
| 修改运费规则及调用方 | [项目工作台](http://127.0.0.1:8763/project) | 3 份差异、退回原因、保留原目录的 ZIP |
| 让求和函数通过本机测试 | [Python 工作台](http://127.0.0.1:8763/) | 工作流连线、分流原因、每轮 6 组输入的实际返回值 |
| 用在线模型修改自己的文件 | [单文件与多文件实操](FILE_EXAMPLES.md) | 原格式修改稿、逐文件差异与完整包 |

## 一、运费改了，为什么结算仍然失败？

普通用户订单满 100 元免运费，否则加 8 元。会员始终免运费。保留旧调用 `order_total(amount)`，同时让订单入口能把会员身份传给运费函数。

### 运行与定位

1. 打开项目工作台，先点“下载样例 ZIP”保留原稿，再点“运行离线样例”。两者使用[同一个运费项目](../src/se02/projects/example.py)。
2. 打开“协作详情”。第一次集成复审中，运费函数要求关键字参数 `member`，订单函数仍只传了金额。本机检查和复审角色都指出了调用方遗漏。
3. 修复角色在订单调用处补上 `member=member`，再由集成复审检查。页面显示五步，复审角色出现两次，只有一次返工。

![运费项目复审通过，第三步退回，第四步修复，第五步通过，订单调用处补上 member](screenshots/project-review.png)

### 根据退回项复查

打开“复审依据”，切回第 1 轮。“问题追踪”里，接口检查、复审角色和独立业务验收分别给出一个编号。六条调用订单入口的用例都因缺少参数而求值出错，第一轮通过 0/6。修复范围只有 `shop/order.py`。

切到第 2 轮看“依赖与测试”。`shop/order.py` 第 5 行向 `shipping_fee` 传入 `member`，复查了运费定义与测试。六条用例全部通过。测试文件里可见的 4 处断言是静态统计，真实运行样例测试的方法见下方。

![第二轮的调用位置、参数名、测试断言与直接引用](screenshots/project-dependencies.png)

也可新建任务，在“分流与独立验收”选择“每轮人工确认”，再运行离线样例。查看第一轮差异后选择“转人工处理”，三个文件的候选差异保留，下载停用。再运行一次，选择“允许修复一次”，通过复审后才开放下载。[在线案例](PROJECT_REVIEW.md)使用另一条业务边界展示四个角色怎样处理补充要求。

### 逐份核对变更

使用左侧的文件列表或左右箭头切换。先看“差异”，再看“修改前”和“修改后”，分别核对以下三处。

| 文件 | 该看什么 | 如果漏改会怎样 |
| --- | --- | --- |
| `shop/shipping.py` | `shipping_fee(amount, *, member)` 对会员或满 100 元订单返回 0，其余返回 8 | 普通订单跨过阈值后仍多收 8 元 |
| `shop/order.py` | 入口新增默认值 `member=False`，调用时显式传递该参数 | 新运费函数收不到必填参数，旧调用也会失败 |
| `tests/test_order.py` | 保留 40 元普通订单，新增 99 元、100 元及会员用例 | 仅有普通小额订单无法区分新旧规则 |

### 验证下载结果

选中 `shop/order.py` 后点“下载此文件”，再点“下载完整项目”。在一个空目录里将原包、修改包和单独下载的订单文件依次命名为 `before.zip`、`after.zip`、`order.py`。把下面的代码保存为 `check_zip.py` 并执行 `python check_zip.py`。这一步只比较归档里的字节。

```python
from pathlib import Path
from zipfile import ZipFile

with ZipFile("before.zip") as before, ZipFile("after.zip") as after:
    assert before.testzip() is None and after.testzip() is None
    assert sorted(before.namelist()) == sorted(after.namelist())
    assert "data/" in after.namelist()
    changed = {p for p in before.namelist() if before.read(p) != after.read(p)}
    assert changed == {"shop/shipping.py", "shop/order.py", "tests/test_order.py"}
    assert after.read("shop/order.py") == Path("order.py").read_bytes()
print("Project files verified")
```

应输出 `Project files verified`。两个包各有 7 个文件、1 个空目录。两个包入口、说明文档和二进制资源都保持原样。

项目工作台不会执行上传的项目。检查过这个内置样例的源码和测试后，将 `after.zip` 解压到空目录，在包含 `shop` 和 `tests` 的根目录运行以下命令。

```powershell
python -m unittest discover -v
python -c "from shop.order import order_total as f; print(f(40), f(99), f(100), f(40, member=True))"
```

应有两个测试方法通过，第二条命令输出 `48 107 100 40`。前两个值检查未达门槛的普通订单，第三个值检查刚好满额，最后一个值检查会员身份能否传到被调用方。

## 二、求和函数为什么要跑两轮？

目标是让 `total(values)` 返回整数列表的总和，空列表应返回 0。这里用同一版源码同时做代码审查、独立功能验收、接口核对和复杂度分析。

### 让画布改变执行

1. 回到 Python 工作台。若已有自定义流程，先点“恢复快捷设置”。选择“离线示例”中的“修复后通过”，勾选“需求分析 Agent”，把“最多修复”设为 2 次。
2. 点“编排工作流”，将“接口核对”和“复杂度分析”分别拖到“审查”节点。核对画布底部显示两路并行核对，将退回后的处理设为“重复问题转人工”，点击“应用到工作台”。
3. 点“独立功能验收”中的“导入文件”，选择仓库的 [sum.json](../examples/acceptance/sum.json)。确认函数为 `total` 且有 6 条用例，再点“运行示例”。

![拖拽编排后的画布，分析先于编码，审查连接两路并行核对，退回时按条件分流](screenshots/workflow-canvas.png)

“需求分析 Agent”生成的 3 条静态验收用例位于“验收用例”页。独立导入的 6 条用例位于“功能验收”页。两组用例的来源和检查方式不同。

### 对照两次审查

在代码版本下拉框中选 `v1`，点“功能验收”。`empty` 的实际值为 `null`，即 Python 的 `None`，期望为 `0`。其余五项都通过。页面上方保留的是整次任务的最终状态，查看初稿时要以面板里的版本号为准。

![初稿把空输入返回为 None，右侧 empty 用例实际为 null，5 项通过](screenshots/behavior-initial.png)

切换到修复稿 `v2`，函数直接使用 `sum(values)`。同一条空输入现在返回 0，全部 6 项通过。打开“查看执行路径”可看到初次退回进入修复，复审通过后结束。下载终稿前，核对代码与验收面板都显示 `v2`。

![同一任务的修复稿，右侧 empty 结果为 0，6 项全部通过](screenshots/behavior-final.png)

在“并行核对”中可以[对照初稿的四路结论](screenshots/parallel-review.png)。两项额外的核对角色只读源码，不能修改候选或批准交付。更多分流条件见[编排说明](DESIGNER.md)。

### 只改一个条件，观察分流

把退回规则改成“仅严重问题”，点“应用到工作台”，保持其他设置不变。分两次运行，比较同一份初稿的去向。

| 操作 | 触发条件 | 执行结果 |
| --- | --- | --- |
| 保留导入的 6 条用例 | 独立验收发现空输入错误，增加一个 `blocker` 问题 | 进入修复，复审后通过 6/6 项，可以下载 |
| 在“独立功能验收”里点“移除用例”后再运行 | 只剩原审查的 `major` 问题，未达到 `blocker` 门槛 | 转人工，修复 0 次，显示“功能未验证”，终稿不能下载 |

![同一份初稿移除独立用例后转人工，静态用例满足两项，下载终稿按钮不可用](screenshots/manual-review.png)

### 用命令行复核

在另一个终端进入仓库根目录。下列命令复用相同的离线题目、分析角色、两路附加核对和六组输入，采用命令行的默认分流规则。画布中的自定义分流规则需要导出后用 `--graph` 指定。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
$run = python -m se02 demo --scenario repair_pass --with-analyst --parallel-agent signature --parallel-agent complexity --acceptance examples/acceptance/sum.json --quiet --json | ConvertFrom-Json
python -m se02 inspect $run.run_dir --show-cases
```

检查第一轮 5/6，第二轮 6/6。若要核对实际运行文件，查看运行目录里的 `checks/v1.json`、`checks/v2.json` 与 `parallel/`。本机验收只求值受支持的 Python 纯函数，适用范围见[功能验收说明](BEHAVIOR.md)。

[返回使用说明](../README.md) · [架构与时序](../Design.md) · [验收矩阵](ACCEPTANCE.md) · [修改自己的文件](FILE_EXAMPLES.md)
