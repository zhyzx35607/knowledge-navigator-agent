#!/usr/bin/env python3
"""Exercise the real import and local-search path against an isolated app."""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples" / "研究方法.md"
QUERY = "研究闭环"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request(base_url: str, path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    call = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(call, timeout=10) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        raise RuntimeError(
            f"{method} {urllib.parse.urlsplit(path).path} 返回 HTTP {error.code}：{detail}"
        ) from None


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def start_app(database: Path, port: int, log) -> subprocess.Popen:
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(database)
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT), environment.get("PYTHONPATH", "")])
    )
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT,
    )


def wait_until_ready(process: subprocess.Popen, base_url: str) -> None:
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Uvicorn 在健康检查通过前退出")
        try:
            health = request(base_url, "/api/health")
            if health.get("status") == "ok":
                return
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.2)
    raise RuntimeError("等待应用健康检查超时（45 秒）")


def stop_app(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def run() -> None:
    content = EXAMPLE.read_bytes()
    require(QUERY.encode("utf-8") in content, f"示例资料缺少检索短语：{QUERY}")

    with tempfile.TemporaryDirectory(prefix="knowledge-navigator-ci-recovery-") as run_dir:
        database = Path(run_dir) / "knowledge.sqlite3"
        log_path = Path(run_dir) / "uvicorn.log"
        process = None
        with log_path.open("w", encoding="utf-8") as log:
            try:
                port = free_port()
                base_url = f"http://127.0.0.1:{port}"
                process = start_app(database, port, log)
                wait_until_ready(process, base_url)

                imported_result = request(base_url, "/api/documents/import", "POST", {
                    "files": [{
                        "filename": EXAMPLE.name,
                        "content_base64": base64.b64encode(content).decode("ascii"),
                    }],
                })
                imported = imported_result.get("imported", [])
                require(imported_result.get("count") == 1 and len(imported) == 1,
                        "真实导入 API 未能导入一篇示例资料")
                document = imported[0]

                result = request(base_url, "/api/search", "POST", {
                    "query": QUERY,
                    "mode": "local",
                    "retrieval_method": "bm25",
                    "document_ids": [document["id"]],
                })
                require(result.get("status") == "matched", "本地检索没有匹配到示例资料")
                require(result.get("model_called") is False, "本地检索意外调用了语言模型")
                citations = result.get("citations", [])
                require(isinstance(citations, list) and citations,
                        "本地检索没有返回原文引用")
                require(any(
                    citation.get("document_id") == document["id"]
                    and QUERY in citation.get("quote", "")
                    and citation.get("quote", "") in content.decode("utf-8")
                    for citation in citations
                ), "引用未能核验为本次导入资料中的原文")
            finally:
                if process is not None:
                    stop_app(process)

    print("CI recovery smoke passed: real import and local citation verified.")


if __name__ == "__main__":
    run()
