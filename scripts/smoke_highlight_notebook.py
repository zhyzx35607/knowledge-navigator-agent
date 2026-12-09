#!/usr/bin/env python3
"""启动隔离应用，验证两份来源的主题摘录、阅读进度和 Markdown 导出。"""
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
from urllib.parse import parse_qs, urljoin, urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    {
        "filename": "社区树荫步行记录.md",
        "quote": "比较树荫时，测量时段、路线和天气必须一起记录。",
        "note": "固定观测条件后，跨季节比较才有意义。",
    },
    {
        "filename": "街区树木养护交接.md",
        "quote": "先写下核查步骤，再记录是否补水，可以减少重复处理。",
        "note": "养护建议应能追溯到现场检查，而不是只凭叶片印象。",
    },
)


class ChineseHelpFormatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        return super().add_usage(usage, actions, groups, prefix="用法：")

    def start_section(self, heading):
        if heading in {"options", "optional arguments"}:
            heading = "选项"
        super().start_section(heading)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def start_application(temporary_directory: Path, port: int) -> tuple[subprocess.Popen, object, str]:
    database = temporary_directory / "highlight-notebook.sqlite3"
    log_path = temporary_directory / "uvicorn.log"
    log = log_path.open("w", encoding="utf-8")
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(database)
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT), environment.get("PYTHONPATH", "")])
    )
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "navigator.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    return process, log, f"http://127.0.0.1:{port}"


def wait_for_application(process: subprocess.Popen, base_url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    with httpx.Client(base_url=base_url, timeout=1) as client:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Uvicorn 在启动完成前退出。")
            try:
                response = client.get("/api/health")
                if response.is_success:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.2)
    raise RuntimeError(f"应用在 {timeout:g} 秒内未就绪：{base_url}")


def stop_application(process: subprocess.Popen, log) -> str:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
    log.close()
    return_code = process.returncode
    return f"应用退出状态：{return_code}。" if return_code not in {0, -15} else ""


def save_reading_progress(client: httpx.Client, document_id: str) -> dict:
    before = client.get(f"/api/reading-progress/{document_id}")
    before.raise_for_status()
    initial = before.json()
    require(initial["paragraph_count"] >= 2, "示例来源段落不足，无法验证阅读位置。")
    saved = client.patch(
        f"/api/reading-progress/{document_id}",
        json={
            "current_paragraph_id": "p0002",
            "read_paragraph_ids": ["p0001"],
        },
    )
    saved.raise_for_status()
    progress = saved.json()
    require(progress["current_paragraph_id"] == "p0002", "阅读位置未保存。")
    require(progress["read_paragraph_ids"] == ["p0001"], "已读段落未保存。")
    return progress


def check_notebook(client: httpx.Client, notebook_id: str, documents: dict[str, dict],
                   progress_before: dict[str, dict]) -> str:
    detail_response = client.get(f"/api/highlight-notebooks/{notebook_id}")
    detail_response.raise_for_status()
    excerpts = detail_response.json()["excerpts"]
    require(len(excerpts) == 2, "重新读取主题笔记后没有保留两条摘录。")
    expected_order = [SOURCES[1]["filename"], SOURCES[0]["filename"]]
    require([item["source_title"] for item in excerpts] == expected_order,
            "主题笔记没有按保存顺序排列。")

    for excerpt in excerpts:
        source = next(item for item in SOURCES if item["filename"] == excerpt["source_title"])
        require(excerpt["quote"] == source["quote"], f"{source['filename']} 的摘录内容不匹配。")
        require(excerpt["note"] == source["note"], f"{source['filename']} 的批注未持久化。")
        require(excerpt["source_document_id"] == documents[source["filename"]]["id"],
                f"{source['filename']} 的来源文档不匹配。")

        source_url = excerpt["source_url"]
        parsed = urlsplit(urljoin(str(client.base_url), source_url))
        query = parse_qs(parsed.query)
        require(query.get("document_id") == [excerpt["source_document_id"]],
                f"{source['filename']} 的回源链接缺少文档定位。")
        require(query.get("version") == [str(excerpt["version"])]
                and query.get("start") == [str(excerpt["start"])]
                and query.get("end") == [str(excerpt["end"])],
                f"{source['filename']} 的回源链接缺少精确摘录位置。")
        returned = client.get(source_url)
        returned.raise_for_status()
        require('id="reading-dialog"' in returned.text,
                f"{source['filename']} 的链接没有打开来源阅读器。")

        version = client.get(
            f"/api/documents/{excerpt['source_document_id']}/versions/{excerpt['version']}"
        )
        version.raise_for_status()
        body = version.json()["body"]
        require(body[excerpt["start"]:excerpt["end"]] == excerpt["quote"],
                f"{source['filename']} 的摘录位置没有指向原文。")

        after = client.get(f"/api/reading-progress/{excerpt['source_document_id']}")
        after.raise_for_status()
        current = after.json()
        for field in ("current_paragraph_id", "read_paragraph_ids", "progress_percent", "paragraph_count"):
            require(current[field] == progress_before[source["filename"]][field],
                    f"保存主题笔记后，{source['filename']} 的阅读进度字段 {field} 发生变化。")

    export = client.get(f"/api/highlight-notebooks/{notebook_id}/export.md")
    export.raise_for_status()
    markdown = export.text
    require(export.headers.get("content-type", "").startswith("text/markdown"),
            "主题笔记导出没有返回 Markdown 文件。")
    require(markdown.find(expected_order[0]) < markdown.find(expected_order[1]),
            "Markdown 中来源顺序与主题笔记排序不一致。")
    for excerpt in excerpts:
        require(excerpt["quote"] in markdown and excerpt["note"] in markdown,
                f"Markdown 缺少 {excerpt['source_title']} 的摘录或批注。")
        require(excerpt["source_url"] in markdown,
                f"Markdown 缺少 {excerpt['source_title']} 的来源定位链接。")
    return markdown


def run(args: argparse.Namespace) -> None:
    temporary_root = ROOT / ".tmp"
    temporary_root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="highlight-notebook-", dir=temporary_root) as directory:
        temporary_directory = Path(directory)
        port = free_port()
        process, log, base_url = start_application(temporary_directory, port)
        run_error = None
        try:
            wait_for_application(process, base_url, args.startup_timeout)
            with httpx.Client(base_url=base_url, timeout=20) as client:
                homepage = client.get("/")
                homepage.raise_for_status()
                require('id="reading-dialog"' in homepage.text,
                        "运行中的应用没有提供来源阅读器。")

                files = []
                for source in SOURCES:
                    path = ROOT / "examples" / "highlight_notebook" / source["filename"]
                    content = path.read_bytes()
                    require(source["quote"].encode("utf-8") in content,
                            f"{source['filename']} 中找不到冒烟摘录原文。")
                    files.append({
                        "filename": source["filename"],
                        "content_base64": base64.b64encode(content).decode("ascii"),
                    })
                imported_response = client.post("/api/documents/import", json={"files": files})
                imported_response.raise_for_status()
                imported = imported_response.json()["imported"]
                catalog_response = client.get("/api/documents")
                catalog_response.raise_for_status()
                catalog = {item["id"]: item for item in catalog_response.json()}
                documents = {
                    item["title"]: catalog[item["id"]]
                    for item in imported
                    if item["id"] in catalog
                }
                require(set(documents) == {source["filename"] for source in SOURCES},
                        "两份原创资料没有全部导入。")

                progress_before = {
                    source["filename"]: save_reading_progress(client, documents[source["filename"]]["id"])
                    for source in SOURCES
                }
                notebook_response = client.post(
                    "/api/highlight-notebooks", json={"name": "把观察变成可复核的维护决定"}
                )
                notebook_response.raise_for_status()
                notebook_id = notebook_response.json()["id"]
                saved_excerpts = []
                for source in SOURCES:
                    document = documents[source["filename"]]
                    body = document["body"]
                    start = body.index(source["quote"])
                    response = client.post(
                        f"/api/highlight-notebooks/{notebook_id}/excerpts",
                        json={
                            "document_id": document["id"],
                            "version": document["version"],
                            "start": start,
                            "end": start + len(source["quote"]),
                            "quote": source["quote"],
                            "citation_id": None,
                            "note": "待补充个人理解。",
                        },
                    )
                    response.raise_for_status()
                    saved_excerpts.append(response.json()["excerpt"])

                for excerpt, source in zip(saved_excerpts, SOURCES, strict=True):
                    updated = client.patch(
                        f"/api/highlight-notebooks/{notebook_id}/excerpts/{excerpt['id']}",
                        json={
                            "note": source["note"],
                            "position": 1 if source is SOURCES[0] else 0,
                        },
                    )
                    updated.raise_for_status()

                markdown = check_notebook(client, notebook_id, documents, progress_before)
                if args.output:
                    output = args.output if args.output.is_absolute() else ROOT / args.output
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text(markdown, encoding="utf-8")
                    print(f"Markdown 已保存到 {output}")
            print("主题笔记真实应用冒烟通过：两份来源、摘录与批注持久化、阅读进度保留、回源定位、排序和 Markdown 导出均已核对。")
        except Exception as error:
            run_error = error
            log.flush()
            details = Path(log.name).read_text(encoding="utf-8", errors="replace")
            if details.strip():
                raise RuntimeError(f"{error}\nUvicorn 日志：\n{details}") from error
            raise
        finally:
            shutdown = stop_application(process, log)
            if shutdown and run_error is None:
                raise RuntimeError(shutdown)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=ChineseHelpFormatter, add_help=False,
    )
    parser.add_argument("-h", "--help", action="help", help="显示帮助信息并退出")
    parser.add_argument(
        "--startup-timeout", type=float, default=90,
        metavar="秒", help="等待隔离应用就绪的最长时间（默认 90 秒）",
    )
    parser.add_argument(
        "--output", type=Path, metavar="文件", default=None,
        help="可选，将验证通过的 Markdown 另存到指定位置",
    )
    args = parser.parse_args()
    run(args)


if __name__ == "__main__":
    main()
