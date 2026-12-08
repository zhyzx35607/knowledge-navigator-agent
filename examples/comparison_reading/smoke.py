#!/usr/bin/env python3
"""用真实浏览器完成两份来源的比较阅读、保存、重开、回链与 Markdown 核对。

先安装 Playwright Python 包并准备 Chromium：
    python -m pip install playwright
    python -m playwright install chromium
然后运行：
    python examples/comparison_reading/smoke.py
"""
from __future__ import annotations

import argparse
import base64
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).resolve().parent
SOURCES = (
    ("项目组资料共享规则.md", "资料管理员应在 2 个工作日内通知接收人删除下载到本地的副本和导出文件。"),
    ("平台资料访问规则.md", "已下载的本地副本由接收人在 5 个工作日内删除；平台生成的加密备份保留 30 日，之后自动清除。"),
)
TOPIC = "撤销访问后，本地副本与缓存如何处理？"
NOTE_TITLE = "访问撤销后的本地副本与缓存差异"
DIFFERENCE = "项目组规则要求 2 个工作日内通知并在每日同步时清缓存；平台规则给接收人 5 个工作日删除本地副本，并让加密备份保留 30 日。"


class ChineseHelpFormatter(argparse.RawDescriptionHelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        return super().add_usage(usage, actions, groups, prefix="用法：")

    def start_section(self, heading):
        if heading in {"options", "optional arguments"}:
            heading = "选项"
        super().start_section(heading)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def available_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_app(base_url: str, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("应用在健康检查就绪前退出")
        try:
            response = httpx.get(f"{base_url}/api/health", timeout=1)
            if response.status_code == 200 and response.json().get("status") == "ok":
                return
        except (httpx.HTTPError, ValueError):
            time.sleep(0.2)
    raise RuntimeError("等待本地应用启动超时")


def select_text(page, selector: str, text: str) -> None:
    selected = page.locator(selector).evaluate("""(root, needle) => {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      let textNode;
      while ((textNode = walker.nextNode())) {
        const start = textNode.textContent.indexOf(needle);
        if (start < 0) continue;
        const range = document.createRange();
        range.setStart(textNode, start);
        range.setEnd(textNode, start + needle.length);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        return true;
      }
      return false;
    }""", text)
    require(selected, f"阅读栏中找不到预期选文：{text[:36]}")


def import_sources(base_url: str) -> dict[str, str]:
    files = [{
        "filename": filename,
        "content_base64": base64.b64encode((FIXTURES / filename).read_bytes()).decode("ascii"),
    } for filename, _ in SOURCES]
    response = httpx.post(f"{base_url}/api/documents/import", json={"files": files}, timeout=20)
    response.raise_for_status()
    imported = response.json().get("imported", [])
    require(len(imported) == 2, "示例规则资料没有全部导入应用")
    by_title = {document["title"]: document["id"] for document in imported}
    require(all(filename in by_title for filename, _ in SOURCES), "导入结果缺少预期来源")
    return by_title


def run(open_browser: bool, headed: bool, output_path: Path) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as error:
        raise RuntimeError("缺少 Playwright，请先执行 python -m pip install playwright") from error

    with tempfile.TemporaryDirectory(prefix=".comparison-reading-smoke-", dir=ROOT) as temporary:
        database = Path(temporary) / "knowledge.sqlite3"
        port = available_port()
        base_url = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment["KNOWLEDGE_DB"] = str(database)
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
             "--port", str(port), "--log-level", "warning"],
            cwd=ROOT,
            env=environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            wait_for_app(base_url, process)
            document_ids = import_sources(base_url)
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=not headed)
                page = browser.new_page()
                page.goto(base_url, wait_until="networkidle")
                require(page.locator("#comparison-create-selected").count() == 1,
                        "首页没有并排比较入口")
                page.locator("#select-none").click()
                for filename, _ in SOURCES:
                    page.locator(f'#documents input[type="checkbox"][value="{document_ids[filename]}"]').check()
                page.locator("#comparison-create-selected").click()
                page.locator("#comparison-screen").wait_for(state="visible")
                page.locator("#comparison-name").fill(NOTE_TITLE)

                page.locator("#comparison-left-search input").fill("2 个工作日内")
                page.locator("#comparison-left-search button[type='submit']").click()
                require("2 个工作日内" in page.evaluate("window.getSelection().toString()"),
                        "左侧搜索没有定位到匹配原文")
                page.locator("#comparison-right-search input").fill("5 个工作日内")
                page.locator("#comparison-right-search button[type='submit']").click()
                require("5 个工作日内" in page.evaluate("window.getSelection().toString()"),
                        "右侧搜索没有定位到匹配原文")
                page.locator("#comparison-divider").evaluate("element => { element.value = '38'; element.dispatchEvent(new Event('input', { bubbles: true })); }")
                require(page.locator("#comparison-width-label").inner_text() == "38% / 62%",
                        "左右栏宽没有随控件调整")

                page.locator("#comparison-add-row").click()
                page.locator('[data-comparison-field="topic"]').last.fill(TOPIC)
                select_text(page, "#comparison-left-body", SOURCES[0][1])
                page.locator("#comparison-add-left").click()
                select_text(page, "#comparison-right-body", SOURCES[1][1])
                page.locator("#comparison-add-right").click()
                page.locator('[data-comparison-field="difference"]').last.fill(DIFFERENCE)
                require(SOURCES[0][1] in page.locator("#comparison-screen").inner_text(),
                        "左侧原文没有加入比较行")
                require(SOURCES[1][1] in page.locator("#comparison-screen").inner_text(),
                        "右侧原文没有加入比较行")
                page.locator("#comparison-save").click()
                page.locator("#comparison-status").get_by_text("比较笔记已保存", exact=False).wait_for(
                    state="visible", timeout=10000,
                )

                with httpx.Client(base_url=base_url, timeout=15) as client:
                    saved_items = client.get("/api/comparisons").raise_for_status()
                    comparisons = saved_items.json()
                    comparison = next(item for item in comparisons if item["title"] == NOTE_TITLE)
                    comparison_id = comparison["id"]
                    saved = client.get(f"/api/comparisons/{comparison_id}").json()
                    require(len(saved["rows"]) == 1, "保存后比较笔记缺少比较行")
                    row = saved["rows"][0]
                    left = row.get("left_excerpt") or {}
                    right = row.get("right_excerpt") or {}
                    require(left.get("quote") == SOURCES[0][1], "左侧摘录与浏览器选文不一致")
                    require(right.get("quote") == SOURCES[1][1], "右侧摘录与浏览器选文不一致")
                    require(row.get("difference", row.get("note")) == DIFFERENCE,
                            "差异说明没有保存")

                    # 刷新浏览器并通过已保存列表重新打开比较笔记。
                    page.reload(wait_until="networkidle")
                    page.locator("#comparison-nav").click()
                    page.locator(f"#comparison-entry-{comparison_id}").click()
                    page.locator("#comparison-screen").wait_for(state="visible")
                    page.locator("#comparison-status").get_by_text("比较笔记已载入", exact=False).wait_for(
                        state="visible", timeout=10000,
                    )
                    require(page.locator("#comparison-name").input_value() == NOTE_TITLE
                            and page.locator('[data-comparison-field="topic"]').last.input_value() == TOPIC
                            and page.locator('[data-comparison-field="difference"]').last.input_value() == DIFFERENCE,
                            "从保存列表重开后没有恢复比较标题、行主题或差异说明")

                    for side, excerpt in (("left", left), ("right", right)):
                        page.locator(f".comparison-return-{side}").last.click()
                        page.locator("#reading-dialog").wait_for(state="visible")
                        require(page.locator("#reading-dialog").get_attribute("data-document-id")
                                == excerpt["document_id"], f"点击{side}侧回链后打开了错误来源")
                        require(page.locator("#reading-body mark").inner_text() == excerpt["quote"],
                                f"点击{side}侧回链后未高亮保存的摘录位置")
                        page.locator("#reading-close").click()

                    exported = client.get(f"/api/comparisons/{comparison_id}/export.md")
                    exported.raise_for_status()
                    markdown = exported.text
                    require(TOPIC in markdown and DIFFERENCE in markdown,
                            "Markdown 导出缺少比较主题或差异说明")
                    for excerpt in (left, right):
                        require(excerpt["quote"] in markdown, "Markdown 导出中的原文摘录不一致")
                        require(excerpt["source_url"] in markdown, "Markdown 导出缺少来源链接")
                        require(str(excerpt["start"]) in markdown and str(excerpt["end"]) in markdown,
                                "Markdown 导出缺少摘录字符位置")
                    output_path.parent.mkdir(parents=True, exist_ok=True)
                    output_path.write_text(markdown, encoding="utf-8")

                if open_browser:
                    page.goto(f"{base_url}/?comparison_id={comparison_id}")
                    print(f"应用已在浏览器中打开：{base_url}/?comparison_id={comparison_id}")
                    print("按回车关闭临时应用。")
                    input()
                browser.close()
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=10)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, add_help=False, formatter_class=ChineseHelpFormatter,
    )
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument("--headed", action="store_true", help="显示 Chromium 窗口进行交互")
    parser.add_argument("--keep-open", action="store_true",
                        help="验证完成后继续运行临时应用，回车后关闭；配合 --headed 显示浏览器窗口")
    parser.add_argument("--output", type=Path, default=ROOT / ".tmp" / "comparison-reading.md",
                        metavar="文件", help="导出的 Markdown 保存位置（默认：.tmp/comparison-reading.md）")
    args = parser.parse_args()
    try:
        run(open_browser=args.keep_open, headed=args.headed, output_path=args.output.resolve())
    except (OSError, RuntimeError, httpx.HTTPError, KeyError, IndexError, StopIteration) as error:
        print(f"比较阅读冒烟失败：{error}", file=sys.stderr)
        return 1
    print(f"比较阅读通过：已导入两份资料、通过浏览器保存并重开比较行、核对双侧原文定位和 Markdown 导出（{args.output.resolve()}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
