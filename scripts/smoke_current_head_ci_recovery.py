#!/usr/bin/env python3
"""通过真实 HTTP 导入指定本地资料，验证跨资料查找。"""
from __future__ import annotations

import argparse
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
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
MAX_DOCUMENTS = 20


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
        suffix = f"，{detail}" if detail else ""
        raise RuntimeError(
            f"{method} {urllib.parse.urlsplit(path).path} 返回 HTTP {error.code}{suffix}"
        ) from None


def json_request(base_url: str, path: str, method: str = "GET",
                 payload: dict | None = None) -> dict:
    body, _ = request(base_url, path, method, payload)
    return json.loads(body)


def available_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_app(database: Path, port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["KNOWLEDGE_DB"] = str(database)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with (database.parent / "uvicorn.log").open("w+", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
             "--port", str(port), "--log-level", "warning"],
            cwd=ROOT,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        deadline = time.monotonic() + 60
        failure = "等待应用健康检查超时（60 秒）"
        while time.monotonic() < deadline:
            if process.poll() is not None:
                failure = f"Uvicorn 在健康检查通过前退出，退出码 {process.returncode}"
                break
            try:
                health = json_request(base_url, "/api/health")
                if health.get("status") == "ok":
                    return process
            except (OSError, RuntimeError, ValueError):
                time.sleep(0.2)
        stop_app(process)
        log.seek(0)
        raise RuntimeError(f"{failure}\n{log.read().strip()}")


def stop_app(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def load_sources(paths: list[Path], query: str) -> list[dict]:
    if len(paths) < 2:
        raise RuntimeError("请传入至少两份本地 Markdown 或 TXT 资料，第一份为当前来源")
    if len(paths) > MAX_DOCUMENTS:
        raise RuntimeError(f"每次最多导入 {MAX_DOCUMENTS} 份来源资料")
    if not query or len(query) > 200:
        raise RuntimeError("查询词去除首尾空白后须为 1–200 个字符")

    sources = []
    seen_paths = set()
    seen_filenames = set()
    total_bytes = 0
    for path in paths:
        resolved = path.expanduser().resolve()
        if resolved in seen_paths:
            raise RuntimeError(f"来源路径重复（{path}）")
        seen_paths.add(resolved)
        if resolved.suffix.lower() not in {".md", ".txt"}:
            raise RuntimeError(f"来源须为 Markdown 或 TXT 文件（{path}）")
        if not resolved.is_file():
            raise RuntimeError(f"来源文件不存在（{path}）")
        filename = resolved.name
        if len(filename) > 120:
            raise RuntimeError(f"文件名超过 120 个字符（{filename}）")
        if filename.casefold() in seen_filenames:
            raise RuntimeError(f"来源文件名须唯一（{filename}）")
        seen_filenames.add(filename.casefold())
        content = resolved.read_bytes()
        if len(content) > MAX_FILE_BYTES:
            raise RuntimeError(f"来源超过单文件 256 KiB 的导入上限（{path}）")
        total_bytes += len(content)
        if total_bytes > MAX_TOTAL_BYTES:
            raise RuntimeError("来源资料超过总计 2 MiB 的导入上限")
        try:
            body = content.decode("utf-8-sig").strip()
        except UnicodeDecodeError:
            raise RuntimeError(f"来源须为 UTF-8 文本（{path}）") from None
        if not body or len(body) > 80000 or "\0" in body:
            raise RuntimeError(f"来源须为 1–80,000 个字符且不含 NUL（{path}）")
        sources.append({"path": resolved, "filename": filename, "content": content,
                        "body": body})

    if query not in sources[0]["body"]:
        raise RuntimeError(f"当前来源未包含查询词（{sources[0]['path']}）")
    if not any(query in source["body"] for source in sources[1:]):
        raise RuntimeError("至少一份其他来源也须包含查询词")
    return sources


def import_sources(base_url: str, sources: list[dict]) -> None:
    for index, source in enumerate(sources, start=1):
        collection = json_request(base_url, "/api/collections", "POST", {
            "name": f"本地回放来源 {index}",
        })
        source["collection_id"] = collection["id"]
        result = json_request(base_url, "/api/documents/import", "POST", {
            "collection_id": collection["id"],
            "files": [{
                "filename": source["filename"],
                "content_base64": base64.b64encode(source["content"]).decode("ascii"),
            }],
        })
        imported = result.get("imported", [])
        if result.get("count") != 1 or len(imported) != 1:
            raise RuntimeError(f"应用未导入指定来源（{source['filename']}）")
        source["document"] = imported[0]


def verify_matches(base_url: str, result: dict, sources: list[dict],
                   query: str) -> tuple[int, set[str]]:
    matches = result.get("exact_matches")
    if not isinstance(matches, list) or not matches:
        raise RuntimeError("跨资料查找未返回精确匹配")
    current_id = sources[0]["document"]["id"]
    by_id = {source["document"]["id"]: source for source in sources}
    matched_ids = set()
    for match in matches:
        document_id = match.get("document_id")
        source = by_id.get(document_id)
        if source is None:
            raise RuntimeError("查找结果包含本次隔离导入范围外的资料")
        if document_id == current_id:
            raise RuntimeError("跨资料查找返回了当前来源")
        matched_ids.add(document_id)
        body = source["body"]
        start, end = match["start"], match["end"]
        if (not isinstance(start, int) or not isinstance(end, int) or
                body[start:end] != query or match.get("quote") != query):
            raise RuntimeError(f"匹配偏移未指向对应原文（{source['filename']}）")
        left, right = max(0, start - 90), min(len(body), end + 90)
        if (match.get("before") != body[left:start] or
                match.get("after") != body[end:right] or
                match.get("context") != body[left:right]):
            raise RuntimeError(f"匹配上下文与原文不符（{source['filename']}）")
        document = source["document"]
        if match.get("title") != document["title"] or match.get("match_type") != "exact":
            raise RuntimeError("查找结果的标题或匹配类型有误")

        parsed = urllib.parse.urlsplit(match["source_url"])
        params = urllib.parse.parse_qs(parsed.query)
        expected = {
            "document_id": document_id,
            "read": "1",
            "version": str(match["version"]),
            "start": str(start),
            "end": str(end),
        }
        if parsed.path != "/" or any(params.get(key) != [value]
                                      for key, value in expected.items()):
            raise RuntimeError("来源链接缺少对应的阅读器、版本或偏移参数")

        version = json_request(
            base_url, f"/api/documents/{document_id}/versions/{match['version']}"
        )
        if (version.get("body") != body or version.get("title") != document["title"] or
                version["body"][start:end] != query):
            raise RuntimeError("来源链接指向的已保存版本或偏移有误")
        page, content_type = request(base_url, match["source_url"])
        if content_type != "text/html" or b'id="reading-body"' not in page:
            raise RuntimeError("来源链接未返回阅读器页面")
    return len(matches), matched_ids


def run(paths: list[Path], query: str) -> tuple[int, int]:
    query = query.strip()
    sources = load_sources(paths, query)
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    process = None
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser()
    if not temp_root.is_dir():
        raise RuntimeError(f"TMPDIR 目录不存在（{temp_root}）")
    with tempfile.TemporaryDirectory(prefix="knowledge-navigator-ci-recovery-",
                                     dir=temp_root) as run_dir:
        database = Path(run_dir) / "knowledge.sqlite3"
        try:
            process = start_app(database, port)
            import_sources(base_url, sources)
            result = json_request(base_url, "/api/cross-source-lookup", "POST", {
                "query": query,
                "current_document_id": sources[0]["document"]["id"],
                "scope": "all",
            })
            checked, matched_ids = verify_matches(base_url, result, sources, query)
            # 全库查询最多返回 20 条，高频来源可能挤掉其他来源，按独立集合补查。
            for source in sources[1:]:
                if query in source["body"] and source["document"]["id"] not in matched_ids:
                    result = json_request(base_url, "/api/cross-source-lookup", "POST", {
                        "query": query,
                        "current_document_id": sources[0]["document"]["id"],
                        "scope": "collection",
                        "collection_id": source["collection_id"],
                    })
                    source_checked, source_ids = verify_matches(
                        base_url, result, [sources[0], source], query
                    )
                    checked += source_checked
                    matched_ids.update(source_ids)
        finally:
            stop_app(process)
    return len(sources), checked


def main() -> int:
    parser = argparse.ArgumentParser(
        description="将指定本地 Markdown/TXT 资料导入隔离数据库，通过真实 HTTP 验证跨资料查找。"
    )
    parser.add_argument("--query", required=True,
                        help="当前来源与至少一份其他来源共有的原文，自动去除首尾空白")
    parser.add_argument("sources", nargs="+", type=Path,
                        help="本地 Markdown/TXT 文件，第一份为当前来源")
    try:
        args = parser.parse_args()
        source_count, match_count = run(args.sources, args.query)
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"当前代码跨资料查找冒烟失败，{error}", file=sys.stderr)
        return 1
    print(f"当前代码跨资料查找冒烟通过，已导入 {source_count} 份本地资料，"
          f"覆盖每份预期命中来源，核对 {match_count} 条精确匹配的原文、上下文、"
          "资料版本、阅读器链接与字符偏移。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
