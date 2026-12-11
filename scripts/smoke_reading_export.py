#!/usr/bin/env python3
"""启动本地应用并通过 HTTP 验证真实阅读记录的 Markdown 导出。"""

import argparse
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]


def request(base_url: str, path: str, payload: dict | None = None, method: str | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data else {}
    with urlopen(
        Request(base_url + path, data=data, headers=headers, method=method), timeout=5
    ) as response:
        return response.status, response.headers, response.read()


def available_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def main() -> None:
    parser = argparse.ArgumentParser(description="启动隔离应用并检查阅读记录 Markdown 导出")
    parser.add_argument(
        "--output", type=Path,
        help="保留导出的 Markdown 文件到指定路径（默认随临时数据库清理）",
    )
    arguments = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix=".tmp-reading-export-", dir=ROOT) as directory:
        temporary = Path(directory)
        port = available_port()
        base_url = f"http://127.0.0.1:{port}"
        environment = os.environ.copy()
        environment["KNOWLEDGE_DB"] = str(temporary / "reading-export.sqlite3")
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        with (temporary / "app.log").open("w+") as logs:
            app = subprocess.Popen(
                [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host",
                 "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                cwd=ROOT,
                env=environment,
                stdout=logs,
                stderr=subprocess.STDOUT,
            )
            try:
                deadline = time.monotonic() + 30
                while time.monotonic() < deadline:
                    if app.poll() is not None:
                        raise RuntimeError("应用提前退出")
                    try:
                        request(base_url, "/api/health")
                        break
                    except (URLError, TimeoutError):
                        time.sleep(0.2)
                else:
                    raise RuntimeError("等待应用启动超时")

                _, _, selected_bytes = request(base_url, "/api/documents", {
                    "title": "雨量巡检记录",
                    "body": "第一段核对巡检时间。\n\n第二段记录雨量读数。\n\n第三段整理维护结论。",
                })
                selected = json.loads(selected_bytes)
                _, _, excluded_bytes = request(base_url, "/api/documents", {
                    "title": "备用电池说明", "body": "保持电池干燥并定期检查。",
                })
                excluded = json.loads(excluded_bytes)
                _, _, selected_history_bytes = request(
                    base_url, f"/api/reading-history/{selected['id']}/open", {}
                )
                selected_history = json.loads(selected_history_bytes)
                request(base_url, f"/api/reading-history/{excluded['id']}/open", {})
                request(base_url, f"/api/reading-progress/{selected['id']}", {
                    "current_paragraph_id": "p0002",
                    "read_paragraph_ids": ["p0001", "p0002"],
                }, method="PATCH")
                quote = "第二段记录雨量读数。"
                request(base_url, "/api/reading-notes", {
                    "document_id": selected["id"], "quote": quote,
                    "note": "下次对照现场巡检表。",
                    "source_version": selected["version"], "source_digest": selected["digest"],
                    "start": selected["body"].index(quote),
                    "end": selected["body"].index(quote) + len(quote),
                })

                reading_date = datetime.fromisoformat(selected_history["opened_at"]).date()
                today = reading_date.isoformat()
                query = urlencode({
                    "from_date": today, "to_date": today, "document_id": selected["id"],
                })
                status, headers, markdown_bytes = request(base_url, f"/api/reading-export.md?{query}")
                markdown_path = (arguments.output.expanduser().resolve() if arguments.output
                                 else temporary / "learning-record.md")
                markdown_path.parent.mkdir(parents=True, exist_ok=True)
                markdown_path.write_bytes(markdown_bytes)
                markdown = markdown_path.read_text(encoding="utf-8")
                assert status == 200 and "text/markdown" in headers["Content-Type"]
                assert headers.get("Content-Disposition", "").startswith("attachment;")
                assert f"[打开《雨量巡检记录》]({base_url}/?document_id={selected['id']}&read=1)" in markdown
                assert "67%" in markdown and quote in markdown and "下次对照现场巡检表。" in markdown
                assert "备用电池说明" not in markdown

                outside_query = urlencode({
                    "from_date": (reading_date + timedelta(days=1)).isoformat(),
                    "to_date": (reading_date + timedelta(days=1)).isoformat(),
                    "document_id": selected["id"],
                })
                outside_status, _, outside_bytes = request(
                    base_url, f"/api/reading-export.md?{outside_query}"
                )
                outside_markdown = outside_bytes.decode("utf-8")
                assert outside_status == 200
                assert "雨量巡检记录" not in outside_markdown
                assert "没有符合条件的阅读记录。" in outside_markdown
                print(f"阅读记录 Markdown 导出冒烟验证通过；生成文件：{markdown_path}")
            except Exception:
                logs.flush()
                logs.seek(0)
                print(logs.read(), file=sys.stderr)
                raise
            finally:
                if app.poll() is None:
                    app.terminate()
                    try:
                        app.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        app.kill()
                        app.wait()


if __name__ == "__main__":
    main()
