#!/usr/bin/env python3
"""用正式 Uvicorn 入口和真实 HTTP 验证中文笔记链接可读且只读。"""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import zipfile

ROOT = Path(__file__).resolve().parents[1]
HOME = "中文知识库/首页.md"
METHOD = "中文知识库/方法/检索方法.md"
NOTES = {
    HOME: "# 中文知识库首页\n\n请先阅读[检索方法](方法/检索方法.md#核对原文)。\n",
    METHOD: "# 检索方法\n\n## 核对原文\n\n先回到来源笔记，逐句核对中文原文和上下文。\n",
}
LINK_TEXT = "检索方法"
LINK_HREF = "方法/检索方法.md#核对原文"
TARGET_QUOTE = "## 核对原文"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def request(base: str, path: str, payload: dict | None = None, timeout: float = 5):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    try:
        response = urlopen(Request(base + path, data=data, headers=headers), timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        raw = response.read().decode("utf-8")
        content_type = response.headers.get("Content-Type", "")
        value = json.loads(raw) if raw and "application/json" in content_type else raw
        return response.status, value, content_type


def source_snapshot(directory: Path) -> dict[str, tuple[bytes, int, int, str]]:
    result = {}
    for path in sorted(directory.rglob("*.md")):
        content = path.read_bytes()
        stat = path.stat()
        result[path.relative_to(directory).as_posix()] = (
            content, stat.st_size, stat.st_mtime_ns, hashlib.sha256(content).hexdigest())
    return result


def stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def run_smoke() -> dict:
    with TemporaryDirectory(prefix="knowledge-windows-recovery-") as temporary:
        workspace = Path(temporary)
        sources = workspace / "sources"
        for relative, body in NOTES.items():
            path = sources / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(body.encode("utf-8"))
        original = source_snapshot(sources)
        archive_path = workspace / "中文知识库.zip"
        with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for relative in NOTES:
                archive.write(sources / relative, relative)

        port = free_port()
        base = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment["KNOWLEDGE_DB"] = str(workspace / "knowledge.sqlite3")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        for key in tuple(environment):
            if key.startswith(("MODEL_", "EMBEDDING_")):
                environment.pop(key)
        log_path = workspace / "uvicorn.log"
        with log_path.open("w", encoding="utf-8") as log:
            process = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
                 "--port", str(port), "--log-level", "warning"],
                cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT)
            try:
                deadline = time.monotonic() + 60
                while True:
                    require(process.poll() is None, f"正式 Uvicorn 入口提前退出，日志：{log_path}")
                    try:
                        status, health, _ = request(base, "/api/health", timeout=1)
                        if status == 200 and health.get("status") == "ok":
                            break
                    except (URLError, TimeoutError, ConnectionError):
                        pass
                    require(time.monotonic() < deadline, f"本地服务健康检查超时，日志：{log_path}")
                    time.sleep(0.1)

                status, reader, content_type = request(base, "/")
                require(status == 200 and 'id="reading-note-links"' in reader
                        and "text/html" in content_type, "正式阅读器未提供笔记链接导航")
                status, imported, _ = request(base, "/api/documents/import", {
                    "files": [{"filename": archive_path.name,
                               "content_base64": base64.b64encode(archive_path.read_bytes()).decode("ascii")}]})
                require(status == 201 and imported.get("count") == len(NOTES),
                        f"中文笔记 ZIP 导入失败：HTTP {status} {imported!r}")
                imported_ids = {item["id"] for item in imported["imported"]}
                status, saved_documents, _ = request(base, "/api/documents")
                require(status == 200, f"读取导入笔记失败：HTTP {status}")
                documents = {item["source_path"]: item for item in saved_documents
                             if item.get("source_path") in NOTES}
                require(set(documents) == set(NOTES), "中文相对路径没有完整保留")
                require({item["id"] for item in documents.values()} == imported_ids,
                        "导入响应与已保存中文笔记不一致")

                for relative, body in NOTES.items():
                    document = documents[relative]
                    status, version, _ = request(
                        base, f"/api/documents/{document['id']}/versions/{document['version']}")
                    require(status == 200 and version.get("body") == body.strip()
                            and version.get("digest") == document["digest"],
                            f"版本接口未返回完整中文笔记：{relative}")

                source = documents[HOME]
                target = documents[METHOD]
                status, graph, _ = request(base, f"/api/documents/{source['id']}/links")
                require(status == 200, f"读取笔记链接失败：HTTP {status}")
                matches = [link for link in graph["outgoing"]
                           if link.get("text") == LINK_TEXT and link.get("href") == LINK_HREF]
                require(len(matches) == 1, "已有中文链接没有解析为唯一目标")
                link = matches[0]
                require(link.get("status") == "resolved"
                        and link.get("target_document_id") == target["id"]
                        and link.get("target_version") == target["version"],
                        "已有笔记链接没有导航到目标版本")
                status, actual_target, _ = request(
                    base, f"/api/documents/{link['target_document_id']}/versions/{link['target_version']}")
                require(status == 200 and actual_target.get("body") == NOTES[METHOD].strip(),
                        "沿已有链接读取的目标正文不完整或内容不符")
                start, end = link.get("target_start"), link.get("target_end")
                require(isinstance(start, int) and isinstance(end, int)
                        and actual_target["body"][start:end] == TARGET_QUOTE
                        and link.get("target_quote") == TARGET_QUOTE,
                        "已有链接锚点没有定位到实际返回的目标正文")
            finally:
                stop(process)

        require(source_snapshot(sources) == original, "导航过程修改了临时目录中的原始 Markdown 文件")
        return {"passed": True, "transport": "real HTTP / Uvicorn", "notes_read": len(NOTES),
                "link": LINK_HREF, "target_body_verified": True, "source_files_unchanged": True}


def main() -> None:
    report = run_smoke()
    print("Windows 笔记恢复冒烟通过：中文笔记真实读取、已有链接目标正文与锚点均核验，源文件未修改。")
    print(json.dumps(report, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
