#!/usr/bin/env python3
"""通过真实 HTTP、文件选择器和浏览器下载验收阅读摘录。"""

import argparse
import base64
import hashlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import tempfile
import time
import traceback
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
QUERY = "榕湾档案"
SELECTION = [3, 1]
SNAPSHOT_FIELDS = (
    "document_id", "title", "version", "digest", "citation_id", "quote", "start", "end",
)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def save_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def request_json(base_url, path, errors, payload=None, method=None):
    data = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {} if data is None else {"Content-Type": "application/json"}
    try:
        with urlopen(Request(base_url + path, data=data, headers=headers, method=method), timeout=10) as response:
            return json.loads(response.read())
    except HTTPError as error:
        if error.code >= 500:
            errors.append(f"HTTP 服务端错误：{error.code} {path}")
        raise


def available_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def start_app(temporary, port, logs):
    environment = os.environ.copy()
    environment.update({
        "KNOWLEDGE_DB": str(temporary / "knowledge.sqlite3"),
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONPATH": os.pathsep.join(filter(None, [str(ROOT), environment.get("PYTHONPATH")])),
        "TMPDIR": str(temporary), "TMP": str(temporary), "TEMP": str(temporary),
        "XDG_CACHE_HOME": str(temporary / "cache"),
    })
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=environment, stdout=logs, stderr=subprocess.STDOUT,
    )


def await_health(process, base_url, errors):
    deadline = time.monotonic() + 40
    while time.monotonic() < deadline:
        require(process.poll() is None, "应用在健康检查前退出，请检查 uvicorn.log。")
        try:
            require(request_json(base_url, "/api/health", errors)["status"] == "ok", "应用健康检查未通过。")
            return
        except HTTPError:
            raise
        except (URLError, TimeoutError):
            time.sleep(0.2)
    raise RuntimeError("等待应用启动超时，请检查 uvicorn.log。")


def browser_executable(chromium):
    configured = os.getenv("CHROMIUM_EXECUTABLE_PATH") or os.getenv("PLAYWRIGHT_EXECUTABLE_PATH")
    if configured:
        executable = Path(configured).expanduser()
        require(executable.is_file(), f"找不到指定的 Chromium：{executable}")
        return executable
    default = Path(chromium.executable_path)
    if default.is_file():
        return default
    cache = Path(os.getenv("PLAYWRIGHT_BROWSERS_PATH", str(Path.home() / ".cache/ms-playwright")))
    for pattern in (
        "chromium-*/chrome-linux64/chrome", "chromium-*/chrome-linux/chrome",
        "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell",
        "chromium_headless_shell-*/chrome-linux/headless_shell",
    ):
        candidates = sorted(cache.glob(pattern), reverse=True)
        if candidates:
            return candidates[0]
    raise RuntimeError("未找到已有 Chromium；请设置 CHROMIUM_EXECUTABLE_PATH，本脚本不会下载浏览器。")


def create_fixtures(directory):
    fixtures = []
    for label, period, emoji in (("甲", "清晨", "📚"), ("乙", "午后", "🧭"), ("丙", "傍晚", "🚢")):
        intro = f"前记：🌿此处保存{label}册当天登记信息，下面另列现场原话。"
        quote = (f"{QUERY}记载：{period}六点，整理员把蓝色索引卡{emoji}放入木匣。\n"
                 f"第二行保留中文标点、“原样引句”和两个空格  的间隔，现场编号为{label}册。")
        tail = f"附记：{label}册这一段不是检索摘录，不能混入下载文件。"
        body = f"# 临海田野笔记{label}册\n\n{intro}\n\n{quote}\n\n{tail}\n"
        path = directory / f"临海卷{label}.md"
        path.write_bytes(body.encode("utf-8"))
        fixtures.append({"filename": path.name, "path": str(path), "body": body,
                         "quote": quote, "intro": intro, "tail": tail})
    return fixtures


def same_snapshot(citations, expected):
    return [tuple(item.get(field) for field in SNAPSHOT_FIELDS) for item in citations] == [
        tuple(item.get(field) for field in SNAPSHOT_FIELDS) for item in expected
    ]


def validate_markdown(markdown, record, base_url, fixtures):
    blocks = re.findall(r"(?ms)^## 结果 ([1-9]\d*)\n(.*?)(?=^## 结果 \d+\n|\Z)", markdown)
    require([int(number) for number, _ in blocks] == SELECTION, "下载文件的结果编号或顺序不是 3、1。")
    require(markdown.startswith("# 阅读摘录\n"), "下载文件不是阅读摘录 Markdown。")
    require(record["query"] in markdown, "下载文件缺少原检索词。")
    sources = []
    for number_text, section in blocks:
        number = int(number_text)
        citation = record["citations"][number - 1]
        original = re.search(r"(?ms)^### 原文\n\n(`{3,})text\n(.*?)\n\1\n*\Z", section)
        require(original is not None, f"结果 {number} 缺少独立的原文代码块。")
        require(original[2] == citation["quote"], f"结果 {number} 的下载原文发生逐字符变化。")
        metadata = {
            "标题": "title", "文档 ID": "document_id", "引用 ID": "citation_id",
            "来源版本": "version", "起始字符偏移": "start", "结束字符偏移": "end", "SHA256": "digest",
        }
        for label, field in metadata.items():
            require(f"{label}：{citation[field]}\n" in section, f"结果 {number} 的{label}不符。")
        links = re.findall(r"\[打开来源文档\]\(([^\n)]+)\)", section)
        require(len(links) == 1, f"结果 {number} 必须具有唯一回源链接。")
        parsed = urlsplit(links[0])
        require(f"{parsed.scheme}://{parsed.netloc}" == base_url and parsed.path == "/",
                f"结果 {number} 的回源链接未指向本次实际应用。")
        require(parse_qs(parsed.query) == {
            "document_id": [citation["document_id"]], "version": [str(citation["version"])],
            "start": [str(citation["start"])], "end": [str(citation["end"])], "read": ["1"],
        }, f"结果 {number} 的回源版本或字符范围错误。")
        sources.append({"result_number": number, "url": links[0], "citation": citation})
    require(record["citations"][1]["quote"] not in markdown, "未选中的结果 2 混入了下载文件。")
    for fixture in fixtures:
        require(fixture["intro"] not in markdown and fixture["tail"] not in markdown,
                "检索摘录以外的前记或附记混入了下载文件。")
    return sources


def exercise_browser(context, base_url, temporary, output, report):
    from playwright.sync_api import expect

    errors = report["errors"]
    searches = report["search_requests"]

    def watch_page(observed):
        observed.on("console", lambda message: errors.append(f"浏览器控制台错误：{message.text}")
                    if message.type == "error" else None)
        observed.on("pageerror", lambda error: errors.append(f"页面脚本异常：{error}"))

    context.on("page", watch_page)
    context.on("response", lambda response: errors.append(f"浏览器 HTTP 服务端错误：{response.status} {response.url}")
               if response.status >= 500 else None)
    context.on("request", lambda request: searches.append(request.post_data_json)
               if request.method == "POST" and urlsplit(request.url).path == "/api/search" else None)
    page = context.new_page()
    page.set_default_timeout(15000)
    report["fixtures"] = fixtures = create_fixtures(temporary)
    page.goto(base_url, wait_until="networkidle")
    expect(page.locator("#health")).to_contain_text("本地")
    with page.expect_file_chooser() as chooser:
        page.locator("#import-files").click()
    chooser.value.set_files([fixture["path"] for fixture in fixtures])
    expect(page.locator("#import-dialog")).to_be_visible()
    with page.expect_response(lambda response: response.request.method == "POST"
                              and urlsplit(response.url).path == "/api/documents/import") as imported_response:
        page.locator("#submit-import").click()
    response = imported_response.value
    require(response.ok, "通过文件选择器导入失败。")
    import_payload = response.request.post_data_json
    save_json(output / "import-request.json", import_payload)
    import_files = import_payload["files"]
    require(len(import_files) == len(fixtures), "真实导入请求未包含三份文件。")
    require({item["filename"] for item in import_files} == {item["filename"] for item in fixtures},
            "真实导入请求的文件名不符。")
    for fixture in fixtures:
        uploaded = next(item for item in import_files if item["filename"] == fixture["filename"])
        require(base64.b64decode(uploaded["content_base64"], validate=True) == Path(fixture["path"]).read_bytes(),
                f"导入请求改写了 {fixture['filename']} 的原始字节。")
    imported = response.json()["imported"]
    require(len(imported) == 3, "导入响应未返回三份文档。")
    expect(page.locator("#import-dialog")).not_to_be_visible()
    page.locator("#collection-filter").select_option("all")
    page.locator("#select-none").click()
    for item in imported:
        page.locator(f'#documents input[type="checkbox"][value="{item["id"]}"]').check()
    selected_entries = page.locator('#entries input[type="checkbox"]:checked')
    while selected_entries.count():
        selected_entries.first.uncheck()
        selected_entries = page.locator('#entries input[type="checkbox"]:checked')
    page.locator("#query").fill(QUERY)
    page.locator("#mode").select_option("local")
    page.locator("#retrieval-method").select_option("bm25")
    with page.expect_response(lambda response: response.request.method == "POST"
                              and urlsplit(response.url).path == "/api/search") as searched_response:
        page.locator("#search-button").click()
    response = searched_response.value
    require(response.ok, "实际本地检索请求失败。")
    payload = response.request.post_data_json
    require(set(payload["document_ids"]) == {item["id"] for item in imported}
            and len(payload["document_ids"]) == 3 and payload["entry_ids"] == []
            and payload["collection_ids"] is None and payload["mode"] == "local"
            and payload["retrieval_method"] == "bm25" and payload["query"] == QUERY,
            "检索请求未严格限定为三份导入资料和本地 BM25。")
    report["search_response"] = result = response.json()
    save_json(output / "search-response.json", result)
    require(result.get("research_id") and result.get("model_called") is False, "检索未保存真实本地研究记录。")
    citations = result["citations"]
    require(len(citations) == 3, "实际检索必须恰好返回三条原文证据。")
    expect(page.locator("#result")).to_be_visible()
    expect(page.locator("#citations .citation")).to_have_count(3)
    expected_fixtures = {fixture["filename"]: fixture for fixture in fixtures}
    require({item["document_id"] for item in citations} == {item["id"] for item in imported},
            "实际结果并非每份导入资料各一条。")
    for position, citation in enumerate(citations):
        fixture = expected_fixtures[citation["title"]]
        quote = citation["quote"]
        require(quote == fixture["quote"] and "\n" in quote and "  " in quote
                and any(ord(character) > 0xFFFF for character in quote),
                "实际摘录未完整保留中文、emoji、段内换行和双空格。")
        require(page.locator("#citations .citation").nth(position).locator("blockquote").first.text_content() == quote,
                f"页面结果 {position + 1} 与服务端原文不同。")
        source = request_json(base_url, f'/api/documents/{citation["document_id"]}/versions/{citation["version"]}', errors)
        require(source["body"] == fixture["body"].strip(), "导入后的历史版本正文与真实文件不同。")
        require("".join(list(source["body"])[citation["start"]:citation["end"]]) == quote,
                "检索位置未使用 Unicode 字符偏移准确指向原文。")
        require(hashlib.sha256(source["body"].encode("utf-8")).hexdigest() == citation["digest"],
                "引用摘要与实际来源版本不符。")
    record_path = f'/api/research/{result["research_id"]}'
    initial_record = request_json(base_url, record_path, errors)
    require(same_snapshot(initial_record["citations"], citations), "保存的研究快照改写了真实检索结果。")
    report["checks"].append("真实文件选择器逐字节导入三份资料，本地检索及页面原文与保存快照一致。")

    revisions = []
    for number in SELECTION:
        citation = citations[number - 1]
        updated = request_json(base_url, f'/api/documents/{citation["document_id"]}', errors, {
            "title": citation["title"], "body": f"# 已修订的目录\n\n旧版现场摘录已归档。资料代号：{citation['title']}。",
            "entry_ids": [], "expected_version": citation["version"],
        }, method="PUT")
        require(updated["version"] > citation["version"] and citation["quote"] not in updated["body"],
                "未能创建不包含旧摘录的真实后续文档版本。")
        revisions.append(updated)
    save_json(output / "revised-documents.json", revisions)
    record = request_json(base_url, record_path, errors)
    require(same_snapshot(record["citations"], citations), "文档更新后保存快照的原文或偏移发生变化。")
    save_json(output / "research-record.json", record)
    report["research_id"] = result["research_id"]
    report["citations"] = record["citations"]
    page.locator("#show-evidence").click()
    expect(page.locator("#excerpt-export-panel")).to_be_visible()
    expect(page.locator("#excerpt-export-download")).to_be_disabled()
    for number in (1, 3):
        page.locator(f'#citations input.excerpt-result-checkbox[data-result-number="{number}"]').check()
    expect(page.locator("#excerpt-result-order")).to_have_value("1,3")
    page.locator("#excerpt-result-order").fill("3,1")
    page.locator("#excerpt-apply-order").click()
    expect(page.locator("#excerpt-result-order")).to_have_value("3,1")
    for number in (1, 2, 3):
        require(page.locator(f'#citations input.excerpt-result-checkbox[data-result-number="{number}"]').is_checked()
                == (number in SELECTION), f"结果 {number} 的摘录选择状态错误。")
    page.screenshot(path=str(output / "selected-excerpts.png"), full_page=True)
    with page.expect_download() as downloaded:
        with page.expect_response(lambda response: response.request.method == "POST"
                                  and urlsplit(response.url).path == record_path + "/excerpts/export") as exported_response:
            page.locator("#excerpt-export-download").click()
    exported = exported_response.value
    require(exported.ok and exported.request.post_data_json == {"result_numbers": SELECTION},
            "新摘录按钮未向真实导出接口提交有序编号 3、1。")
    require("text/markdown" in exported.headers.get("content-type", "")
            and exported.headers.get("content-disposition", "").startswith("attachment;"),
            "摘录导出的内容类型或附件响应头不符。")
    download = downloaded.value
    require(download.suggested_filename == f'reading-excerpts-{result["research_id"]}.md', "浏览器下载文件名不符。")
    markdown_path = output / "downloaded-reading-excerpts.md"
    download.save_as(str(markdown_path))
    require(download.failure() is None and markdown_path.is_file(), "真实浏览器下载失败。")
    markdown = markdown_path.read_bytes().decode("utf-8")
    sources = validate_markdown(markdown, record, base_url, fixtures)
    require(len(searches) == 1, "导出过程重新执行了检索，而不是使用保存快照。")
    report["selection"] = SELECTION
    report["download"] = {"filename": download.suggested_filename, "path": str(markdown_path),
                          "request": exported.request.post_data_json, "headers": exported.headers}
    report["checks"].append("真实点击新按钮下载 Markdown，逐字符保留结果 3、1 的原文、来源与顺序，排除结果 2 及上下文。")

    for source_link in sources:
        citation = source_link["citation"]
        source = request_json(base_url, f'/api/documents/{citation["document_id"]}/versions/{citation["version"]}', errors)
        require(source["version"] == citation["version"] and source["title"] == citation["title"]
                and source["digest"] == citation["digest"]
                and "".join(list(source["body"])[citation["start"]:citation["end"]]) == citation["quote"],
                "回源链接的历史版本与原文字符范围不符。")
        source_link["source_version"] = source
        reader = context.new_page()
        reader.goto(source_link["url"], wait_until="networkidle")
        expect(reader.locator("#reading-dialog")).to_be_visible()
        expect(reader.locator("#reading-title")).to_have_text(citation["title"])
        expect(reader.locator("#reading-status")).to_have_text("已定位到摘录原文。")
        expect(reader.locator("#reading-body mark")).to_have_count(1)
        require(reader.locator("#reading-body mark").text_content() == citation["quote"],
                "真实浏览器回源高亮未逐字符对应旧版摘录。")
        reader.screenshot(path=str(output / f'source-result-{source_link["result_number"]}.png'), full_page=True)
        reader.close()
    save_json(output / "sources.json", sources)
    report["checks"].append("两条导出链接均由浏览器打开指定历史版本，并按 Unicode 偏移准确高亮；当前版本已不含旧摘录。")

    expect(page.locator("#history-list .history-item")).to_have_count(1)
    with page.expect_response(lambda response: response.request.method == "GET"
                              and urlsplit(response.url).path == record_path):
        page.locator("#history-list .history-item").click()
    expect(page.locator("#result-title")).to_have_text("研究记录")
    expect(page.locator("#excerpt-result-order")).to_have_value("")
    expect(page.locator("#excerpt-export-download")).to_be_disabled()
    expect(page.locator("#citations input.excerpt-result-checkbox:checked")).to_have_count(0)
    page.screenshot(path=str(output / "reopened-record-cleared-selection.png"), full_page=True)
    require(len(searches) == 1, "打开保存记录或来源链接时发生了额外检索。")
    require(same_snapshot(request_json(base_url, record_path, errors)["citations"], citations),
            "导出或回源流程改写了原始研究快照。")
    report["checks"].append("从研究记录入口重新打开保存快照后清空摘录选择；全流程仅发生一次真实检索。")
    page.wait_for_load_state("networkidle")
    require(not errors, "浏览器控制台、页面脚本或服务端出现错误，请检查 report.json。")


def main():
    parser = argparse.ArgumentParser(description="真实浏览器验收阅读摘录下载、顺序及历史版本回源")
    parser.add_argument("--output-dir", type=Path, help="持久保留日志、截图、真实下载文件及验收报告的目录")
    arguments = parser.parse_args()
    temporary_root = Path(os.environ.get("TMPDIR", tempfile.gettempdir())).expanduser().resolve()
    temporary_root.mkdir(parents=True, exist_ok=True)
    output = (arguments.output_dir or Path(os.environ.get(
        "READING_EXCERPTS_OUTPUT", str(temporary_root / "reading-excerpts-evidence")))).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    report = {"passed": False, "checks": [], "errors": [], "search_requests": [], "output_dir": str(output)}
    process = None
    browser = None
    context = None
    with tempfile.TemporaryDirectory(prefix="reading-excerpts-smoke-", dir=temporary_root) as directory:
        with (output / "uvicorn.log").open("w", encoding="utf-8") as logs:
            try:
                from playwright.sync_api import sync_playwright

                report["playwright_version"] = version("playwright")
                report["base_url"] = base_url = f"http://127.0.0.1:{available_port()}"
                process = start_app(Path(directory), urlsplit(base_url).port, logs)
                await_health(process, base_url, report["errors"])
                with sync_playwright() as playwright:
                    try:
                        executable = browser_executable(playwright.chromium)
                        report["chromium_executable"] = str(executable)
                        browser = playwright.chromium.launch(executable_path=str(executable), headless=True,
                                                             args=["--no-sandbox"])
                        context = browser.new_context(accept_downloads=True, viewport={"width": 1440, "height": 1000})
                        exercise_browser(context, base_url, Path(directory), output, report)
                    except Exception:
                        if context and context.pages:
                            try:
                                context.pages[0].screenshot(path=str(output / "failure.png"), full_page=True)
                            except Exception as error:
                                report["errors"].append(f"失败现场截图未能保存：{error}")
                        raise
                    finally:
                        if browser:
                            browser.close()
                require(not report["errors"], "验收期间出现浏览器或服务端错误。")
                require(process.poll() is None, "验收完成前应用已意外退出。")
                report["passed"] = True
            except Exception as error:
                report["errors"].append(f"验收失败：{error}")
                report["traceback"] = traceback.format_exc()
            finally:
                if process:
                    if process.poll() is None:
                        process.terminate()
                        try:
                            process.wait(timeout=10)
                        except subprocess.TimeoutExpired:
                            process.kill()
                            process.wait(timeout=10)
                    report["server_exit_code"] = process.returncode
                logs.flush()
                report["artifacts"] = sorted(str(path) for path in output.iterdir() if path.is_file())
                report["artifacts"].append(str(output / "report.json"))
                save_json(output / "report.json", report)
    print(f"阅读摘录浏览器冒烟验收{'通过' if report['passed'] else '失败'}；证据目录：{output}")
    if not report["passed"]:
        for error in report["errors"]:
            print(error, file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
