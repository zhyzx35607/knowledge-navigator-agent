#!/usr/bin/env python3
"""通过独立应用进程验证本地资料导入与离线阅读包下载。"""
from __future__ import annotations

import base64
import html
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
SOURCE_URL = "https://example.org/topic-pack-source"
BODY_MARKER = "WindowsTopicPackBody2026"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request(url: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        return error.code, error.headers, error.read()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def wait_for_app(process: subprocess.Popen, base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        if process.poll() is not None:
            details = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
            raise RuntimeError(f"本地应用提前退出，启动日志：{details}")
        try:
            status, _, body = request(f"{base_url}/api/health")
            if status == 200 and json.loads(body).get("status") == "ok":
                return
        except (OSError, ValueError, urllib.error.URLError):
            pass
        time.sleep(0.2)
    raise RuntimeError("等待本地应用启动超时")


def stop_app(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def run_flow(base_url: str, temporary: Path) -> tuple[int, int]:
    fixture = temporary / "主题资料.md"
    fixture.write_text(
        "# 本地主题资料\n\n"
        f"这是隔离复验正文：{BODY_MARKER}。\n\n"
        f"来源：[来源]({SOURCE_URL})\n",
        encoding="utf-8",
    )
    home_status, _, home = request(base_url)
    require(home_status == 200 and b"\xe4\xb8\xaa\xe4\xba\xba\xe7\x9f\xa5\xe8\xaf\x86\xe5\xaf\xbc\xe8\x88\xaa" in home
            and b'id="download-offline-pack"' in home,
            "应用首页未能通过真实 HTTP 入口打开")
    print(f"真实入口响应：GET / -> HTTP {home_status}（知识导航页已打开）")

    imported_status, _, imported_body = request(
        f"{base_url}/api/documents/import",
        "POST",
        {"files": [{
            "filename": fixture.name,
            "content_base64": base64.b64encode(fixture.read_bytes()).decode("ascii"),
        }]},
    )
    require(imported_status == 201,
            f"本地资料导入失败：HTTP {imported_status} {imported_body[:240].decode('utf-8', 'replace')}")
    document_ids = [item["id"] for item in json.loads(imported_body)["imported"]]
    require(len(document_ids) == 1, "应用没有返回唯一的本地资料记录")
    print(f"真实入口响应：POST /api/documents/import -> HTTP {imported_status}（已导入 1 篇临时资料）")

    pack_status, headers, pack_body = request(
        f"{base_url}/api/offline-reading-pack",
        "POST",
        {"document_ids": document_ids},
    )
    require(pack_status == 200, f"阅读包下载失败：HTTP {pack_status}")
    require(headers.get_content_type() == "application/zip", "下载入口未返回 ZIP 阅读包")
    print(f"真实入口响应：POST /api/offline-reading-pack -> HTTP {pack_status}（application/zip）")
    archive_path = temporary / "offline-reading-pack.zip"
    archive_path.write_bytes(pack_body)
    unpacked = temporary / "unpacked"
    unpacked.mkdir()
    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        require(all(not PurePosixPath(name).is_absolute() and ".." not in PurePosixPath(name).parts
                    for name in names), "阅读包包含越界路径")
        archive.extractall(unpacked)

    index_path = unpacked / "index.html"
    require(index_path.is_file(), "阅读包缺少 index.html")
    index = index_path.read_text(encoding="utf-8")
    match = re.search(r'<script id="offline-pack-data" type="application/json">(.*?)</script>',
                      index, flags=re.DOTALL)
    require(match is not None, "离线阅读器没有嵌入资料数据")
    documents = json.loads(match.group(1))["documents"]
    require(len(documents) == 1 and documents[0]["id"] == document_ids[0],
            "阅读包中的资料记录与导入结果不一致")
    document = documents[0]
    body_text = html.unescape(re.sub(r"<[^>]+>", " ", document["body_html"]))
    require(BODY_MARKER in body_text, "阅读包正文缺少隔离资料内容")
    require(document["source_url"] == SOURCE_URL and SOURCE_URL in document["body_html"],
            "阅读包没有保留资料的明确来源链接")
    require((unpacked / "assets" / "reader.js").is_file(), "阅读包缺少离线阅读器脚本")
    print("生成结果核对通过：ZIP 内含隔离资料正文、来源链接和离线阅读器脚本。")
    return len(pack_body), len(names)


def main() -> None:
    with TemporaryDirectory(prefix="topic-pack-recovery-") as directory:
        temporary = Path(directory)
        port = free_port()
        base_url = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment["KNOWLEDGE_DB"] = str(temporary / "knowledge.sqlite3")
        log_path = temporary / "application.log"
        with log_path.open("wb") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "navigator.main:app",
                 "--host", "127.0.0.1", "--port", str(port)],
                cwd=ROOT,
                env=environment,
                stdout=log,
                stderr=subprocess.STDOUT,
            )
        try:
            wait_for_app(process, base_url, log_path)
            archive_bytes, entry_count = run_flow(base_url, temporary)
        finally:
            stop_app(process)
    print(f"主题资料包真实入口冒烟通过：HTTP 导入并下载 ZIP（{archive_bytes} 字节、{entry_count} 个文件）；正文与来源已核对。")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"主题资料包冒烟失败：{error}", file=sys.stderr)
        raise SystemExit(1) from error
