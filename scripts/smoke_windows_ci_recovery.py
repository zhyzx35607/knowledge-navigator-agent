#!/usr/bin/env python3
"""Exercise the real HTTP search and citation flow used by Windows CI.

The smoke test deliberately starts Uvicorn in a child process and points it at
an isolated SQLite database.  Keeping this path free of test doubles catches
startup, UTF-8, persistence, and source-link regressions together.
"""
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
SOURCE = ROOT / "examples" / "研究方法.md"
QUERY = "研究闭环"
NO_HIT_PREFIX = "windows-ci-recovery-no-hit-"
LOCAL_ANSWER = "本地检索找到了以下原文片段。未调用语言模型，请结合来源阅读。"
NO_HIT_ANSWER = "所选文档内没有检索到证据，请调整关键词或范围。"


def configure_output_encoding() -> None:
    """Make Chinese diagnostics printable on Windows code-page streams."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


configure_output_encoding()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def endpoint(base_url: str, path: str) -> str:
    """Resolve both API-relative and absolute URLs returned by the server."""
    return urllib.parse.urljoin(base_url.rstrip("/") + "/", path)


def request(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict | None = None,
    timeout: float = 15,
) -> tuple[bytes, str, int]:
    data = None
    headers: dict[str, str] = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    call = urllib.request.Request(endpoint(base_url, path), data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(call, timeout=timeout) as response:
            return response.read(), response.headers.get_content_type(), response.status
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        suffix = f": {detail}" if isinstance(detail, str) and detail else ""
        raise RuntimeError(
            f"{method} {urllib.parse.urlsplit(path).path} 返回 HTTP {error.code}{suffix}"
        ) from None


def json_request(
    base_url: str,
    path: str,
    method: str = "GET",
    payload: dict | None = None,
    timeout: float = 15,
) -> dict:
    body, content_type, status = request(base_url, path, method, payload, timeout)
    if status < 200 or status >= 300 or "json" not in content_type:
        raise RuntimeError(f"{method} {path} 未返回 JSON（HTTP {status}，{content_type}）")
    try:
        value = json.loads(body)
    except ValueError as error:
        raise RuntimeError(f"{method} {path} 返回了无效 JSON") from error
    if not isinstance(value, dict):
        raise RuntimeError(f"{method} {path} 返回的 JSON 不是对象")
    return value


def stop_app(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def start_app(database: Path, port: int, log_path: Path) -> subprocess.Popen:
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(database)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    log_handle = log_path.open("w", encoding="utf-8")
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
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=environment,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
    )
    # The child inherited the descriptor.  Closing the parent's copy works on
    # both POSIX and Windows and lets the log be read after the child exits.
    log_handle.close()
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log = log_path.read_text(encoding="utf-8", errors="replace").strip()
            detail = f"\nUvicorn 日志：\n{log[-4000:]}" if log else ""
            raise RuntimeError(f"Uvicorn 在健康检查通过前退出{detail}")
        try:
            health = json_request(base_url, "/api/health", timeout=1)
            if health.get("status") == "ok":
                return process
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.2)
    stop_app(process)
    log = log_path.read_text(encoding="utf-8", errors="replace").strip()
    detail = f"\nUvicorn 日志：\n{log[-4000:]}" if log else ""
    raise RuntimeError(f"等待 Uvicorn 健康检查超时（60 秒）{detail}")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def verify_citations(
    base_url: str,
    result: dict,
    document_id: str,
    title: str,
    source_body: str,
) -> int:
    citations = result.get("citations")
    require(isinstance(citations, list) and citations, "正式 /api/search 没有返回来源引用")
    require(any(ord(char) > 127 for char in source_body), "示例资料没有 Unicode 文本")

    for citation in citations:
        require(isinstance(citation, dict), "来源引用不是对象")
        require(citation.get("document_id") == document_id, "引用超出了本次检索的文档范围")
        require(citation.get("title") == title, "引用标题与导入资料不一致")
        citation_id = citation.get("citation_id")
        version = citation.get("version")
        digest = citation.get("digest")
        require(
            isinstance(citation_id, str) and citation_id
            and isinstance(version, int) and not isinstance(version, bool)
            and isinstance(digest, str) and digest,
            "引用缺少 ID、版本或摘要指纹",
        )
        start, end, quote = citation.get("start"), citation.get("end"), citation.get("quote")
        require(
            isinstance(start, int) and not isinstance(start, bool)
            and isinstance(end, int) and not isinstance(end, bool)
            and 0 <= start < end <= len(source_body)
            and isinstance(quote, str) and source_body[start:end] == quote,
            "引用字符偏移没有指向导入资料中的原文",
        )

        source_url = citation.get("source_url")
        require(isinstance(source_url, str) and source_url, "引用缺少原文阅读器链接")
        parsed = urllib.parse.urlsplit(source_url)
        require(parsed.path == "/", "引用链接没有指向阅读器根页面")
        parameters = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        expected = {
            "document_id": [document_id],
            "read": ["1"],
            "version": [str(version)],
            "start": [str(start)],
            "end": [str(end)],
            "citation_id": [citation_id],
            "source_digest": [digest],
        }
        require(parameters == expected, "引用链接没有保留文档、版本、摘要或字符位置")

        reader, content_type, status = request(base_url, source_url)
        require(
            status == 200 and content_type.startswith("text/html")
            and 'id="source-reader-dialog"' in reader.decode("utf-8"),
            "引用链接没有返回来源阅读器页面",
        )

        version_result = json_request(
            base_url,
            f"/api/documents/{urllib.parse.quote(document_id, safe='')}/versions/{version}",
        )
        require(
            version_result.get("document_id") == document_id
            and version_result.get("title") == title
            and version_result.get("version") == version
            and version_result.get("digest") == digest
            and version_result.get("body") == source_body
            and version_result["body"][start:end] == quote,
            "引用没有匹配到保存的文档版本和 Unicode 字符范围",
        )
    return len(citations)


def run_smoke() -> dict[str, object]:
    source_bytes = SOURCE.read_bytes()
    source_body = source_bytes.decode("utf-8").strip()
    port = free_port()
    base_url = f"http://127.0.0.1:{port}"
    process: subprocess.Popen | None = None
    citation_count = 0

    with tempfile.TemporaryDirectory(prefix="windows-ci-recovery-") as run_dir:
        run_path = Path(run_dir)
        database = run_path / "knowledge.sqlite3"
        log_path = run_path / "uvicorn.log"
        try:
            process = start_app(database, port, log_path)
            imported = json_request(
                base_url,
                "/api/documents/import",
                "POST",
                {
                    "files": [{
                        "filename": SOURCE.name,
                        "content_base64": base64.b64encode(source_bytes).decode("ascii"),
                    }],
                },
            )
            items = imported.get("imported")
            require(imported.get("count") == 1 and isinstance(items, list) and len(items) == 1,
                    "示例资料没有按预期导入")
            document = items[0]
            document_id, title = document.get("id"), document.get("title")
            require(isinstance(document_id, str) and document_id and title == SOURCE.name,
                    "导入结果缺少文档 ID 或标题")

            result = json_request(
                base_url,
                "/api/search",
                "POST",
                {
                    "query": QUERY,
                    "document_ids": [document_id],
                    "retrieval_method": "bm25",
                    "mode": "local",
                },
            )
            retrieval = result.get("retrieval")
            require(
                result.get("status") == "matched"
                and result.get("answer") == LOCAL_ANSWER
                and result.get("model_called") is False
                and isinstance(retrieval, dict)
                and retrieval.get("requested") == "bm25"
                and result.get("scope_document_ids") == [document_id],
                "正式 /api/search 没有返回预期的 BM25 检索和本地回答",
            )
            citation_count = verify_citations(base_url, result, document_id, title, source_body)

            research_id = result.get("research_id")
            require(isinstance(research_id, str) and research_id, "检索结果缺少持久化研究记录 ID")
            saved = json_request(base_url, f"/api/research/{urllib.parse.quote(research_id, safe='')}")
            saved_citations = {item.get("citation_id") for item in saved.get("citations", [])}
            result_citations = {item.get("citation_id") for item in result["citations"]}
            require(
                saved.get("research_id") == research_id
                and saved.get("status") == "matched"
                and saved.get("answer") == result["answer"]
                and saved_citations == result_citations
                and saved.get("evidence_status") == "current"
                and saved.get("stale_citation_count") == 0,
                "SQLite 中的研究记录与检索回答或引用不一致",
            )

            answer_body, answer_type, status = request(
                base_url,
                f"/api/research/{urllib.parse.quote(research_id, safe='')}/answer.md",
            )
            answer_path = run_path / f"answer-{research_id}.md"
            answer_path.write_bytes(answer_body)
            answer_markdown = answer_path.read_text(encoding="utf-8")
            require(
                status == 200
                and answer_type.startswith("text/markdown")
                and f"\n{QUERY}\n" in answer_markdown
                and f"\n{LOCAL_ANSWER}\n" in answer_markdown
                and answer_markdown.count("## 引用 ") == citation_count,
                "回答 Markdown 导出缺少问题、回答或全部引用",
            )
            for citation in result["citations"]:
                source_link = urllib.parse.urljoin(base_url, citation["source_url"])
                location = f"v{citation['version']} · 字符 {citation['start']}–{citation['end']}"
                source_line = f"来源：[{citation['title']}]({source_link}) · {location}"
                require(
                    citation["title"] in answer_markdown
                    and citation["quote"] in answer_markdown
                    and source_line in answer_markdown,
                    "回答 Markdown 没有保留引用标题、原文、位置或阅读器链接",
                )

            no_hit = json_request(
                base_url,
                "/api/search",
                "POST",
                {
                    "query": NO_HIT_PREFIX + uuid.uuid4().hex,
                    "document_ids": [document_id],
                    "retrieval_method": "bm25",
                    "mode": "local",
                },
            )
            require(
                no_hit.get("status") == "not_found"
                and no_hit.get("answer") == NO_HIT_ANSWER
                and no_hit.get("citations") == []
                and no_hit.get("entries") == []
                and no_hit.get("model_called") is False,
                "无命中 /api/search 没有返回证据不足响应",
            )
            retrieval = result["retrieval"]
            sources = result["citations"]
            record = {
                "endpoint": "POST /api/search",
                "query": QUERY,
                "status": result["status"],
                "retrieval": {
                    "requested": retrieval.get("requested"),
                    "path": retrieval.get("path"),
                    "bm25_candidates": retrieval.get("bm25_candidates"),
                    "result_count": len(sources),
                },
                "answer": result["answer"],
                "results": [
                    {
                        "title": citation["title"],
                        "version": citation["version"],
                        "excerpt": citation["quote"],
                    }
                    for citation in sources
                ],
                "sources": [
                    {
                        "title": citation["title"],
                        "version": citation["version"],
                        "characters": f"{citation['start']}–{citation['end']}",
                        "reader_verified": True,
                    }
                    for citation in sources
                ],
                "no_hit_status": no_hit["status"],
            }
        finally:
            stop_app(process)

    return {"imported": 1, "citations": citation_count, "record": record}


def main() -> int:
    try:
        outcome = run_smoke()
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"Windows CI 恢复冒烟失败：{error}", file=sys.stderr)
        return 1
    print(
        f"Windows CI 恢复冒烟通过：真实 Uvicorn/SQLite 导入 {outcome['imported']} 份资料，"
        f"正式 /api/search 返回回答并核验 {outcome['citations']} 条 Unicode 来源引用，"
        "阅读器链接、研究持久化、Markdown 导出和无命中响应均有效。"
    )
    print("端到端问答记录：")
    print(json.dumps(outcome["record"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
