#!/usr/bin/env python3
"""通过隔离的本地 HTTP 服务核验中文资料导航和原文定位。"""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
QUERY = "来源定位"
SOURCES = {
    "导航演练入口.md": "# 导航演练入口\n\n从入口资料查找另一份资料中的指定原文。",
    "平台导航恢复演练.md": (
        "# 平台导航恢复演练\n\n"
        "在中文资料中完成来源定位，并核对目标版本的实际正文。\n\n恢复完成。"
    ),
}


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def request(base: str, path: str, payload: dict | None = None, *, timeout: float = 5):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    try:
        response = urlopen(Request(base + path, data=body, headers=headers), timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read().decode("utf-8")
        content_type = response.headers.get("Content-Type", "")
        if "application/json" in content_type and raw:
            return response.status, json.loads(raw), content_type
        return response.status, raw, content_type


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def startup_failure(process: subprocess.Popen[bytes], log_handle, log_path: Path, message: str):
    stop_process(process)
    log_handle.flush()
    log_handle.close()
    log = log_path.read_text(encoding="utf-8", errors="replace").strip()
    if log:
        message += f"\nUvicorn 日志：\n{log[-4000:]}"
    raise RuntimeError(message)


def run_smoke() -> dict:
    with TemporaryDirectory(prefix="platform-navigation-recovery-") as temporary:
        temporary_path = Path(temporary)
        database = temporary_path / "knowledge.sqlite3"
        source_paths = {}
        for filename, body in SOURCES.items():
            source_path = temporary_path / filename
            source_path.write_text(body, encoding="utf-8")
            source_paths[filename] = source_path
        port = free_port()
        environment = os.environ.copy()
        environment["KNOWLEDGE_DB"] = str(database)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        log_path = Path(temporary) / "uvicorn.log"
        log_handle = log_path.open("w", encoding="utf-8")
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
             "--port", str(port), "--no-access-log"],
            cwd=ROOT,
            env=environment,
            stdout=log_handle,
            stderr=subprocess.STDOUT,
        )
        base = f"http://127.0.0.1:{port}"
        try:
            deadline = time.monotonic() + 60
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    startup_failure(process, log_handle, log_path, "Uvicorn 在服务就绪前退出")
                try:
                    status, health, _ = request(base, "/api/health", timeout=1)
                    if status == 200 and health.get("status") == "ok":
                        break
                except (URLError, TimeoutError, ConnectionError):
                    time.sleep(0.2)
            else:
                startup_failure(process, log_handle, log_path, "等待本地 Uvicorn 服务就绪超时（60 秒）")

            status, page, content_type = request(base, "/")
            require(status == 200 and 'id="reading-body"' in page and "text/html" in content_type,
                    "首页没有提供阅读器页面结构")

            imported_documents = {}
            for filename, source_path in source_paths.items():
                status, imported, _ = request(base, "/api/documents/import", {
                    "files": [{
                        "filename": filename,
                        "content_base64": base64.b64encode(source_path.read_bytes()).decode("ascii"),
                    }],
                })
                require(status == 201 and imported.get("count") == 1
                        and len(imported.get("imported", [])) == 1,
                        f"中文资料导入失败（{filename}）：HTTP {status} {imported!r}")
                imported_documents[filename] = imported["imported"][0]

            origin = imported_documents["导航演练入口.md"]
            source = imported_documents["平台导航恢复演练.md"]

            status, documents, _ = request(base, "/api/documents")
            listed = {item.get("id"): item for item in documents}
            require(status == 200 and all(
                listed.get(document["id"], {}).get("title") == filename
                for filename, document in imported_documents.items()
            ), "资料列表没有保留中文文件名")

            status, result, _ = request(base, "/api/cross-source-lookup", {
                "query": QUERY,
                "current_document_id": origin["id"],
            })
            require(status == 200, f"跨资料导航失败：HTTP {status} {result!r}")
            matches = result.get("exact_matches")
            source_matches = [
                match for match in matches or [] if match.get("document_id") == source["id"]
            ]
            require(source_matches, "导航结果没有命中中文标题资料")
            match = source_matches[0]
            start, end = match.get("start"), match.get("end")

            status, version, _ = request(
                base,
                f"/api/documents/{source['id']}/versions/{match.get('version')}",
            )
            body = version.get("body", "") if isinstance(version, dict) else ""
            require(status == 200 and version.get("title") == "平台导航恢复演练.md"
                    and body[start:end] == QUERY and match.get("quote") == QUERY,
                    "导航命中的 Unicode 字符偏移没有指向来源版本中的实际原文")

            source_url = urlparse(match.get("source_url", ""))
            reader_query = parse_qs(source_url.query)
            require(source_url.path == "/" and reader_query.get("document_id") == [source["id"]]
                    and reader_query.get("read") == ["1"]
                    and reader_query.get("version") == [str(match.get("version"))]
                    and reader_query.get("start") == [str(start)]
                    and reader_query.get("end") == [str(end)],
                    "来源链接没有携带阅读器、版本和精确原文位置")
            status, linked_page, content_type = request(base, match["source_url"])
            require(status == 200 and 'id="reading-body"' in linked_page
                    and "text/html" in content_type,
                    "阅读器深链接没有返回阅读器页面")

            return {
                "title": source["title"],
                "document_id": source["id"],
                "version": match.get("version"),
                "quote": body[start:end],
            }
        finally:
            stop_process(process)
            log_handle.close()


if __name__ == "__main__":
    outcome = run_smoke()
    print(
        f"平台导航 HTTP 冒烟通过：中文资料《{outcome['title']}》已导入；"
        f"命中版本={outcome['version']}，原文={outcome['quote']}，"
        "来源阅读器深链接可访问。"
    )
