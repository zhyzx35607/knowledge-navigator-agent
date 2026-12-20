#!/usr/bin/env python3
"""Verify the first local question returns citations to saved source text."""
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
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE_FILENAME = "首次问答出处核对.md"
SOURCE_CONTENT = """# 青岚社区雨水观察记录

青岚社区的田野观察持续 19 天。团队每天记录雨量、积水深度和植被变化，并在三个固定点位复核数据。

记录整理时先核对原始笔记，再比较不同点位的变化；本记录不包含居民人口数量。
"""
QUERY = "青岚社区田野观察持续多少天"
SOURCE_ANCHOR = "青岚社区的田野观察"
EXPECTED_FACT = "19 天"
NO_HIT_QUERY_PREFIX = "unmatched-first-question-smoke-"


def request(base_url: str, path: str, method: str = "GET",
            payload: dict | None = None) -> tuple[bytes, str]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    call = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(call, timeout=15) as response:
            return response.read(), response.headers.get_content_type()
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        suffix = f": {detail}" if isinstance(detail, str) and detail else ""
        raise RuntimeError(
            f"{method} {urllib.parse.urlsplit(path).path} returned HTTP {error.code}{suffix}"
        ) from None


def json_request(base_url: str, path: str, method: str = "GET",
                 payload: dict | None = None) -> dict:
    body, _ = request(base_url, path, method, payload)
    return json.loads(body)


def available_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stop_app(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def start_app(database: Path, port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["KNOWLEDGE_DB"] = str(database)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Uvicorn exited before the health check passed")
        try:
            if json_request(base_url, "/api/health").get("status") == "ok":
                return process
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.2)
    stop_app(process)
    raise RuntimeError("Timed out waiting for the application health check (60 seconds)")


def verify_citations(base_url: str, result: dict, document_id: str,
                     title: str, source_body: str) -> int:
    citations = result.get("citations")
    if not isinstance(citations, list) or not citations:
        raise RuntimeError("The first question returned no verifiable citations")

    for citation in citations:
        if citation.get("document_id") != document_id or citation.get("title") != title:
            raise RuntimeError("The answer cites a source outside the imported document")
        version_number = citation.get("version")
        start, end, quote = citation.get("start"), citation.get("end"), citation.get("quote")
        if (not isinstance(version_number, int) or not isinstance(start, int)
                or not isinstance(end, int) or start < 0 or end <= start
                or end > len(source_body) or not isinstance(quote, str)
                or source_body[start:end] != quote):
            raise RuntimeError("A citation offset does not point to its original Unicode text")

        version = json_request(
            base_url, f"/api/documents/{document_id}/versions/{version_number}"
        )
        if (version.get("document_id") != document_id or version.get("title") != title
                or version.get("body") != source_body or version.get("digest") != citation.get("digest")):
            raise RuntimeError("A citation does not match the saved source version")

        source_url = citation.get("source_url")
        if not isinstance(source_url, str) or not source_url:
            raise RuntimeError("A citation is missing its source reader link")
        source_page, source_type = request(base_url, source_url)
        if (not source_type.startswith("text/html")
                or b'id="source-reader-dialog"' not in source_page):
            raise RuntimeError("A citation link did not open the source reader")
        parameters = urllib.parse.parse_qs(urllib.parse.urlsplit(source_url).query)
        expected_parameters = {
            "document_id": [document_id],
            "read": ["1"],
            "version": [str(version_number)],
            "start": [str(start)],
            "end": [str(end)],
            "citation_id": [citation["citation_id"]],
            "source_digest": [citation["digest"]],
        }
        if parameters != expected_parameters:
            raise RuntimeError("A citation link does not preserve its source location")
    return len(citations)


def run() -> int:
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    process = None
    citation_count = 0
    with tempfile.TemporaryDirectory(prefix="first-question-sources-smoke-") as run_dir:
        run_path = Path(run_dir)
        source_path = run_path / SOURCE_FILENAME
        source_path.write_text(SOURCE_CONTENT, encoding="utf-8")
        source_bytes = source_path.read_bytes()
        source_body = source_bytes.decode("utf-8").strip()
        if EXPECTED_FACT not in source_body or SOURCE_ANCHOR not in source_body:
            raise RuntimeError("The on-disk Chinese source does not support the factual query")
        database = run_path / "knowledge.sqlite3"
        try:
            process = start_app(database, port)
            imported_response = json_request(base_url, "/api/documents/import", "POST", {
                "files": [{
                    "filename": source_path.name,
                    "content_base64": base64.b64encode(source_bytes).decode("ascii"),
                }],
            })
            imported = imported_response.get("imported", [])
            if imported_response.get("count") != 1 or len(imported) != 1 or not imported[0].get("id"):
                raise RuntimeError("The example source was not imported exactly once")
            document_id, title = imported[0]["id"], imported[0]["title"]

            documents = json_request(base_url, "/api/documents")
            document = next((item for item in documents if item.get("id") == document_id), None)
            if document is None or document.get("title") != title:
                raise RuntimeError("The imported source is missing from the document list")

            result = json_request(base_url, "/api/search", "POST", {
                "query": QUERY,
                "document_ids": [document_id],
                "retrieval_method": "bm25",
                "mode": "local",
            })
            if (result.get("status") != "matched" or not result.get("answer", "").strip()
                    or result.get("model_called") is not False
                    or result.get("scope_document_ids") != [document_id]):
                raise RuntimeError("The scoped local search did not return a grounded answer")
            citation_count = verify_citations(base_url, result, document_id, title, source_body)
            cited_text = "\n".join(item["quote"] for item in result["citations"])
            if EXPECTED_FACT not in cited_text:
                raise RuntimeError("The answer's cited original text does not contain the expected fact")
            if "未调用语言模型" not in result["answer"]:
                raise RuntimeError("The local answer did not disclose that it shows retrieved text, not a model summary")

            research_id = result.get("research_id")
            if not research_id:
                raise RuntimeError("The search result is missing its persisted research ID")
            saved = json_request(base_url, f"/api/research/{research_id}")
            citation_fields = (
                "citation_id", "document_id", "title", "version", "digest", "quote",
                "start", "end", "source_url",
            )
            saved_citations = {item.get("citation_id"): item for item in saved.get("citations", [])}
            if (saved.get("research_id") != research_id or saved.get("status") != "matched"
                    or saved.get("answer") != result["answer"]
                    or saved.get("evidence_status") != "current"
                    or saved.get("stale_citation_count") != 0
                    or set(saved_citations) != {item["citation_id"] for item in result["citations"]}
                    or any(any(saved_citations[item["citation_id"]].get(key) != item.get(key)
                               for key in citation_fields) for item in result["citations"])):
                raise RuntimeError("Persisted research citations differ from the first search result")

            no_hit_query = NO_HIT_QUERY_PREFIX + uuid.uuid4().hex
            no_hit = json_request(base_url, "/api/search", "POST", {
                "query": no_hit_query,
                "document_ids": [document_id],
                "retrieval_method": "bm25",
                "mode": "local",
            })
            if (no_hit.get("status") != "not_found"
                    or no_hit.get("answer") != "所选文档内没有检索到证据，请调整关键词或范围。"
                    or no_hit.get("citations") != [] or no_hit.get("entries") != []
                    or no_hit.get("scope_document_ids") != [document_id]
                    or no_hit.get("model_called") is not False):
                raise RuntimeError("The scoped unsupported question did not fail closed")
            no_hit_id = no_hit.get("research_id")
            if not no_hit_id or json_request(base_url, f"/api/research/{no_hit_id}").get("status") != "not_found":
                raise RuntimeError("The unsupported question was not persisted as not found")

            print("首次本地资料问答出处核对：通过")
            print(f"磁盘中文文档：{source_path}")
            print(f"正式导入文档：{title}（document_id={document_id}）")
            print(f"首次问题：{QUERY}")
            print(f"本地检索回答：{result['answer']}")
            for index, citation in enumerate(result["citations"], start=1):
                print(
                    f"引用 {index}：{title} v{citation['version']}"
                    f"[{citation['start']}:{citation['end']}] 原文：{citation['quote']!r}"
                )
                print(f"来源阅读器路径：{citation['source_url']}")
            print(f"无依据问题：{no_hit_query}")
            print(
                f"无依据问题结果：status={no_hit['status']}，"
                f"citations={len(no_hit['citations'])}，答案：{no_hit['answer']}"
            )
            print("外部模型效果验证：未完成（本次仅运行本地模式，未调用外部模型）。")
        finally:
            stop_app(process)
    return citation_count


def main() -> int:
    try:
        run()
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"首次本地问答出处冒烟失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
