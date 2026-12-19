#!/usr/bin/env python3
"""Verify answer citations against saved source versions over real HTTP."""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import uuid
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples" / "研究方法.md"
QUERY = "研究闭环"
NO_HIT_QUERY_PREFIX = "unmatched-smoke-probe-"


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
        raise RuntimeError(f"{method} {urllib.parse.urlsplit(path).path} 返回 HTTP {error.code}{suffix}") from None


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
            raise RuntimeError("Uvicorn 在健康检查通过前退出")
        try:
            if json_request(base_url, "/api/health").get("status") == "ok":
                return process
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.2)
    stop_app(process)
    raise RuntimeError("等待应用健康检查超时（60 秒）")


def verify_citations(base_url: str, result: dict, document_id: str,
                     title: str, source_body: str) -> int:
    citations = result.get("citations")
    if not isinstance(citations, list) or not citations:
        raise RuntimeError("检索没有返回可核验的引用")
    if not any(ord(char) > 127 for char in source_body):
        raise RuntimeError("示例资料未包含 Unicode 多字节文本，无法验证字符偏移")

    for citation in citations:
        if citation.get("document_id") != document_id:
            raise RuntimeError("结果引用了本次导入资料之外的来源")
        if citation.get("title") != title:
            raise RuntimeError("引用标题与导入资料不一致")
        if not citation.get("citation_id") or not isinstance(citation.get("version"), int):
            raise RuntimeError("引用缺少 ID 或版本号")
        start, end = citation.get("start"), citation.get("end")
        quote = citation.get("quote")
        if (not isinstance(start, int) or not isinstance(end, int) or start < 0
                or end <= start or end > len(source_body) or not isinstance(quote, str)):
            raise RuntimeError("引用字符偏移无效")
        if source_body[start:end] != quote:
            raise RuntimeError("引用字符偏移未指向导入资料中的原文")

        source_url = citation.get("source_url")
        if not isinstance(source_url, str) or not source_url:
            raise RuntimeError("引用缺少原文阅读器链接")
        source_page, source_type = request(base_url, source_url)
        if (not source_type.startswith("text/html")
                or 'id="source-reader-dialog"' not in source_page.decode("utf-8")):
            raise RuntimeError("引用原文链接没有解析到阅读器页面")
        source_parameters = urllib.parse.parse_qs(urllib.parse.urlsplit(source_url).query)
        expected_parameters = {
            "document_id": [document_id],
            "read": ["1"],
            "version": [str(citation["version"])],
            "start": [str(start)],
            "end": [str(end)],
            "citation_id": [citation["citation_id"]],
            "source_digest": [citation["digest"]],
        }
        if source_parameters != expected_parameters:
            raise RuntimeError("引用原文链接没有保留正确的文档、版本或字符位置")

        version = json_request(
            base_url,
            f"/api/documents/{document_id}/versions/{citation['version']}",
        )
        if (version.get("document_id") != document_id or version.get("title") != title
                or version.get("body") != source_body or version.get("digest") != citation.get("digest")
                or version["body"][start:end] != quote):
            raise RuntimeError("引用没有匹配到正确的已保存文档版本和 Unicode 字符范围")
    return len(citations)


def run() -> int:
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    process = None
    source_body = SOURCE.read_text(encoding="utf-8").strip()
    with tempfile.TemporaryDirectory(prefix="answer-citations-smoke-") as run_dir:
        database = Path(run_dir) / "knowledge.sqlite3"
        try:
            process = start_app(database, port)
            imported = json_request(base_url, "/api/documents/import", "POST", {
                "files": [{
                    "filename": SOURCE.name,
                    "content_base64": base64.b64encode(SOURCE.read_bytes()).decode("ascii"),
                }],
            }).get("imported", [])
            if len(imported) != 1 or not imported[0].get("id"):
                raise RuntimeError("示例资料未按预期导入")
            document_id, title = imported[0]["id"], imported[0]["title"]

            result = json_request(base_url, "/api/search", "POST", {
                "query": QUERY,
                "document_ids": [document_id],
                "retrieval_method": "bm25",
                "mode": "local",
            })
            if (result.get("status") != "matched" or not result.get("answer", "").strip()
                    or result.get("model_called") is not False):
                raise RuntimeError("本地 BM25 检索未返回预期的无模型引用答案")
            citation_count = verify_citations(base_url, result, document_id, title, source_body)

            research_id = result.get("research_id")
            if not research_id:
                raise RuntimeError("搜索结果未返回持久化研究记录 ID")
            saved = json_request(base_url, f"/api/research/{research_id}")
            saved_ids = {item.get("citation_id") for item in saved.get("citations", [])}
            result_ids = {item.get("citation_id") for item in result["citations"]}
            if (saved.get("research_id") != research_id or saved.get("status") != "matched"
                    or saved.get("answer") != result["answer"] or saved_ids != result_ids
                    or saved.get("evidence_status") != "current"
                    or saved.get("stale_citation_count") != 0):
                raise RuntimeError("持久化研究记录与当前有效引用不一致")

            answer_body, answer_type = request(
                base_url,
                f"/api/research/{urllib.parse.quote(research_id, safe='')}/answer.md",
            )
            answer_path = Path(run_dir) / f"answer-{research_id}.md"
            answer_path.write_bytes(answer_body)
            if not answer_path.is_file() or answer_path.stat().st_size != len(answer_body):
                raise RuntimeError("单条回答 Markdown 导出未写入实际文件")
            answer_markdown = answer_path.read_text(encoding="utf-8")
            if (not answer_type.startswith("text/markdown")
                    or f"\n{QUERY}\n" not in answer_markdown
                    or f"\n{result['answer']}\n" not in answer_markdown
                    or answer_markdown.count("## 引用 ") != citation_count):
                raise RuntimeError("单条回答 Markdown 导出缺少准确的问题、回答或引用")
            citation_fields = (
                "citation_id", "document_id", "title", "version", "digest", "quote",
                "start", "end", "source_url",
            )
            saved_citations = {item.get("citation_id"): item for item in saved.get("citations", [])}
            for citation in result["citations"]:
                saved_citation = saved_citations.get(citation["citation_id"])
                if (saved_citation is None
                        or any(saved_citation.get(key) != citation.get(key) for key in citation_fields)):
                    raise RuntimeError("研究记录中的引用卡片数据与检索结果不一致")
                source_link = urllib.parse.urljoin(base_url, citation["source_url"])
                location = f"v{citation['version']} · 字符 {citation['start']}–{citation['end']}"
                source_line = f"来源：[{citation['title']}]({source_link}) · {location}"
                if (citation["title"] not in answer_markdown
                        or citation["quote"] not in answer_markdown
                        or source_line not in answer_markdown):
                    raise RuntimeError("单条回答 Markdown 未保留引用卡片的标题、原文、位置或来源链接")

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
                raise RuntimeError("显式限定资料的无命中检索未返回预期的证据不足响应")
        finally:
            stop_app(process)

    print(f"引用 HTTP 冒烟通过：导入 1 份资料，BM25 核验 {citation_count} 条 Unicode 引用，研究记录和实际 Markdown 文件导出有效，无命中请求正确返回证据不足。")
    return citation_count


def main() -> int:
    try:
        run()
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"引用 HTTP 冒烟失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
