"""Optional Chromium checks. Run with PYTHONPATH=src and Playwright installed."""

from contextlib import contextmanager
from pathlib import Path
import re
import tempfile
import threading

from playwright.sync_api import expect, sync_playwright

from se02.providers import MockProvider
from se02.providers.mock import GOOD_CODE
from se02.web.manager import JobManager
from se02.web.server import make_server


@contextmanager
def local_server(root, *, upload, factory=None):
    if upload:
        factory = lambda: MockProvider("repair_pass")
    manager = JobManager(root=root, provider_factory=factory)
    server = make_server("127.0.0.1", 0, manager)
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        worker.join()
        manager.close()


def check_scenarios(page):
    send = page.locator("#send-task")
    send.click()
    expect(page.locator("#status")).to_have_text("审查通过")
    expect(send).to_be_enabled()
    expect(page.locator("#steps li")).to_have_count(4)
    expect(page.locator("#version")).to_have_value("2")
    expect(page.locator("#message-count")).to_have_text("11")
    page.locator("[data-view=diff]").click()
    expect(page.locator("#code")).to_contain_text("v2.py")
    page.locator("[data-view=code]").click()
    page.locator("#version").select_option("1")
    expect(page.locator("#code")).to_contain_text("else None")
    page.locator("[data-pane=messages]").click()
    expect(page.locator("#detail article")).to_have_count(11)
    page.locator("[data-pane=events]").click()
    expect(page.locator("#detail")).to_contain_text("已跳过")
    with page.expect_download() as downloaded:
        page.locator("#download").click()
    # Viewing the original must never change which version is delivered as final.
    assert Path(downloaded.value.path()).read_bytes() == GOOD_CODE.encode()
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    for mode, status, steps in [("always_reject", "待人工处理", 6),
                                ("call_failure", "执行失败", 1), ("direct_pass", "审查通过", 2)]:
        page.locator("#scenario").select_option(mode)
        send.click()
        expect(page.locator("#status")).to_have_text(status)
        expect(send).to_be_enabled()
        expect(page.locator("#steps li")).to_have_count(steps)
        assert page.locator("#download").is_enabled() == (status == "审查通过")
    page.locator("#open-history").click()
    expect(page.locator("#history-list button")).to_have_count(4)
    page.locator("#history-list button").last.click()
    expect(page.locator("#version")).to_have_value("2")
    expect(send).to_be_enabled()
    page.locator("#use-file").click()
    expect(send).to_be_disabled()
    page.locator("#use-demo").click()
    page.locator("#scenario").select_option("repair_pass")
    page.locator("#max-repairs").select_option("0")
    send.click()
    expect(page.locator("#status")).to_have_text("待人工处理")
    page.reload()
    expect(page.locator("#max-repairs")).to_have_value("0")
    expect(page.locator("#download")).to_be_disabled()


def check_upload(page, root):
    page.locator("#use-file").click()
    source = page.locator("#source-file")
    send = page.locator("#send-task")
    for data in (b"", b"x" * 32769):
        source.set_input_files(dict(name="bad.py", mimeType="text/x-python", buffer=data))
        expect(send).to_be_disabled()
    source.set_input_files(dict(name="bad.py", mimeType="text/x-python", buffer=b"\xff"))
    send.click()
    expect(page.locator("#error")).to_contain_text("UTF-8")
    raw = b"\xef\xbb\xbf# <i>example</i>\r\ndef total(values):\r\n    return None\r\n"
    source.set_input_files(dict(name="original.py", mimeType="text/x-python", buffer=raw))
    send.click()
    expect(page.locator("#status")).to_have_text("审查通过")
    expect(page.locator("#steps li").first).to_contain_text("载入源码")
    page.locator("#version").select_option("1")
    expect(page.locator("#code")).to_contain_text("<i>example</i>")
    expect(page.locator("#code i")).to_have_count(0)
    assert next(root.glob("artifacts/*/*/code/v1.py")).read_bytes() == raw


def check_blocked_upload(page, url):
    page.goto(url)
    page.locator("#use-file").click()
    if page.locator("#clear-flow").is_visible():
        page.locator("#clear-flow").click()
    if page.locator("#with-analyst").is_checked():
        page.locator("#with-analyst").uncheck()
    page.locator("#max-repairs").select_option("0")
    src = b"def total(values):\n    slots = [0] * len(values)\n    return sum(values)\n"
    page.locator("#source-file").set_input_files(
        dict(name="slots.py", mimeType="text/x-python", buffer=src))
    if not page.locator("#case-spec").is_visible():
        page.locator("#open-cases").click()
    page.locator("#case-spec").fill('{"function":"total","cases":[{"id":"empty","args":[[]],"expected":0}]}')
    page.locator("#send-task").click()
    expect(page.locator("#status")).to_have_text("待人工处理")
    page.locator("[data-pane=behavior]").click()
    expect(page.locator("#download")).to_be_disabled()
    expect(page.locator("#detail")).to_contain_text("append")
    page.locator("#detail").get_by_role("button", name="第 2 行").click()
    expect(page.locator("#code .focused")).to_contain_text("slots")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def check_analyst(page, *, upload):
    page.set_viewport_size({"width": 1360, "height": 920})
    send = page.locator("#send-task")
    if upload:
        page.locator("#use-file").click()
        page.locator("#source-file").set_input_files(
            dict(name="sum.py", mimeType="text/x-python", buffer=GOOD_CODE.encode())
        )
    else:
        page.locator("#use-demo").click()
        page.locator("#scenario").select_option("repair_pass")
        page.locator("#max-repairs").select_option("2")
    page.locator("#with-analyst").check(timeout=3000)
    if upload:
        expect(send).to_be_disabled()
        page.locator("#task-requirement").fill("实现 total(values)，空列表返回 0。")
    expect(page.locator("#steps li").first).to_contain_text("需求分析")
    send.click()
    expect(page.locator("#status")).to_have_text("审查通过")
    expect(send).to_be_enabled()
    expect(page.locator("#steps li")).to_have_count(3 if upload else 5)
    page.locator("[data-pane=criteria]").click()
    expect(page.locator(".case-card")).to_have_count(3)
    expect(page.locator("#detail")).to_contain_text("total([])")
    if not upload:
        expect(page.locator("#message-count")).to_have_text("16")
        expect(page.locator("#detail")).to_contain_text("EMPTY_SUM")
        page.locator('[data-case="EMPTY"][data-version="1"]').click()
        expect(page.locator("#version")).to_have_value("1")
        expect(page.locator("#code .focused")).to_contain_text("else None")
        page.locator('[data-case="EMPTY"][data-version="2"]').click()
        expect(page.locator("#version")).to_have_value("2")
        expect(page.locator("#code .focused")).to_contain_text("return sum(values)")
        page.reload()
        expect(page.locator("#with-analyst")).to_be_checked()
        expect(page.locator(".case-card")).to_have_count(3)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    expect(page.locator("#download")).to_be_enabled()


def check_recovery(page):
    page.locator("#scenario").select_option("repair_failure")
    page.locator("#send-task").click()
    expect(page.locator("#status")).to_have_text("执行失败")
    expect(page.locator("#download")).to_be_disabled()
    expect(page.locator("#resume-run")).to_be_enabled(timeout=3000)
    page.locator("#resume-run").click()
    expect(page.locator("#status")).to_have_text("审查通过")
    expect(page.locator("#run-info")).to_contain_text("复用 3 个节点")
    expect(page.locator("#steps li").first).to_contain_text("已复用")
    expect(page.locator("#download")).to_be_enabled()
    expect(page.locator("#resume-run")).to_be_hidden()
    page.locator("#open-history").click()
    expect(page.locator("#history-list")).to_contain_text("修复时中断")
    page.locator("#close-history").click()


def check_comparisons(page):
    page.set_viewport_size({"width": 1360, "height": 920})
    page.locator("#use-demo").click()
    page.locator("#scenario").select_option("repair_pass")
    page.locator("#with-analyst").check()
    compare = page.locator("#compare-budgets")
    compare.click(timeout=4000)
    expect(page.locator("#comparison-summary")).to_contain_text("最小修复上限为 1 次")
    expect(compare).to_be_enabled()
    expect(page.locator("#comparison [data-limit]")).to_have_count(3)
    expect(page.locator('[data-limit="0"]')).to_contain_text("待人工处理")
    expect(page.locator('[data-limit="1"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator('[data-limit="2"]')).to_contain_text("16 条消息")
    page.locator('[data-limit="0"]').click()
    expect(page.locator("#status")).to_have_text("待人工处理")
    expect(page.locator("#download")).to_be_disabled()
    expect(page.locator("#message-count")).to_have_text("7")
    page.locator('[data-limit="2"]').click()
    expect(page.locator("#status")).to_have_text("审查通过")
    expect(page.locator("#download")).to_be_enabled()
    expect(page.locator(".case-card")).to_have_count(3)
    page.reload()
    expect(page.locator("#comparison-summary")).to_contain_text("最小修复上限为 1 次")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.locator("#scenario").select_option("repair_failure")
    expect(page.locator("#comparison")).to_be_hidden()
    compare.click()
    expect(page.locator("#comparison-summary")).to_contain_text("不作推荐")
    expect(page.locator("#resume-run")).to_be_enabled()
    page.locator("#use-file").click()
    expect(page.locator("#comparison")).to_be_hidden()
    expect(compare).to_be_hidden()


def drag_to(page, selector, target):
    box = page.locator(selector).bounding_box()
    if isinstance(target, tuple):
        view = page.locator("#flow-map").bounding_box()
        x = view["x"] + target[0] * view["width"] / 1220
        y = view["y"] + target[1] * view["height"] / 610
    else:
        to = page.locator(target).bounding_box()
        x, y = to["x"] + to["width"]/2, to["y"] + to["height"]/2
    page.mouse.move(box["x"] + box["width"]/2, box["y"] + box["height"]/2)
    page.mouse.down()
    page.mouse.move(x, y, steps=8)
    page.mouse.up()


def check_blank_canvas(page):
    page.set_viewport_size({"width": 1440, "height": 940})
    page.locator("#use-demo").click()
    page.locator("#scenario").select_option("repair_pass")
    page.locator("#open-designer").click()
    page.locator("#preset").select_option("blank")
    nodes = page.locator("[data-node]")
    expect(nodes).to_have_count(3)
    steps = [("coder", (530, 139)), ("reviewer", (747, 139)), ("analyst", (315, 139)),
             ("router", (747, 390)), ("fixer", (421, 390))]
    for i, (node, position) in enumerate(steps, 4):
        drag_to(page, f'[data-add="{node}"]', position)
        expect(nodes).to_have_count(i)
    apply = page.locator("#apply-flow")
    expect(apply).to_be_enabled()
    expect(page.locator("#flow-verdict")).to_contain_text("需求分析 → 编码")
    page.locator('[data-edge="coder.next"] .hit').click(force=True)
    page.locator("#delete-link").click()
    expect(apply).to_be_disabled()
    drag_to(page, '[data-out="coder.next"]', '[data-in="reviewer"]')
    expect(apply).to_be_enabled()
    drag_to(page, '[data-node="analyst"]', '[data-node="coder"]')
    expect(page.locator("#flow-verdict")).to_contain_text("编码 → 需求分析")
    page.locator("#flow-rule").select_option("blocker")
    expect(apply).to_be_enabled()
    page.locator("#store-flow").click()
    page.locator("#preset").select_option("blank")
    expect(nodes).to_have_count(3)
    page.locator("#restore-flow").click()
    expect(nodes).to_have_count(8)
    expect(page.locator("#flow-rule")).to_have_value("blocker")
    page.locator("#flow-file").set_input_files(
        dict(name="bad.json", mimeType="application/json", buffer=b'{"version":1,"version":1}')
    )
    expect(page.locator("#designer-toast")).to_contain_text("导入失败")
    expect(apply).to_be_enabled()
    apply.click()
    page.locator("#send-task").click()
    expect(page.locator("#status")).to_have_text("待人工处理")
    expect(page.locator("#route-log")).to_contain_text("未达到")
    expect(page.locator("#steps li").first).to_contain_text("编码")
    expect(page.locator("#download")).to_be_disabled()


def check_designer(page, *, upload):
    page.set_viewport_size({"width": 1440, "height": 940})
    page.locator("#use-demo").click()
    page.locator("#scenario").select_option("repair_pass")
    page.locator("#open-designer").click()
    dialog = page.locator("#designer")
    expect(dialog).to_be_visible(timeout=3000)
    apply = page.locator("#apply-flow")
    expect(apply).to_be_enabled()
    # Hold the reply while the old drawing is still on screen, even for an identical template.
    held = []
    page.route("**/api/plan", lambda route: held.append(route), times=1)
    with page.expect_request("**/api/plan"):
        page.locator("#preset").select_option("before")
    try:
        for action in (apply, page.locator("#export-flow"), page.locator("#store-flow")):
            expect(action).to_be_disabled()
    finally:
        held[0].continue_()
    expect(apply).to_be_enabled()
    expect(page.locator("#flow-verdict")).to_contain_text("需求分析 → 编码")
    node = page.locator('[data-node="analyst"]')
    original = node.get_attribute("transform")
    box = node.locator(".node-box").bounding_box()
    assert box, "The validated drawing must have a visible analyst node"
    x, y = box["x"] + box["width"] / 2, box["y"] + box["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 12, y + 75, steps=8)
    page.mouse.up()
    assert node.get_attribute("transform") != original
    page.locator("#undo-flow").click()
    expect(node).to_have_attribute("transform", original)
    # A disconnected edge is visible and prevents applying or exporting the drawing.
    page.locator('[data-edge="analyst.next"] .hit').click(force=True)
    page.locator("#delete-link").click()
    expect(apply).to_be_disabled()
    expect(page.locator("#export-flow")).to_be_disabled()
    page.locator('[data-out="analyst.next"]').click()
    page.locator('[data-in="coder"]').click()
    expect(apply).to_be_enabled()
    page.locator("#swap-order").click()
    expect(page.locator("#flow-verdict")).to_contain_text("编码 → 需求分析")
    page.locator("#flow-rule").select_option("ask")
    expect(apply).to_be_enabled()
    with page.expect_download() as grab:
        page.locator("#export-flow").click()
    exported = Path(grab.value.path()).read_bytes()
    assert b'"ask"' in exported and b'"task"' not in exported
    page.locator("#preset").select_option("review")
    expect(page.locator('[data-node="fixer"]')).to_have_count(0)
    page.locator("#flow-file").set_input_files(
        dict(name="flow.json", mimeType="application/json", buffer=exported)
    )
    expect(page.locator("#flow-rule")).to_have_value("ask")
    apply.click()
    expect(dialog).to_be_hidden()
    expect(page.locator("#plan-info")).to_contain_text("人工确认")
    expect(page.locator("#steps li").first).to_contain_text("编码")
    page.locator("#send-task").click()
    expect(page.locator("#gate")).to_be_visible(timeout=6000)
    expect(page.locator("#gate")).to_contain_text("EMPTY_SUM")
    expect(page.locator("#download")).to_be_disabled()
    page.reload()
    expect(page.locator("#gate")).to_be_visible()
    page.locator("#approve-repair").click()
    expect(page.locator("#status")).to_have_text("审查通过")
    expect(page.locator("#route-log")).to_contain_text("已确认")
    expect(page.locator("#download")).to_be_enabled()
    page.locator("#view-flow").click()
    expect(page.locator('[data-edge="router.repair"]')).to_have_class(re.compile(".*taken.*"))
    expect(page.locator("#apply-flow")).to_be_hidden()
    page.locator("#close-designer").click()
    if upload:
        page.locator("#use-task").click()
        page.locator("#online-task").fill("实现 total(values)。")
        page.locator("#open-designer").click()
        page.locator("#preset").select_option("after")
        expect(apply).to_be_enabled()
        apply.click()
        page.locator("#change-request").fill("空列表返回 0。")
        page.locator("#send-task").click()
        expect(page.locator("#status")).to_have_text("审查通过")
        expect(page.locator("#steps li")).to_have_count(5)
        expect(page.locator("#change-request")).to_have_value("空列表返回 0。")
        expect(page.locator("#message-count")).to_have_text("15")
    else:
        page.locator("#use-task").click()
        page.locator("#online-task").fill("实现 total(values)。")
        expect(page.locator("#send-task")).to_be_disabled()
    page.set_viewport_size({"width": 390, "height": 844})
    page.locator("#open-designer").click()
    expect(dialog).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    assert dialog.evaluate("d => d.scrollWidth <= d.clientWidth + 1")
    page.locator("#close-designer").click()


def check_behavior(page, url):
    page.set_viewport_size({"width": 1360, "height": 900})
    page.goto(url)
    expect(page.locator("#send-task")).to_be_enabled()
    page.locator("#open-cases").click()
    page.locator("#sample-cases").click()
    expect(page.locator("#case-count")).to_contain_text("total")
    page.locator("#send-task").click()
    expect(page.locator("#status")).to_have_text("审查通过")
    expect(page.locator("#behavior-status")).to_contain_text("功能验收通过")
    expect(page.locator("#detail")).to_contain_text("实际")
    expect(page.locator("#download")).to_be_enabled()
    page.locator("#version").select_option("1")
    expect(page.locator("#behavior-status")).to_contain_text("v2")
    expect(page.locator("#detail")).to_contain_text("不符")
    expect(page.locator("#detail")).to_contain_text("null")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    # Reload restores the previous graph. Only quick settings permit direct edits of the limit.
    if page.locator("#clear-flow").is_visible():
        page.locator("#clear-flow").click()
    page.locator("#scenario").select_option("direct_pass")
    page.locator("#max-repairs").select_option("0")
    if not page.locator("#case-spec").is_visible():
        page.locator("#open-cases").click()
    data = b'{"function":"total","cases":[{"id":"miss","args":[[]],"expected":7}]}'
    page.locator("#case-file").set_input_files({"name":"cases.json", "mimeType":"application/json",
                                                "buffer":data})
    expect(page.locator("#case-count")).to_contain_text("1")
    page.locator("#send-task").click()
    expect(page.locator("#status")).to_have_text("待人工处理")
    expect(page.locator("#behavior-status")).to_contain_text("功能验收未通过")
    expect(page.locator("#detail")).to_contain_text("原审查通过")
    expect(page.locator("#download")).to_be_disabled()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.reload()
    page.locator("#open-history").click()
    page.locator("#history-list button").first.click()
    expect(page.locator("#behavior-status")).to_contain_text("功能验收未通过")
    expect(page.locator("#download")).to_be_disabled()
    page.locator("#use-task").click()
    expect(page.locator("#case-spec")).to_have_value("")


def check_parallel(page, url):
    page.set_viewport_size({"width": 1360, "height": 920})
    page.goto(url)
    expect(page.locator("#send-task")).to_be_enabled()
    page.locator("#use-demo").click()
    if page.locator("#clear-flow").is_visible():
        page.locator("#clear-flow").click()
    page.locator("#scenario").select_option("repair_pass")
    page.locator("#max-repairs").select_option("2")
    page.locator("#open-designer").click()
    signature = page.locator('[data-branch="signature"]')
    complexity = page.locator('[data-branch="complexity"]')
    signature.drag_to(page.locator('[data-node="reviewer"]'))
    expect(signature).to_have_attribute("aria-pressed", "true")
    complexity.click()
    expect(complexity).to_have_attribute("aria-pressed", "true")
    page.locator("#undo-flow").click()
    expect(complexity).to_have_attribute("aria-pressed", "false")
    page.locator("#redo-flow").click()
    expect(complexity).to_have_attribute("aria-pressed", "true")
    page.locator("#flow-rule").select_option("progress")
    page.locator("#store-flow").click()
    page.locator("#apply-flow").click()
    expect(page.locator("#plan-info")).to_contain_text("并行")
    if not page.locator("#case-spec").is_visible():
        page.locator("#open-cases").click()
    page.locator("#sample-cases").click()
    page.locator("#send-task").click()
    expect(page.locator("#status")).to_have_text("审查通过")
    page.locator('[data-pane="parallel"]').click()
    expect(page.locator("#detail .review-branch")).to_have_count(4)
    expect(page.locator("#detail")).to_contain_text("接口核对")
    expect(page.locator("#detail")).to_contain_text("复杂度分析")
    expect(page.locator("#detail")).to_contain_text("v2")
    page.locator("#detail .branch-line").first.click()
    expect(page.locator("#code .focused")).to_have_count(1)
    page.locator("#version").select_option("1")
    expect(page.locator("#detail")).to_contain_text("v1")
    expect(page.locator("#detail")).to_contain_text("退回")
    page.locator("#view-flow").click()
    expect(signature).to_be_disabled()
    expect(complexity).to_have_attribute("aria-pressed", "true")
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.locator("#designer").evaluate("el => el.scrollWidth <= el.clientWidth + 1")
    page.locator("#close-designer").click()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    expect(page.locator("#download")).to_be_enabled()


def check_direct_files(browser):
    import json
    from zipfile import ZipFile

    class ScriptedEdits:
        def complete(self, request):
            files = request.context["files"]
            if request.role == "analyst":
                return json.dumps({"summary": "调整数量", "steps": [
                    {"path": path, "action": "改为 2"} for path in files]})
            if request.role == "coder":
                return json.dumps({"summary": "更新数量", "changes": [
                    {"path": path, "reason": "更新数量", "edits": [{"before": "1", "after": "2"}]}
                    for path in files]})
            return json.dumps({"verdict": "pass", "summary": "已核对", "issues": []})

    def file(name, data):
        return dict(name=name, mimeType="text/plain", buffer=data)

    first = file("计数.py", b"\xef\xbb\xbfCOUNT = 1\r\n")
    second = file("other.js", b"export const count = 1;\n")
    errors = []
    with tempfile.TemporaryDirectory() as work, local_server(work, upload=False, factory=ScriptedEdits) as url:
        page = browser.new_page(viewport={"width": 1360, "height": 900}, locale="zh-CN")
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url + "/")
                   else route.abort())
        q = page.locator
        try:
            page.goto(url + "/project")
            expect(q("#choose-project")).to_be_enabled()
            assert q("#project-file").get_attribute("multiple") is not None
            q("#project-file").set_input_files(first)
            expect(q("#scope-files input:checked")).to_have_count(1)
            q("#project-task").fill("将数量改为 2")
            q("#project-submit").click()
            expect(q("#project-status")).to_have_text("复审通过")
            expect(q("#project-download")).to_have_text("下载修改稿")
            expect(q("#download-file")).to_be_hidden()
            page.reload()
            expect(q("#project-download")).to_be_enabled()
            with page.expect_download() as downloaded:
                q("#project-download").click()
            assert downloaded.value.suggested_filename == "计数.py"
            assert downloaded.value.path().read_bytes() == b"\xef\xbb\xbfCOUNT = 2\r\n"
            q("#project-new").click()

            q("#project-file").set_input_files([first, second])
            expect(q("#scope-files input:checked")).to_have_count(2)
            q("#scope-files .file-folder").first.click()
            q("#folder-value").fill("src")
            q("#folder-save").click()
            expect(q("#scope-files code").first).to_have_text("src/计数.py")
            q("#scope-files input").last.uncheck()
            q("#extra-files").set_input_files([first, file("logo.bin", b"\x00\x01")])
            expect(q("#scope-files input")).to_have_count(4)
            expect(q("#scope-files input:checked")).to_have_count(2)
            expect(q("#scope-files input").last).to_be_disabled()
            q("#extra-files").set_input_files(second)
            expect(q("#project-error")).to_be_visible()
            expect(q("#scope-files input")).to_have_count(4)
            q("#scope-files .file-remove").nth(2).click()
            expect(q("#scope-files input")).to_have_count(3)
            q("#scope-files input").nth(1).check()
            q("#project-task").fill("把两个文件里的值同时改为 2")
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            q("#project-submit").click()
            expect(q("#project-status")).to_have_text("复审通过")
            expect(q("#changes-list button")).to_have_count(2)
            q("#next-change").click()
            expect(q("#diff-path")).to_have_text("other.js")
            expect(q("#diff-code")).to_contain_text("count = 2")
            with page.expect_download() as individual:
                q("#download-file").click()
            assert individual.value.suggested_filename == "other.js"
            assert individual.value.path().read_bytes() == b"export const count = 2;\n"
            with page.expect_download() as bundle:
                q("#project-download").click()
            with ZipFile(bundle.value.path()) as archive:
                assert archive.namelist() == ["src/计数.py", "other.js", "logo.bin"]
                assert archive.read("src/计数.py") == b"\xef\xbb\xbfCOUNT = 2\r\n"
                assert archive.read("other.js") == individual.value.path().read_bytes()
                assert archive.read("logo.bin") == b"\x00\x01"
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            q("#project-new").click()
            q("#project-file").set_input_files(first)
            expect(q("#scope-files input:checked")).to_have_count(1)
            q("#scope-files .file-remove").click()
            expect(q("#scope")).to_be_hidden()
            q("#choose-project").evaluate("""button => {
                const transfer = new DataTransfer();
                transfer.items.add(new File(['x = 1'], 'source.py'));
                transfer.items.add(new File(['# notes'], 'guide.md'));
                button.dispatchEvent(new DragEvent('drop', {dataTransfer: transfer, cancelable: true}));
            }""")
            expect(q("#scope-files input:checked")).to_have_count(2)
            q("#scope-files .file-folder").last.click()
            q("#folder-value").fill("../invalid")
            q("#folder-save").click()
            expect(q("#folder-error")).to_contain_text("相对路径")
            q("#folder-cancel").click()
            expect(q("#scope-files code").last).to_have_text("guide.md")
            expect(q("#scope-files input:checked")).to_have_count(2)
            q("#project-file").set_input_files([first, file("extra.zip", b"placeholder")])
            expect(q("#project-error")).to_contain_text("单独")
            expect(q("#project-submit")).to_be_disabled()
            assert not errors, errors
        finally:
            page.close()


def check_project(browser):
    from se02.projects.example import DEMO_TASK, ExampleProvider, sample

    errors = []
    with tempfile.TemporaryDirectory() as work, local_server(work, upload=False, factory=ExampleProvider) as url:
        page = browser.new_page(viewport={"width": 1360, "height": 920}, locale="zh-CN")
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url + "/")
                   else route.abort())
        try:
            page.goto(url)
            expect(page.locator("#use-project")).to_contain_text("多文件")
            page.set_viewport_size({"width": 375, "height": 812})
            page.locator("#use-file").click()
            expect(page.locator("#mode-note")).not_to_contain_text("null")
            assert page.locator(".setup .switch").evaluate("el => el.scrollWidth <= el.clientWidth")
            page.set_viewport_size({"width": 1360, "height": 920})
            page.locator("#use-project").click()
            expect(page.locator("#project-submit")).to_be_disabled()
            page.locator("#load-example").click()
            expect(page.locator("#scope-files input:checked")).to_have_count(3)
            assert "null" not in page.locator("#send-notice").inner_text()
            expect(page.locator("#project-task")).to_have_value(DEMO_TASK)
            page.locator("#file-filter").fill("swatch")
            expect(page.locator("#scope-files input")).to_be_disabled()
            page.locator("#file-filter").fill("")
            page.locator("#clear-files").click()
            expect(page.locator("#project-submit")).to_be_disabled()
            page.locator("#select-code").click()
            expect(page.locator("#project-submit")).to_be_enabled()
            page.locator("#project-demo").click()
            expect(page.locator("#project-status")).to_have_text("复审通过")
            expect(page.locator("#changes-list button")).to_have_count(3)
            expect(page.locator("#project-steps")).to_contain_text("修复")
            page.locator("#next-change").click()
            expect(page.locator("#diff-path")).to_contain_text("shop/order.py")
            expect(page.locator("#diff-code")).to_contain_text("member=member")
            page.locator('[data-diff="before"]').click()
            expect(page.locator("#diff-code")).not_to_contain_text("member=member")
            page.locator('[data-diff="after"]').click()
            expect(page.locator("#diff-code")).to_contain_text("member=member")
            page.locator("#prev-change").click()
            page.locator("#changes-list button").last.click()
            expect(page.locator("#diff-path")).to_contain_text("tests/test_order.py")
            page.set_viewport_size({"width": 390, "height": 844})
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.reload()
            expect(page.locator("#project-status")).to_have_text("复审通过")
            with page.expect_download() as downloaded:
                page.locator("#project-download").click()
            from zipfile import ZipFile
            with ZipFile(downloaded.value.path()) as output:
                assert b"member=member" in output.read("shop/order.py")
                assert output.read("assets/swatch.bin") == bytes((0, 68, 122, 240, 255))
            page.locator("#project-new").click()
            upload = page.locator("#project-file")
            upload.set_input_files(dict(name="bad.zip", mimeType="application/zip", buffer=b"broken"))
            expect(page.locator("#project-error")).to_be_visible()
            upload.set_input_files(dict(name="shop.zip", mimeType="application/zip", buffer=sample()))
            expect(page.locator("#scope-files input:checked")).to_have_count(3)
            page.locator("#project-task").fill(DEMO_TASK)
            page.locator("#project-limit").select_option("0")
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
            page.locator("#project-submit").click()
            expect(page.locator("#project-status")).to_have_text("待人工处理")
            expect(page.locator("#project-download")).to_be_disabled()
            expect(page.locator("#download-file")).to_be_disabled()
            page.locator("#open-projects").click()
            expect(page.locator("#project-history .open-record")).to_have_count(2)
            page.locator("#project-history .open-record").last.click()
            expect(page.locator("#project-download")).to_be_enabled()
            page.locator("#open-projects").click()
            page.once("dialog", lambda dialog: dialog.accept())
            page.locator("#project-history .record-row").last.locator(".plain").click()
            expect(page.locator("#project-history .open-record")).to_have_count(1)
            page.locator("#close-projects").click()
            expect(page.locator("#project-intake")).to_be_visible()
            assert not errors, errors
        finally:
            page.close()


def check_project_review(browser):
    from se02.projects.example import ExampleProvider, sample_acceptance

    errors = []
    with tempfile.TemporaryDirectory() as work, local_server(work, upload=False, factory=ExampleProvider) as url:
        page = browser.new_page(viewport={"width": 390, "height": 844}, locale="zh-CN")
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url + "/")
                   else route.abort())
        q = page.locator

        def fits():
            assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")

        try:
            page.goto(url + "/project")
            q("#load-example").click()
            expect(q("#project-submit")).to_be_enabled()
            q("#collaboration-settings summary").click()
            expect(q("#project-rule option")).to_have_count(6)
            q("#project-cases").fill("bad JSON")
            expect(q("#project-submit")).to_be_disabled()
            q("#sample-cases").click()
            expect(q("#case-help")).to_contain_text("6 条")
            q("#clear-cases").click()
            expect(q("#project-cases")).to_have_value("")
            q("#case-file").set_input_files(dict(name="shop.json", mimeType="application/json",
                                                 buffer=sample_acceptance().encode()))
            expect(q("#case-help")).to_contain_text("6 条")
            q("#project-rule").select_option("ask")
            fits()
            q("#project-submit").click()
            expect(q("#approval-panel")).to_be_visible()
            expect(q("#approval-panel")).to_contain_text("shop/order.py")
            expect(q("#project-download")).to_be_disabled()
            q("#approval-preview summary").click()
            expect(q("#approval-preview")).to_contain_text("def shipping_fee")
            fits()
            page.reload()
            expect(q("#approval-panel")).to_be_visible()
            q("#allow-repair").click()
            expect(q("#project-status")).to_have_text("复审通过")
            expect(q("#approval-panel")).to_be_hidden()
            expect(q("#review-evidence summary")).to_contain_text("6 / 6")
            q("#review-evidence summary").click()
            expect(q("#review-branches > *")).to_have_count(4)
            q('[data-panel="cases"]').click()
            expect(q("#evidence-content")).to_contain_text("threshold")
            expect(q("#evidence-content")).to_contain_text("100")
            q('[data-panel="rules"]').click()
            expect(q("#evidence-content")).to_contain_text("R01")
            expect(q("#evidence-content")).to_contain_text("order_total")
            q('[data-panel="links"]').click()
            expect(q("#evidence-content")).to_contain_text("member")
            expect(q("#evidence-content")).to_contain_text("4 处断言")
            q('[data-panel="issues"]').click()
            expect(q("#evidence-content")).to_contain_text("已解决")
            expect(q("#review-route")).to_contain_text("复查")
            fits()
            q("#review-round").select_option("0")
            expect(q("#review-route")).to_contain_text("已确认")
            expect(q("#evidence-content")).to_contain_text("I001")
            q('#evidence-content button[data-path="shop/order.py"]').first.click()
            expect(q("#diff-path")).to_have_text("shop/order.py")
            fits()
            page.set_viewport_size({"width": 1360, "height": 920})
            q("#project-new").click()
            q("#collaboration-settings summary").click()
            q("#project-rule").select_option("ask")
            q("#project-demo").click()
            q("#decline-repair").click()
            expect(q("#project-status")).to_have_text("待人工处理")
            expect(q("#project-download")).to_be_disabled()
            expect(q("#changes-list button")).to_have_count(3)
            assert not errors, errors
        finally:
            page.close()


def run(browser, upload):
    errors = []
    with tempfile.TemporaryDirectory() as work, local_server(work, upload=upload) as url:
        page = browser.new_page(viewport={"width": 1360, "height": 920}, locale="zh-CN")
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url + "/")
                   else route.abort())
        try:
            page.goto(url)
            expect(page.locator("#send-task")).to_be_enabled()
            expect(page.locator("footer span").first).to_have_text("FlowReview")
            if upload:
                check_upload(page, Path(work))
            else:
                check_scenarios(page)
            check_analyst(page, upload=upload)
            if not upload:
                check_recovery(page)
                check_comparisons(page)
            check_designer(page, upload=upload)
            if not upload:
                check_blank_canvas(page)
                check_behavior(page, url)
                check_parallel(page, url)
            else:
                check_blocked_upload(page, url)
            assert not errors, errors
        finally:
            page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            run(browser, upload=False)
            run(browser, upload=True)
            check_project(browser)
            check_project_review(browser)
            check_direct_files(browser)
            print("Offline scenarios, versioned downloads, history and upload checks passed.")
        finally:
            browser.close()
