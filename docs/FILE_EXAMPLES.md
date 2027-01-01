# 直接上传单个文件或多个文件

这两组截图来自已完成的 DeepSeek Flash 在线任务。两次都经过需求分析、跨文件编码和集成复审，首轮通过，未触发修复。下面给出原始输入和本地验证方法。模型可能返回不同的写法，复核时以实际差异和行为为准。

仅体验流程可以先做[离线运费案例](WALKTHROUGH.md)。下方生成文件、预览和本机验证无需模型。点击“开始协作”会将需求、勾选的文本和协作所需的上下文发给模型，可能产生费用。只选择可以外发的文件。

## 准备输入

在新建的空目录中，把下列代码保存成 `make_inputs.py`，执行一次 `python make_inputs.py`。脚本创建 `single` 和 `multi` 两个新目录。请保留原件，将下载结果放到另外的目录。

```python
from pathlib import Path

single = Path("single")
multi = Path("multi")
single.mkdir()
multi.mkdir()

single.joinpath("去重.py").write_bytes(
    b"\xef\xbb\xbf" + b"def unique_ids(values):\r\n    return list(values)\r\n"
)
multi.joinpath("rates.py").write_bytes(
    b"def parking_fee(hours):\n    return hours * 6\n"
)
multi.joinpath("invoice.py").write_bytes(
    b"from rates import parking_fee\n\n\n"
    b"def invoice_total(hours):\n    return parking_fee(hours) + 2\n"
)
multi.joinpath("test_invoice.py").write_bytes(
    b"import unittest\n\nfrom invoice import invoice_total\n\n\n"
    b"class InvoiceTests(unittest.TestCase):\n"
    b"    def test_regular(self):\n"
    b"        self.assertEqual(invoice_total(3), 20)\n"
)
multi.joinpath("note.txt").write_bytes(
    "只留在本地的资料，内容和换行应保持不变。\r\n".encode("utf-8")
)
multi.joinpath("logo.bin").write_bytes(bytes((1, 45, 0, 255, 170, 3, 80, 10)))
```

按[配置说明](CLI_GUIDE.md)在服务端设置 `SE02_API_KEY`。回到仓库根目录启动服务。若同端口已有离线工作台，先在对应终端按 Ctrl+C 停止该进程。

```powershell
$env:PYTHONPATH = (Resolve-Path .\src).Path
python -m se02.web --port 8763 --config config.example.toml
```

打开[项目工作台](http://127.0.0.1:8763/project)，确认右上角显示 `deepseek-flash`。两个任务都将“最多返工”设为 2 次，新增路径留空。每次运行结束后先检查差异和代码内容。下方的本地验证会导入下载的 Python 文件，只对已读过并信任的样例运行。

## 单文件去重并保留首次出现顺序

只选 `single/去重.py`。确认勾选的是这一个文件，在“修改目标”填入下面的需求，点击“开始协作”。

> 仅修改去重.py 的 unique_ids(values)。输入是只含整数或 None 的列表。返回按首次出现顺序去重的新列表，忽略 None，保留 0 和负数。空输入返回 []，不要修改输入，时间复杂度为 O(n)。保持原函数名，不添加演示代码或额外依赖。

![单文件在线结果，去重函数由复制输入改为按首次出现顺序过滤，保留下载修改稿入口](screenshots/single-file-flash.png)

在“差异”中检查跳过 `None` 的条件是否误伤了 `0`。例如，`[0, None, 0, -9, 3, -9]` 应得到 `[0, -9, 3]`。点“下载修改稿”，在新目录 `single-result` 里保留文件名 `去重.py`。

把下面的代码保存为同目录的 `check_unique.py`，进入 `single-result` 执行 `python check_unique.py`。原件有 UTF-8 BOM 和 CRLF 换行，检查时直接读取字节。

```python
from itertools import product
from pathlib import Path

from 去重 import unique_ids

raw = Path("去重.py").read_bytes()
assert raw.startswith(b"\xef\xbb\xbf")
assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")
checks = 0
for size in range(7):
    for row in product([None, 0, -9, 3, 5], repeat=size):
        values = list(row)
        result = unique_ids(values)
        assert result == list(dict.fromkeys(x for x in row if x is not None)), row
        assert tuple(values) == row and result is not values
        checks += 1
print(checks, "inputs passed")
```

本次下载结果输出 `19531 inputs passed`，覆盖长度 0 至 6 的所有上述元素组合。再阅读实现，检查是否只遍历一次并用集合判断元素是否出现过。输入断言本身无法证明时间复杂度。

## 多文件联动修改计费、调用方和测试

点“新建任务”，从 `multi` 直接选择五个文件。只勾选 `rates.py`、`invoice.py` 和 `test_invoice.py`。取消 `note.txt` 的勾选，`logo.bin` 保持不可编辑。两者都留在清单里，便于检查交付包是否保留了未选内容。

> 同时修改 rates.py、invoice.py 和 test_invoice.py。用户输入非负整数小时数。给 parking_fee(hours) 和 invoice_total(hours) 都增加可选关键字参数 member=False，保留所有原有单参数调用和非会员价格。只有会员享受前 2 小时免收停车费，之后每小时 6 元，会员停车费封顶 48 元，普通用户仍是每小时 6 元不封顶。计费逻辑只放在 rates.py 的 parking_fee 内。invoice_total 必须向 parking_fee 传递 member，并始终另收原有 2 元服务费，服务费不计入封顶。保留原来的 unittest 测试并补充会员 0、2、3、10、11 小时和非会员 11 小时的总价断言。不要改动函数名或引入依赖。

点击“开始协作”。依次选中三个改动文件，先看费率函数的免费时长与上限，再看账单入口的参数传递，最后核对测试是否保留原调用。下面的截图选中的是调用方。

![多文件在线任务选择五个文件中的三个，invoice_total 透传会员身份，服务费仍单独收取](screenshots/multi-file-flash.png)

| 停车时长 | 普通用户总价 | 会员总价 | 能查出的问题 |
| ---: | ---: | ---: | --- |
| 0 小时 | 2 | 2 | 没有停车费用时仍应收服务费 |
| 2 小时 | 14 | 2 | 两小时内免的是停车费 |
| 3 小时 | 20 | 8 | 第一个计费小时，旧调用仍应得到 20 |
| 10 小时 | 62 | 50 | 会员停车费刚到 48 元上限 |
| 11 小时 | 68 | 50 | 普通用户不封顶，服务费不计入上限 |

点“下载全部文件 (ZIP)”，解压到与 `multi` 同级的 `multi-result` 空目录。确认包含三个 Python 文件和两个原件。进入 `multi-result` 运行 `python -m unittest discover -v`。本次结果为 7 项单测通过。模型可能把多条断言放在一个测试方法里，应以用例覆盖为准。

再把以下内容保存为 `multi-result/check_prices.py`，在 `multi-result` 执行 `python check_prices.py`，使用独立公式检查函数输出和原件字节。

```python
from pathlib import Path

from invoice import invoice_total
from rates import parking_fee

for name in ("note.txt", "logo.bin"):
    assert Path(name).read_bytes() == (Path("../multi") / name).read_bytes()
checks = 0
for hours in [*range(2001), 10**8, 10**12]:
    regular = hours * 6
    discounted = min(max(hours - 2, 0) * 6, 48)
    assert parking_fee(hours) == regular
    assert invoice_total(hours) == regular + 2
    for member, expected in ((False, regular), (True, discounted)):
        assert parking_fee(hours, member=member) == expected
        assert invoice_total(hours, member=member) == expected + 2
        checks += 1
print(checks, "prices passed")
```

本次输出 `4006 prices passed`，即 2,003 个时长分别检查两种身份。另检验所有未传 `member` 的旧调用。若复审未通过，工作台会保留可查看的有效差异，下载仍然关闭。可从“协作详情”定位需要补充的文件或条件。

[初稿后修改要求的实测案例](PROJECT_REVIEW.md) · [文件范围和隐私说明](PROJECTS.md) · [离线实操](WALKTHROUGH.md) · [验收矩阵](ACCEPTANCE.md) · [返回首页](../README.md)
