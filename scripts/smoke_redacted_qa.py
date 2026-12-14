"""使用脱敏样例验证应用真实冷启动、资料导入和重启后本地问答。"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "examples" / "脱敏问答样例.md"
DEMO_DATA = ROOT / "navigator" / "demo.json"
QUERY = "项目 A 的访问权限多久复核一次？"
EXPECTED_EVIDENCE = "每季度复核一次"


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _request(base: str, path: str, payload: dict | None = None) -> tuple[int, object]:
    body = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    request = Request(
        base + path,
        data=body,
        headers={"Content-Type": "application/json"} if body else {},
    )
    try:
        response = urlopen(request, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        content = response.read().decode()
        if "application/json" in response.headers.get("Content-Type", ""):
            content = json.loads(content)
        return response.status, content


@contextmanager
def _server(database: Path):
    port = _free_port()
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(database)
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
            "--no-access-log",
        ],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError("Uvicorn 在就绪前退出")
            try:
                status, health = _request(base, "/api/health")
                if status == 200 and health["status"] == "ok":
                    break
            except (URLError, TimeoutError, ConnectionError):
                time.sleep(0.1)
        else:
            raise AssertionError("Uvicorn 冷启动超时")
        yield base
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def _ask(base: str, document_id: str) -> dict:
    status, result = _request(
        base,
        "/api/search",
        {"query": QUERY, "document_ids": [document_id], "mode": "local"},
    )
    assert status == 200, result
    assert result["status"] == "matched", result
    assert result["model_called"] is False
    citations = result["citations"]
    assert citations, result
    assert EXPECTED_EVIDENCE in "\n".join(item["quote"] for item in citations), result
    return result


def main() -> None:
    body = FIXTURE.read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory(prefix="knowledge-navigator-smoke-") as temporary:
        database = Path(temporary) / "knowledge.sqlite3"
        with _server(database) as base:
            status, documents = _request(base, "/api/documents")
            demo = json.loads(DEMO_DATA.read_text(encoding="utf-8"))
            expected_demo_ids = {item["id"] for item in demo["documents"]}
            assert status == 200 and {item["id"] for item in documents} == expected_demo_ids, documents
            status, document = _request(
                base,
                "/api/documents",
                {"title": "脱敏问答样例", "body": body},
            )
            assert status == 201, document
            document_id = document["id"]
            _ask(base, document_id)

        with _server(database) as base:
            status, documents = _request(base, "/api/documents")
            assert status == 200 and any(item["id"] == document_id for item in documents), documents
            _ask(base, document_id)

    print("脱敏资料冷启动、问答及重启后问答均通过。")


if __name__ == "__main__":
    main()
