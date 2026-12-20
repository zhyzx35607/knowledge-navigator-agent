#!/usr/bin/env python3
"""通过本地 HTTP 服务回放真实示例资料并核验出处定位。"""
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
from urllib.parse import parse_qs, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "cross_source_lookup"
QUERY = "证据链"
SOURCES = (
    ("软件变更与测试记录.md", ["studio"]),
    ("湿地样点与数据复核.md", ["journal"]),
)


def configure_output_encoding() -> None:
    """Keep the Chinese smoke result printable on Windows code-page streams."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


configure_output_encoding()


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def request(
    base: str, path: str, payload: dict | None = None, *, timeout: float = 5
) -> tuple[int, object, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if body is not None else {}
    try:
        response = urlopen(Request(base + path, data=body, headers=headers), timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read().decode("utf-8")
        if "application/json" in response.headers.get("Content-Type", "") and raw:
            return response.status, json.loads(raw), response.headers.get("Content-Type", "")
        return response.status, raw, response.headers.get("Content-Type", "")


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


def startup_failure(
    process: subprocess.Popen[bytes], log_handle, log_path: Path, message: str
) -> None:
    stop_process(process)
    log_handle.flush()
    log_handle.close()
    log = log_path.read_text(encoding="utf-8", errors="replace").strip()
    if log:
        message += f"\nUvicorn 日志：\n{log[-4000:]}"
    raise RuntimeError(message)


def run_smoke() -> dict:
    with TemporaryDirectory(prefix="current-head-ci-recovery-") as temporary:
        database = Path(temporary) / "knowledge.sqlite3"
        port = free_port()
        environment = os.environ.copy()
        environment["KNOWLEDGE_DB"] = str(database)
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
                startup_failure(
                    process, log_handle, log_path, "等待本地 Uvicorn 服务就绪超时（60 秒）"
                )

            status, reader, content_type = request(base, "/")
            require(status == 200 and 'id="reading-body"' in reader and "text/html" in content_type,
                    "阅读器页面没有正常提供")

            imported = {}
            for filename, entry_ids in SOURCES:
                content = (EXAMPLES / filename).read_bytes()
                status, result, _ = request(base, "/api/documents/import", {
                    "files": [{
                        "filename": filename,
                        "content_base64": base64.b64encode(content).decode("ascii"),
                    }],
                    "entry_ids": entry_ids,
                })
                require(status == 201, f"导入 {filename} 失败：HTTP {status} {result!r}")
                require(result.get("count") == 1 and len(result.get("imported", [])) == 1,
                        f"没有恰好导入一份资料：{filename}")
                imported[filename] = result["imported"][0]

            current = imported[SOURCES[0][0]]
            source = imported[SOURCES[1][0]]
            status, result, _ = request(base, "/api/cross-source-lookup", {
                "query": QUERY,
                "current_document_id": current["id"],
            })
            require(status == 200, f"跨资料查找失败：HTTP {status} {result!r}")
            matches = result.get("exact_matches")
            require(isinstance(matches, list) and matches, "跨资料查找没有返回精确匹配")
            require(all(match.get("document_id") != current["id"] for match in matches),
                    "结果包含了当前资料")

            source_matches = [match for match in matches if match.get("document_id") == source["id"]]
            require(source_matches, "结果没有命中湿地样点资料")
            match = source_matches[0]
            start, end = match.get("start"), match.get("end")
            status, version, _ = request(
                base, f"/api/documents/{source['id']}/versions/{match.get('version')}"
            )
            require(status == 200 and version["body"][start:end] == QUERY
                    and match.get("quote") == QUERY,
                    "Unicode 字符偏移没有指向来源版本中的原文查询词")

            source_url = urlparse(match.get("source_url", ""))
            params = parse_qs(source_url.query)
            require(source_url.path == "/" and params.get("read") == ["1"],
                    "结果链接没有打开阅读器")
            require(params.get("document_id") == [source["id"]]
                    and params.get("version") == [str(match.get("version"))]
                    and params.get("start") == [str(start)]
                    and params.get("end") == [str(end)],
                    "结果链接没有携带来源版本和精确字符偏移")
            status, linked_reader, _ = request(base, match["source_url"])
            require(status == 200 and 'id="reading-body"' in linked_reader,
                    "来源链接没有返回阅读器页面")

            return {"imported": len(imported), "matches": len(matches), "source": source["title"]}
        finally:
            stop_process(process)
            log_handle.close()


if __name__ == "__main__":
    outcome = run_smoke()
    print(f"本地资料回放通过：导入={outcome['imported']}，"
          f"匹配={outcome['matches']}，来源={outcome['source']}")
