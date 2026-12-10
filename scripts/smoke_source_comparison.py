#!/usr/bin/env python3
"""启动隔离的真实应用，验证多来源对照表和原文出处定位。"""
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
EXAMPLES = ROOT / "examples" / "cross_source_lookup"
SOURCES = (
    ("湿地样点与数据复核.md", "河岸样点的读数不能脱离采样条件来解释。"),
    ("档案扫描与版本溯源.md", "旧地图数字化时，工作人员为每张纸件分配稳定的档案号，并在扫描日志中记录页序、扫描日期、设备和操作人。"),
    ("软件变更与测试记录.md", "修复搜索结果定位错误时，工程记录应把用户报告、可复现步骤、代码变更和验证结果关联起来。"),
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request(base_url: str, path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    call = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(call, timeout=20) as response:
            return response.read(), response.headers.get_content_type()
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        raise RuntimeError(f"{method} {urllib.parse.urlsplit(path).path} 返回 HTTP {error.code}：{detail}") from None


def json_request(base_url: str, path: str, method: str = "GET", payload: dict | None = None):
    body, _ = request(base_url, path, method, payload)
    return json.loads(body)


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
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Uvicorn 在健康检查通过前退出")
        try:
            if json_request(base_url, "/api/health").get("status") == "ok":
                return process
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.2)
    raise RuntimeError("等待应用健康检查超时（60 秒）")


def stop_app(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def run() -> int:
    temporary_root = ROOT / ".tmp"
    temporary_root.mkdir(exist_ok=True)
    checked = 0
    with tempfile.TemporaryDirectory(prefix="source-comparison-", dir=temporary_root) as run_dir:
        database = Path(run_dir) / "knowledge.sqlite3"
        log_path = Path(run_dir) / "uvicorn.log"
        process = None
        with log_path.open("w", encoding="utf-8") as log:
            try:
                port = free_port()
                process = start_app(database, port, log)
                base_url = f"http://127.0.0.1:{port}"
                page, content_type = request(base_url, "/")
                require(content_type == "text/html" and b'id="reading-dialog"' in page,
                        "真实应用没有提供来源阅读器")

                files = []
                source_bodies = {}
                for filename, quote in SOURCES:
                    content = (EXAMPLES / filename).read_bytes()
                    require(quote.encode("utf-8") in content, f"示例资料缺少预期摘录：{filename}")
                    files.append({"filename": filename,
                                  "content_base64": base64.b64encode(content).decode("ascii")})
                imported = json_request(base_url, "/api/documents/import", "POST", {"files": files})["imported"]
                require(len(imported) == 3, "没有实际导入三篇示例资料")
                documents = {item["title"]: item for item in imported}
                require(set(documents) == {filename for filename, _ in SOURCES}, "导入资料标题不完整")
                current_documents = {item["id"]: item for item in json_request(base_url, "/api/documents")}
                for filename, _ in SOURCES:
                    document = documents[filename]
                    document["version"] = current_documents[document["id"]]["version"]
                    version = json_request(
                        base_url,
                        f"/api/documents/{document['id']}/versions/{document['version']}",
                    )
                    source_bodies[filename] = version["body"]

                notebook = json_request(base_url, "/api/highlight-notebooks", "POST", {"name": "对照表实跑摘录"})
                notebook_id = notebook["id"]
                excerpts = {}
                for filename, quote in SOURCES:
                    document = documents[filename]
                    body = source_bodies[filename]
                    start = body.index(quote)
                    saved = json_request(base_url, f"/api/highlight-notebooks/{notebook_id}/excerpts", "POST", {
                        "document_id": document["id"], "version": document["version"],
                        "start": start, "end": start + len(quote), "quote": quote,
                    })["excerpt"]
                    excerpts[filename] = saved

                comparison = json_request(base_url, "/api/source-comparisons", "POST", {
                    "title": "三份资料观点对照",
                    "document_ids": [documents[name]["id"] for name, _ in SOURCES],
                    "dimensions": ["结论", "数据", "风险"],
                })
                comparison_id = comparison["id"]
                dimension_ids = {item["name"]: item["id"] for item in comparison["dimensions"]}
                for filename, _ in SOURCES:
                    highlights = json_request(
                        base_url, "/api/source-comparisons/highlights?document_id=" +
                        urllib.parse.quote(documents[filename]["id"]),
                    )
                    selected = next(item for item in highlights if item["id"] == excerpts[filename]["id"])
                    json_request(
                        base_url,
                        f"/api/source-comparisons/{comparison_id}/cells/{dimension_ids['结论']}/{documents[filename]['id']}",
                        "PATCH", {"excerpt": {"notebook_id": notebook_id, "excerpt_id": selected["id"]}},
                    )
                json_request(
                    base_url,
                    f"/api/source-comparisons/{comparison_id}/cells/{dimension_ids['数据']}/{documents[SOURCES[0][0]]['id']}",
                    "PATCH", {"text": "摘录已保存，待补充可比数据。"},
                )
                reordered = [dimension_ids["风险"], dimension_ids["结论"], dimension_ids["数据"]]
                json_request(base_url, f"/api/source-comparisons/{comparison_id}/dimensions/order", "PUT",
                             {"dimension_ids": reordered})
                restored = json_request(base_url, f"/api/source-comparisons/{comparison_id}")
                require([item["name"] for item in restored["dimensions"]] == ["风险", "结论", "数据"],
                        "对照表维度排序没有保存")
                require(restored["dimensions"][2]["cells"][documents[SOURCES[0][0]]["id"]]["text"]
                        == "摘录已保存，待补充可比数据。", "单元格摘要没有保存")

                conclusion = next(item for item in restored["dimensions"] if item["name"] == "结论")
                for filename, quote in SOURCES:
                    document = documents[filename]
                    excerpt = conclusion["cells"][document["id"]]["excerpt"]
                    location = urllib.parse.urlsplit(urllib.parse.urljoin(base_url, excerpt["source_url"]))
                    query = urllib.parse.parse_qs(location.query)
                    require(query.get("document_id") == [document["id"]]
                            and query.get("version") == [str(document["version"])]
                            and query.get("start") == [str(excerpt["start"])]
                            and query.get("end") == [str(excerpt["end"])]
                            and excerpt["quote"] == quote,
                            f"{filename} 的出处没有携带正确资料和原文位置")
                    page, content_type = request(base_url, excerpt["source_url"])
                    require(content_type == "text/html" and b'id="reading-dialog"' in page,
                            f"点击 {filename} 出处没有打开来源阅读器")
                    body = json_request(
                        base_url,
                        f"/api/documents/{document['id']}/versions/{excerpt['version']}",
                    )["body"]
                    require(body[excerpt["start"]:excerpt["end"]] == excerpt["quote"],
                            f"{filename} 的出处未定位到对应原文")
                    checked += 1
            finally:
                stop_app(process)

    print(f"来源对照实跑通过：独立启动应用、导入 3 篇资料、创建三维对照表，核对排序与摘要保存，并逐一打开 {checked} 条原文出处。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"来源对照实跑失败：{error}", file=sys.stderr)
        raise SystemExit(1)
