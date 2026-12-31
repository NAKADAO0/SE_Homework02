"""Optional Chromium checks. Run with PYTHONPATH=src and Playwright installed."""

from contextlib import contextmanager
from pathlib import Path
import tempfile
import threading

from playwright.sync_api import expect, sync_playwright

from se02.providers import MockProvider
from se02.providers.mock import GOOD_CODE
from se02.web.manager import JobManager
from se02.web.server import make_server


@contextmanager
def local_server(root, *, upload):
    factory = (lambda: MockProvider("repair_pass")) if upload else None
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
            assert not errors, errors
        finally:
            page.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        try:
            run(browser, upload=False)
            run(browser, upload=True)
            print("Offline scenarios, versioned downloads, history and upload checks passed.")
        finally:
            browser.close()
