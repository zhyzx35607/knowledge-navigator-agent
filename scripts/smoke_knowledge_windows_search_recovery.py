#!/usr/bin/env python3
"""通过真实 HTTP 恢复路径核验 Windows 中文资料搜索和来源链接。"""
from __future__ import annotations

import base64
import hashlib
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
QUERY = "蓝杉编号九一七"
TXT_NAME = "脱敏检索记录.txt"
MD_NAME = "脱敏检索说明.md"
TXT_BODY = (
    "脱敏检索记录\n"
    "本次回归只保存去标识化字段。\n"
    "唯一短语：蓝杉编号九一七\n"
    "检索结果应保留 Unicode 字符偏移并回链到原文。"
)
MD_BODY = (
    "# 脱敏检索说明\n\n"
    "该说明文件用于验证批量导入与本地搜索。\n\n"
    "它不含目标短语，避免形成第二个命中来源。"
)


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
            f"{method} {urllib.parse.urlsplit(path).path} 返回 HTTP {error.code}{suffix}"
        ) from None


def json_request(base_url: str, path: str, method: str = "GET",
                 payload: dict | None = None) -> dict:
    body, _ = request(base_url, path, method, payload)
    result = json.loads(body)
    if not isinstance(result, dict):
        raise TypeError(f"{path} 返回的 JSON 不是对象")
    return result


def available_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def stop_app(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
    except ProcessLookupError:
        return
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        try:
            process.kill()
        except ProcessLookupError:
            return
        process.wait(timeout=10)


def start_app(database: Path, port: int) -> subprocess.Popen:
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(database)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT,
        env=environment,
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
        except (OSError, RuntimeError, ValueError, TypeError):
            time.sleep(0.2)
    stop_app(process)
    raise RuntimeError("等待应用健康检查超时（60 秒）")


def verify_citation(base_url: str, citation: dict, document_id: str,
                    title: str, source_body: str, digest: str) -> dict[str, object]:
    citation_id = citation.get("citation_id")
    if not isinstance(citation_id, str) or not citation_id:
        raise RuntimeError("引用缺少 citation ID")
    if citation.get("document_id") != document_id or citation.get("title") != title:
        raise RuntimeError("引用标题或文档 ID 与本次导入资料不一致")

    version = citation.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise RuntimeError("引用版本号无效")
    if citation.get("digest") != digest:
        raise RuntimeError("引用 digest 与本地导入正文不一致")
    quote = citation.get("quote")
    if not isinstance(quote, str) or QUERY not in quote:
        raise RuntimeError("命中引用没有保留唯一中文短语")

    start, end = citation.get("start"), citation.get("end")
    if (isinstance(start, bool) or not isinstance(start, int)
            or isinstance(end, bool) or not isinstance(end, int)
            or start < 0 or end <= start or end > len(source_body)):
        raise RuntimeError("引用字符偏移无效")
    if source_body[start:end] != quote:
        raise RuntimeError("引用字符偏移未指向本地临时文件正文")

    source_url = citation.get("source_url")
    if not isinstance(source_url, str) or not source_url:
        raise RuntimeError("引用缺少来源阅读器链接")
    parsed_url = urllib.parse.urlsplit(source_url)
    if parsed_url.scheme or parsed_url.netloc or parsed_url.path != "/":
        raise RuntimeError("来源链接不是根路径阅读器链接")
    expected_parameters = {
        "document_id": [document_id],
        "read": ["1"],
        "version": [str(version)],
        "start": [str(start)],
        "end": [str(end)],
        "citation_id": [citation_id],
        "source_digest": [digest],
    }
    if urllib.parse.parse_qs(parsed_url.query, keep_blank_values=True) != expected_parameters:
        raise RuntimeError("来源链接没有保留正确的文档、版本、digest 或字符偏移")

    source_page, source_type = request(base_url, source_url)
    if (not source_type.startswith("text/html")
            or 'id="source-reader-dialog"' not in source_page.decode("utf-8")):
        raise RuntimeError("来源链接没有返回包含 source-reader-dialog 的 HTML 阅读器页面")

    version_response = json_request(
        base_url,
        f"/api/documents/{urllib.parse.quote(document_id, safe='')}/versions/{version}",
    )
    if (version_response.get("document_id") != document_id
            or version_response.get("title") != title
            or version_response.get("version") != version
            or version_response.get("digest") != digest
            or version_response.get("body") != source_body
            or version_response["body"][start:end] != quote):
        raise RuntimeError("版本接口正文或 Unicode 字符切片与本地导入内容不一致")
    return {
        "citation_id": citation_id,
        "document_id": document_id,
        "title": title,
        "version": version,
        "quote": quote,
        "start": start,
        "end": end,
        "digest": digest,
        "source_url": source_url,
        "reader_html_checked": True,
        "version_body_checked": True,
    }


def run() -> int:
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    process = None
    with tempfile.TemporaryDirectory(prefix="knowledge-windows-search-recovery-") as run_dir:
        workspace = Path(run_dir)
        txt_path = workspace / TXT_NAME
        md_path = workspace / MD_NAME
        txt_path.write_text(TXT_BODY, encoding="utf-8", newline="\r\n")
        md_path.write_text(MD_BODY, encoding="utf-8", newline="\n")
        source_paths = (txt_path, md_path)
        source_body = txt_path.read_bytes().decode("utf-8")
        if source_body.count(QUERY) != 1 or QUERY in md_path.read_text(encoding="utf-8"):
            raise RuntimeError("临时脱敏资料没有保持唯一中文检索短语")
        digest = hashlib.sha256(source_body.encode("utf-8")).hexdigest()
        database = workspace / "knowledge.sqlite3"
        try:
            process = start_app(database, port)
            files = [{
                "filename": path.name,
                "content_base64": base64.b64encode(path.read_bytes()).decode("ascii"),
            } for path in source_paths]
            imported_response = json_request(base_url, "/api/documents/import", "POST",
                                             {"files": files})
            imported = imported_response.get("imported")
            if imported_response.get("count") != 2 or not isinstance(imported, list) \
                    or len(imported) != 2:
                raise RuntimeError("中文脱敏资料没有按预期导入两份")
            if any(not isinstance(item, dict) or not item.get("id") for item in imported):
                raise RuntimeError("导入响应缺少文档 ID")
            by_title = {item.get("title"): item for item in imported}
            if set(by_title) != {TXT_NAME, MD_NAME}:
                raise RuntimeError("导入响应没有保留两个中文文件名")
            target = by_title[TXT_NAME]
            document_id, title = target["id"], target["title"]

            result = json_request(base_url, "/api/search", "POST", {
                "query": QUERY,
                "document_ids": [document_id],
                "mode": "local",
                "retrieval_method": "bm25",
            })
            if (result.get("status") != "matched"
                    or result.get("model_called") is not False
                    or result.get("scope_document_ids") != [document_id]):
                raise RuntimeError("本地 BM25 检索没有返回预期的限定范围命中")
            retrieval = result.get("retrieval")
            if not isinstance(retrieval, dict) or retrieval.get("path") != "bm25":
                raise RuntimeError("本地检索没有采用 BM25 路径")
            citations = result.get("citations")
            if not isinstance(citations, list) or len(citations) != 1:
                raise RuntimeError("本地 BM25 检索没有返回唯一引用")
            citation_details = verify_citation(
                base_url, citations[0], document_id, title, source_body, digest,
            )
        finally:
            stop_app(process)

    imported_ids = {item["title"]: item["id"] for item in imported}
    print("知识库 Windows 搜索恢复冒烟通过：完整结束日志")
    print(f"temporary_directory={workspace}")
    print(f"files=[{TXT_NAME}, {MD_NAME}]")
    print(f"imported_count={len(imported)}")
    print(f"imported_document_ids={json.dumps(imported_ids, ensure_ascii=False, sort_keys=True)}")
    print(f"query={QUERY}")
    print(f"search_status={result['status']}")
    print(f"retrieval_path={retrieval['path']}")
    print(f"model_called={result['model_called']}")
    print(f"scope_document_ids={result['scope_document_ids']}")
    print(f"citation_id={citation_details['citation_id']}")
    print(f"citation_document_id={citation_details['document_id']}")
    print(f"citation_title={citation_details['title']}")
    print(f"citation_version={citation_details['version']}")
    print(f"hit_text={citation_details['quote']}")
    print(f"quote={citation_details['quote']}")
    print(f"start={citation_details['start']}")
    print(f"end={citation_details['end']}")
    print(f"digest_sha256={citation_details['digest']}")
    print(f"source_url={citation_details['source_url']}")
    print(f"reader_html_checked={citation_details['reader_html_checked']}")
    print(f"version_body_checked={citation_details['version_body_checked']}")
    return 0


def main() -> int:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    try:
        return run()
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"知识库 Windows 搜索恢复冒烟失败：{error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
