#!/usr/bin/env python3
"""通过真实 HTTP 和可选 Chromium 验证只读 Markdown 笔记链接导航。"""
from __future__ import annotations

import argparse
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory, gettempdir
import time
import zipfile

import httpx

ROOT = Path(__file__).resolve().parents[1]
HOME = "中文知识库/首页.md"
METHOD = "中文知识库/方法/检索方法.md"
PROJECT = "中文知识库/项目/周末项目.md"
ISOLATED = "中文知识库/孤立笔记.md"
MISSING = "中文知识库/资料/待补资料.md"
FIXTURES = {
    HOME: """# 我的学习知识库

## 阅读顺序

先看[检索方法的原文核对步骤](方法/检索方法.md#核对原文)，再实践[周末项目](项目/周末项目.md)。

这些链接让我在方法与项目之间来回核对，而不是只依赖记忆。
""",
    METHOD: """# 检索方法

## 核对原文

读到结论时，先确认来源文件，再阅读引用附近的上下文。

本方法应用在[周末项目的验收清单](../项目/周末项目.md#验收清单)中。

完成后回到[首页的阅读顺序](../首页.md#阅读顺序)，选择下一篇笔记。
""",
    PROJECT: """# 周末项目

## 验收清单

先按[检索方法](../方法/检索方法.md#核对原文)核对每条证据，再记录项目结果。

结束后回到[首页](../首页.md#阅读顺序)继续阅读。

下面两条故意保留问题，用于体验断链提示：

- [待补资料](../资料/待补资料.md)：目标文件还没有加入知识库。
- [待补章节](../方法/检索方法.md#待补章节)：文件存在，但没有这个标题锚点。
""",
    ISOLATED: """# 孤立笔记

这是一份尚未与其他笔记建立链接的独立想法。

它既没有出链，也没有其他笔记引用它；这是正常状态，不是导入失败。
""",
}
COUNTS = {HOME: (2, 2), METHOD: (2, 3), PROJECT: (4, 2), ISOLATED: (0, 0)}
LINKS = [
    (HOME, "检索方法的原文核对步骤", "方法/检索方法.md#核对原文", METHOD, "核对原文", "resolved"),
    (HOME, "周末项目", "项目/周末项目.md", PROJECT, None, "resolved"),
    (METHOD, "周末项目的验收清单", "../项目/周末项目.md#验收清单", PROJECT, "验收清单", "resolved"),
    (METHOD, "首页的阅读顺序", "../首页.md#阅读顺序", HOME, "阅读顺序", "resolved"),
    (PROJECT, "检索方法", "../方法/检索方法.md#核对原文", METHOD, "核对原文", "resolved"),
    (PROJECT, "首页", "../首页.md#阅读顺序", HOME, "阅读顺序", "resolved"),
    (PROJECT, "待补资料", "../资料/待补资料.md", MISSING, None, "missing"),
    (PROJECT, "待补章节", "../方法/检索方法.md#待补章节", METHOD, None, "missing_heading"),
]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def snapshot_sources(directory: Path) -> dict:
    return {
        path.relative_to(directory).as_posix(): {
            "bytes": path.read_bytes(), "size": path.stat().st_size,
            "mtime_ns": path.stat().st_mtime_ns,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        }
        for path in sorted(directory.rglob("*")) if path.is_file()
    }


@contextmanager
def running_server(directory: Path, log_path: Path):
    with socket.socket() as reservation:
        reservation.bind(("127.0.0.1", 0))
        port = reservation.getsockname()[1]
    environment = {**os.environ, "KNOWLEDGE_DB": str(directory / "knowledge.sqlite3"),
                   "PYTHONDONTWRITEBYTECODE": "1"}
    failures = []

    def check_response(response: httpx.Response) -> None:
        if response.status_code >= 500:
            failures.append(f"HTTP {response.status_code} {response.request.url}")

    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
             "--port", str(port), "--log-level", "warning"],
            cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=20, trust_env=False,
                              event_hooks={"response": [check_response]}) as client:
                deadline = time.monotonic() + 60
                while True:
                    require(process.poll() is None, f"服务提前退出，请检查 {log_path}")
                    try:
                        response = client.get("/api/health")
                        if response.status_code == 200 and response.json()["status"] == "ok":
                            break
                    except httpx.TransportError:
                        pass
                    require(time.monotonic() < deadline, f"服务健康检查超时，请检查 {log_path}")
                    time.sleep(0.1)
                yield client, failures
                require(not failures, f"服务出现 HTTP 5xx：{failures}")
        finally:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)


def get_json(client: httpx.Client, path: str):
    response = client.get(path)
    response.raise_for_status()
    return response.json()


def expected_occurrence(specification: tuple, documents: dict) -> dict:
    source_path, text, href, target_path, heading, status = specification
    source = documents[source_path]
    target = documents.get(target_path)
    body = FIXTURES[source_path].strip()
    token = f"[{text}]({href})"
    start = body.index(token)
    context_start = body.rfind("\n\n", 0, start) + 2
    context_end = body.find("\n\n", start)
    if context_end < 0:
        context_end = len(body)
    target_start = FIXTURES[target_path].strip().index(f"## {heading}") if heading else None
    target_quote = f"## {heading}" if heading else None
    return {
        "text": text, "href": href, "fragment": href.partition("#")[2],
        "start": start, "end": start + len(token),
        "paragraph_id": f"p{body[:start].count(chr(10) * 2) + 1:04d}",
        "context": body[context_start:context_end],
        "context_start": context_start, "context_end": context_end,
        "source_document_id": source["id"], "source_title": source["title"],
        "source_path": source_path, "source_version": 1, "source_digest": source["digest"],
        "target_document_id": target["id"] if target else None,
        "target_title": target["title"] if target else None,
        "target_source_path": target_path,
        "target_version": 1 if target else None,
        "target_digest": target["digest"] if target else None,
        "target_start": target_start,
        "target_end": target_start + len(target_quote) if heading else None,
        "target_quote": target_quote, "target_heading": heading,
        "target_candidates": [{"id": target["id"], "title": target["title"],
                               "collection_id": target["collection_id"],
                               "source_path": target_path}] if target else [],
        "status": status, "resolved": target is not None,
    }


def run_http_smoke(client: httpx.Client, archive: Path) -> dict:
    response = client.get("/")
    response.raise_for_status()
    require('id="reading-note-links"' in response.text, "首页缺少笔记链接导航")
    imported = client.post("/api/documents/import", json={"files": [{
        "filename": archive.name,
        "content_base64": base64.b64encode(archive.read_bytes()).decode("ascii"),
    }]})
    require(imported.status_code == 201, f"ZIP 导入失败：{imported.status_code} {imported.text}")
    result = imported.json()
    require(result["count"] == 4 and len(result["imported"]) == 4, "没有导入全部四篇中文笔记")
    require({item["source_path"] for item in result["imported"]} == set(FIXTURES),
            "ZIP 导入没有保留完整中文相对目录")
    before = get_json(client, "/api/documents")
    imported_ids = {item["id"] for item in result["imported"]}
    documents = {item["source_path"]: item for item in before if item["id"] in imported_ids}
    for source_path, document in documents.items():
        body = FIXTURES[source_path].strip()
        require(document["body"] == body and document["title"] == Path(source_path).name,
                f"导入正文或标题发生变化：{source_path}")
        require(document["version"] == 1 and document["digest"] == hashlib.sha256(body.encode()).hexdigest(),
                f"导入版本或摘要错误：{source_path}")
    occurrences = [expected_occurrence(specification, documents) for specification in LINKS]
    graphs = {}
    for source_path, document in documents.items():
        actual = get_json(client, f"/api/documents/{document['id']}/links")
        outgoing = [link for link in occurrences if link["source_path"] == source_path]
        incoming = [link for link in occurrences if link["target_document_id"] == document["id"]]
        require((len(actual["outgoing"]), len(actual["incoming"])) == COUNTS[source_path],
                f"入链/出链数量错误：{source_path}")
        require(actual["document_id"] == document["id"] and actual["title"] == document["title"]
                and actual["source_path"] == source_path
                and actual["collection_id"] == document["collection_id"], f"链接来源元数据错误：{source_path}")
        require(actual["outgoing"] == outgoing,
                f"出链状态、上下文、锚点或原文坐标错误：{source_path}\n{json.dumps(actual, ensure_ascii=False)}")
        order = lambda item: (item["source_document_id"], item["start"], item["end"])
        require(sorted(actual["incoming"], key=order) == sorted(incoming, key=order),
                f"入链没有精确保留来源原文及元数据：{source_path}")
        graphs[source_path] = actual
    require(get_json(client, "/api/documents") == before, "只读链接导航修改了已导入资料")
    return {"passed": True, "transport": "real HTTP / Uvicorn", "imported": 4,
            "outgoing": 8, "resolved": 6, "missing": 1, "missing_heading": 1,
            "documents_unchanged": True, "http_5xx": [], "graphs": graphs}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="复用本机 Playwright Core 和 Chromium 验证真实 UI")
    default_output = Path(os.environ.get("TMPDIR") or gettempdir()) / "note-link-navigation-evidence"
    parser.add_argument("--output-dir", type=Path, default=default_output,
                        help="JSON 报告、服务日志和可选浏览器截图的保存目录（默认位于 TMPDIR）")
    arguments = parser.parse_args()
    output = arguments.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="note-link-navigation-") as temporary:
        directory = Path(temporary)
        sources = directory / "sources"
        for source_path, body in FIXTURES.items():
            source = sources / source_path
            source.parent.mkdir(parents=True, exist_ok=True)
            source.write_bytes(body.encode("utf-8"))
        original = snapshot_sources(sources)
        archive = directory / "中文知识库.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            for source_path in FIXTURES:
                bundle.write(sources / source_path, source_path)
        manifest = output / "fixtures.json"
        write_json(manifest, {"documents": [{"source_path": source_path, "body": body.strip(),
                                             "outgoing": COUNTS[source_path][0],
                                             "incoming": COUNTS[source_path][1]}
                                            for source_path, body in FIXTURES.items()]})
        with running_server(directory, output / "http-server.log") as (client, failures):
            report = run_http_smoke(client, archive)
            report["http_5xx"] = failures
        require(snapshot_sources(sources) == original, "HTTP 导航改写、移动或重命名了原始 Markdown 文件")
        report["source_files_unchanged"] = True
        report["source_files"] = {path: {key: value for key, value in details.items() if key != "bytes"}
                                  for path, details in original.items()}
        write_json(output / "http-report.json", report)
        if arguments.browser:
            browser_directory = directory / "browser"
            browser_directory.mkdir()
            with running_server(browser_directory, output / "browser-server.log") as (client, _):
                subprocess.run(["node", str(ROOT / "scripts/smoke-note-link-navigation-browser.cjs"),
                                str(client.base_url), str(archive), str(manifest), str(output)],
                               cwd=ROOT, check=True, timeout=180)
            require(snapshot_sources(sources) == original, "浏览器导航改写、移动或重命名了原始 Markdown 文件")
            browser_report_path = output / "browser-report.json"
            browser_report = json.loads(browser_report_path.read_text(encoding="utf-8"))
            browser_report["source_files_unchanged"] = True
            write_json(browser_report_path, browser_report)
    print("笔记链接导航冒烟通过：真实 HTTP 导入四篇中文 Markdown，验证 8 条出链、双向原文定位、"
          "标题锚点、孤立笔记、缺失文件/标题、资料和原文件不变、零 HTTP 5xx。")
    if arguments.browser:
        print("Chromium UI 冒烟通过：零 console error、零 pageerror、零 HTTP 5xx。")
    print(f"验证报告：{output}")


if __name__ == "__main__":
    main()
