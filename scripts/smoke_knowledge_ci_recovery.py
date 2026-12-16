#!/usr/bin/env python3
"""Replay local archive import, reading, citation, and invalid-file handling."""
from __future__ import annotations

import argparse
import base64
import socket
import sys
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FIXTURE_PATH = ROOT / "examples" / "reading_notes" / "local-archive.md"
QUERY = "档号、页码或影像序号"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def response_json(
    client,
    method: str,
    path: str,
    expected_status: int = 200,
    json_payload: dict | None = None,
) -> dict | list:
    response = client.request(method, path, json=json_payload)
    if response.status_code != expected_status:
        try:
            detail = response.json().get("detail", response.text)
        except ValueError:
            detail = response.text
        raise RuntimeError(
            f"{method} {path}: 期望 HTTP {expected_status}，实际为 {response.status_code}：{detail}"
        )
    try:
        return response.json()
    except ValueError as exc:
        raise RuntimeError(f"{path}: 响应不是有效 JSON") from exc


def run_workflow(temporary: Path) -> None:
    import httpx
    import uvicorn

    from navigator.main import create_app

    body = FIXTURE_PATH.read_text(encoding="utf-8").strip()
    require("合成演示材料" in body, "回放资料未标识为合成脱敏样本")
    require("[脱敏地点A]" in body and "[脱敏机构B]" in body and "[脱敏年份]" in body,
            "回放资料缺少脱敏占位符")
    content = body.encode("utf-8")
    valid_file = {
        "filename": FIXTURE_PATH.name,
        "content_base64": base64.b64encode(content).decode("ascii"),
    }
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(("127.0.0.1", 0))
    listener.listen(128)
    listener.setblocking(False)
    address = f"http://127.0.0.1:{listener.getsockname()[1]}"

    server = uvicorn.Server(uvicorn.Config(
        create_app(temporary / "knowledge.sqlite3"),
        log_level="error",
        access_log=False,
    ))
    server_thread = threading.Thread(
        target=server.run,
        kwargs={"sockets": [listener]},
        daemon=True,
    )
    server_thread.start()

    try:
        with httpx.Client(base_url=address, timeout=5) as client:
            deadline = time.monotonic() + 15
            while True:
                if not server_thread.is_alive():
                    raise RuntimeError("本地 Uvicorn 服务未能启动")
                try:
                    health = response_json(client, "GET", "/api/health")
                    require(health.get("status") == "ok", "本地服务健康检查失败")
                    break
                except httpx.HTTPError:
                    if time.monotonic() >= deadline:
                        raise RuntimeError("等待本地 HTTP 服务就绪超时")
                    time.sleep(0.1)

            before = response_json(client, "GET", "/api/documents")
            rejected = client.post("/api/documents/import", json={"files": [
                valid_file,
                {
                    "filename": "unsupported.docx",
                    "content_base64": base64.b64encode(b"unsupported local file").decode("ascii"),
                },
            ]})
            require(rejected.status_code == 422,
                    f"混合有效与错误格式的导入应返回 HTTP 422，实际为 {rejected.status_code}")
            detail = rejected.json().get("detail", "")
            require("不支持的文件格式 .docx" in detail,
                    f"错误格式提示不符合预期：{detail}")
            after_rejection = response_json(client, "GET", "/api/documents")
            require(after_rejection == before, "错误批次改变了资料库；整批应保持未导入")

            denied = client.post("/api/documents/import", json={
                "files": [valid_file],
                "entry_ids": ["not-authorized"],
            })
            require(denied.status_code == 403,
                    f"未授权入口应返回 HTTP 403，实际为 {denied.status_code}")
            require(response_json(client, "GET", "/api/documents") == before,
                    "未授权导入改变了资料库")

            imported = response_json(
                client,
                "POST",
                "/api/documents/import",
                expected_status=201,
                json_payload={"files": [valid_file]},
            )
            if not isinstance(imported, dict):
                raise RuntimeError("导入响应格式错误")
            require(imported.get("count") == 1, "导入响应未确认恰好导入一份资料")
            imported_items = imported.get("imported")
            require(isinstance(imported_items, list) and len(imported_items) == 1,
                    "导入响应未返回唯一的资料记录")

            source_id = imported["imported"][0]["id"]
            documents = response_json(client, "GET", "/api/documents")
            if not isinstance(documents, list):
                raise RuntimeError("资料列表响应格式错误")
            imported_document = next((item for item in documents if item.get("id") == source_id), None)
            require(imported_document is not None, "导入后的资料未能通过资料列表读取")
            require(imported_document.get("body") == body, "资料列表读取的原文与导入内容不一致")

            search = response_json(
                client,
                "POST",
                "/api/search",
                json_payload={
                    "query": QUERY,
                    "document_ids": [source_id],
                    "entry_ids": [],
                    "retrieval_method": "bm25",
                },
            )
            if not isinstance(search, dict):
                raise RuntimeError("检索响应格式错误")
            require(search.get("status") == "matched" and search.get("model_called") is False,
                    "本地 BM25 未返回匹配结果，或意外调用了模型")
            citations = search.get("citations")
            require(isinstance(citations, list) and bool(citations), "检索未返回来源引文")
            citation = next((item for item in citations if item.get("document_id") == source_id), None)
            require(citation is not None, "检索引文未指向导入的本地资料")
            version = citation.get("version")
            start, end, quote = citation.get("start"), citation.get("end"), citation.get("quote")
            require(version == 1, f"引文应指向资料版本 1，实际为 {version!r}")
            require(type(start) is int and type(end) is int and 0 <= start < end,
                    f"引文字符范围无效：{start!r}–{end!r}")
            require(isinstance(quote, str) and body[start:end] == quote,
                    "引文字符范围未能还原到导入资料原文")
            require(QUERY in quote, "引文未包含本次检索的档案定位词")

            saved_version = response_json(
                client, "GET", f"/api/documents/{source_id}/versions/{version}"
            )
            require(saved_version.get("body") == body, "保存的资料版本与导入原文不一致")
            require(saved_version["body"][start:end] == quote, "引文范围不能定位到保存版本")

            note = response_json(
                client,
                "POST",
                "/api/reading-notes",
                expected_status=201,
                json_payload={
                    "document_id": source_id,
                    "quote": quote,
                    "note": "核对档号、页码与影像序号后再引用。",
                    "source_version": version,
                    "source_digest": citation["digest"],
                    "start": start,
                    "end": end,
                },
            )
            if not isinstance(note, dict):
                raise RuntimeError("阅读笔记响应格式错误")
            require(note.get("document_id") == source_id and note.get("quote") == quote,
                    "阅读笔记未保留来源资料与原文摘录")
            saved_note = response_json(client, "GET", f"/api/reading-notes/{note['id']}")
            require(saved_note.get("id") == note["id"], "保存的阅读笔记未能读取")
            require(saved_note.get("source_digest") == citation["digest"],
                    "保存的阅读笔记未保留来源摘要")
            location = parse_qs(urlsplit(note["reader_url"]).query)
            require(location.get("document_id") == [source_id], "阅读笔记链接未指向原资料")
            require(location.get("version") == [str(version)], "阅读笔记链接未保留资料版本")
            require(location.get("start") == [str(start)] and location.get("end") == [str(end)],
                    "阅读笔记链接未保留原文字符范围")
            reader_page = client.get(note["reader_url"])
            require(reader_page.status_code == 200,
                    f"来源阅读链接未能打开，HTTP {reader_page.status_code}")
    finally:
        server.should_exit = True
        server_thread.join(timeout=10)
        listener.close()
        if server_thread.is_alive():
            raise RuntimeError("本地 Uvicorn 服务未能正常停止")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()

    try:
        with TemporaryDirectory(prefix="knowledge-ci-recovery-") as temporary:
            run_workflow(Path(temporary))
    except Exception as exc:
        print(f"知识恢复冒烟失败：{exc}", file=sys.stderr)
        return 1

    print(
        "知识恢复冒烟通过：导入合成脱敏本地资料并阅读定位，"
        "验证 BM25 引文与笔记来源页，且错误格式提示和批次回滚符合预期。"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
