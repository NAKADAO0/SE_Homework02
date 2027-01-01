"""A self-contained shopping example shared by the ZIP download and offline run."""

from io import BytesIO
import json
from zipfile import ZipFile, ZipInfo

from se02.domain import ValidationError

DEMO_TASK = (
    "修改运费规则。普通用户商品总额满 100 元免运费，否则收 8 元。会员始终免运费。"
    "shipping_fee(amount, *, member) 接收必填关键字参数。"
    "order_total(amount, member=False) 兼容原调用，请同步补充边界与会员测试。"
)
FEES, ORDER, TEST = DEMO_FILES = ("shop/shipping.py", "shop/order.py", "tests/test_order.py")
_ORIGINAL = {
    FEES: "def shipping_fee(amount):\n    return 8\n",
    ORDER: ("from .shipping import shipping_fee\n\n\ndef order_total(amount):\n"
            "    return amount + shipping_fee(amount)\n"),
    TEST: ("import unittest\n\nfrom shop.order import order_total\n\n\n"
           "class OrderTests(unittest.TestCase):\n"
           "    def test_regular_order(self):\n        self.assertEqual(order_total(40), 48)\n"),
}
_UPDATED = {
    FEES: "def shipping_fee(amount, *, member):\n    return 0 if member or amount >= 100 else 8\n",
    ORDER: _ORIGINAL[ORDER].replace("order_total(amount)", "order_total(amount, member=False)"),
    TEST: (_ORIGINAL[TEST] + "\n    def test_free_shipping(self):\n"
           "        self.assertEqual(order_total(100), 100)\n"
           "        self.assertEqual(order_total(99), 107)\n"
           "        self.assertEqual(order_total(30, member=True), 30)\n"),
}
_ACTIONS = {FEES: "按金额和会员身份计算运费。", ORDER: "给订单入口增加可选的会员参数。",
            TEST: "覆盖免邮边界和会员订单。"}


def sample_acceptance():
    """Six independent customer outcomes, kept out of the model request."""
    rows = (
        ("zero", 0, 8), ("regular", 40, 48), ("below", 99, 107),
        ("threshold", 100, 100), ("above", 101, 101))
    cases = [dict(id=name, args=[amount], expected=price) for name, amount, price in rows]
    cases.append(dict(id="member", args=[30], kwargs={"member": True}, expected=30))
    return json.dumps({"targets": [dict(path=ORDER, function="order_total", cases=cases)]})


def sample() -> bytes:
    buf = BytesIO()
    with ZipFile(buf, "w") as archive:
        for path, data in {
            **_ORIGINAL, "shop/__init__.py": b"", "tests/__init__.py": b"", "data/": b"",
            "README.md": "# 订单示例\n\n在项目根目录执行 `python -m unittest discover` 运行测试。\n",
            "assets/swatch.bin": bytes((0, 68, 122, 240, 255)),
        }.items():
            archive.writestr(ZipInfo(path), data)
    return buf.getvalue()


def _edit(path, before, after):
    return {"path": path, "reason": _ACTIONS[path], "edits": [{"before": before, "after": after}]}


class ExampleProvider:
    """Fixed replies for this fixture only. The production integration check decides the route."""

    def complete(self, request):
        if request.context["task"] != DEMO_TASK or set(request.context["files"]) != set(DEMO_FILES):
            raise ValidationError("离线响应仅适用于内置样例。")
        if request.role == "analyst":
            reply = {"summary": "运费规则、订单入口和单元测试需要协同修改。",
                     "steps": [{"path": p, "action": _ACTIONS[p]} for p in DEMO_FILES]}
        elif request.role == "coder":
            reply = {"summary": "调整运费函数、订单参数和边界测试。",
                     "changes": [_edit(p, _ORIGINAL[p], _UPDATED[p]) for p in DEMO_FILES]}
        elif request.role == "fixer":
            change = _edit(ORDER, "shipping_fee(amount)", "shipping_fee(amount, member=member)")
            change["reason"] = "从订单入口向运费函数传递会员身份。"
            reply = {"summary": "已补齐调用方缺失的关键字参数。", "changes": [change]}
        else:
            passed = "member=member" in request.context["files"][ORDER]
            reply = {"verdict": "pass" if passed else "revise",
                     "summary": "调用与边界条件一致。" if passed else "订单入口未传入会员身份。",
                     "issues": [] if passed else [{"path": ORDER, "reason": "请传入 member 关键字参数。"}]}
        return json.dumps(reply, ensure_ascii=False)
