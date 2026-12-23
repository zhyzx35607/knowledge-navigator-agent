#!/usr/bin/env python3
"""Verify answer cards through real import/search HTTP APIs without changing fixtures."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCES = ROOT / "examples" / "source_cards"
MULTI_QUERY = "样本交接"
REPEATED_QUERY = "探头校准"
MISSING_PAGE_QUERY = "入口闸门"
MISSING_ORIGINAL_PAGE_MARKER = "来源定位：不可用"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def fixture_hashes() -> dict[str, str]:
    return {
        str(path.relative_to(SOURCES)): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(SOURCES.rglob("*")) if path.is_file()
    }


def json_request(base_url: str, path: str, method: str = "GET",
                 payload: dict | None = None, expected_status: int = 200):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    call = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(call, timeout=20) as response:
            require(response.status == expected_status,
                    f"{method} {path} 返回 {response.status}，预期 {expected_status}")
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        detail = error.read().decode("utf-8", errors="replace")[:2000]
        raise RuntimeError(f"{method} {path} 返回 HTTP {error.code}：{detail}") from None


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def stop_app(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def start_app(run_directory: Path, database: Path, port: int, log) -> subprocess.Popen:
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(database)
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["TMPDIR"] = str(run_directory)
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT), environment.get("PYTHONPATH", "")])
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=run_directory, env=environment, stdout=log, stderr=subprocess.STDOUT,
    )
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            require(process.poll() is None, "Uvicorn 在健康检查通过前退出")
            try:
                if json_request(f"http://127.0.0.1:{port}", "/api/health").get("status") == "ok":
                    require(database.is_file(), "应用没有在临时目录创建隔离数据库")
                    return process
            except (OSError, RuntimeError, ValueError):
                pass
            time.sleep(0.2)
        raise RuntimeError("等待应用健康检查超时（60 秒）")
    except BaseException:
        stop_app(process)
        raise


def search(base_url: str, query: str, document_ids: list[str], answer_card: bool = True) -> dict:
    payload = {
        "query": query, "document_ids": document_ids,
        "retrieval_method": "bm25", "mode": "local",
    }
    if answer_card:
        payload["output_format"] = "answer_card"
    result = json_request(base_url, "/api/search", "POST", payload)
    require(isinstance(result, dict), "搜索响应不是 JSON 对象")
    require(result.get("model_called") is False, "本地答案卡检索调用了语言模型")
    require(set(result.get("scope_document_ids", [])) == set(document_ids), "检索资料范围发生变化")
    return result


def card_sections(result: dict, query: str) -> tuple[str, str, str]:
    card = result.get("answer_card_markdown")
    require(isinstance(card, str) and card.startswith("# 答案卡\n"), "搜索没有返回 Markdown 答案卡")
    sections = re.split(r"(?m)^## (问题|结论|来源与证据)\n", card)
    require(len(sections) == 7 and sections[1::2] == ["问题", "结论", "来源与证据"],
            "答案卡缺少问题、结论或来源与证据区域")
    require(query in sections[2], "问题区域没有保留本次完整问题")
    conclusion = re.sub(r"(?m)^`{3,}(?:text)?[ \t]*$", "", sections[4]).strip()
    require(conclusion, "答案卡结论为空")
    return card, sections[4], sections[6]


def verify_matched(base_url: str, query: str, result: dict, documents: dict,
                   version_cache: dict) -> tuple[str, dict[str, int]]:
    require(result.get("status") == "matched", f"{query} 没有命中示例资料")
    card, conclusion, evidence = card_sections(result, query)
    require(query in conclusion, f"{query} 的结论没有包含检索主题的实际证据")
    citations = result.get("citations")
    require(isinstance(citations, list) and citations, "匹配结果没有可核验的原文引用")
    grouped = {}
    for citation in citations:
        document_id = citation.get("document_id")
        require(document_id in documents, "答案卡引用了本次导入范围之外的资料")
        grouped.setdefault(document_id, []).append(citation)

    source_blocks = re.split(r"(?m)^### 来源 \d+\n", evidence)
    require(len(source_blocks) - 1 == len(grouped), "同一来源没有合并，或答案卡遗漏了来源")
    require(evidence.count("文件/标题：") == len(grouped), "来源名称重复或缺失")
    for source_index, (document_id, source_citations) in enumerate(grouped.items(), 1):
        document = documents[document_id]
        block = source_blocks[source_index]
        require(f"### 来源 {source_index}\n" in evidence, "来源编号不连续")
        require(document["title"] in block, "来源区域没有保留原始文件名或标题")
        excerpts = re.findall(r"(?m)^摘录 (\d+) · 定位：(.+)$", block)
        require(len(excerpts) == len(source_citations), "合并来源后遗漏或重复了原文摘录")
        for excerpt_index, citation in enumerate(source_citations, 1):
            require(citation.get("title") == document["title"], "引用标题与导入文件名不一致")
            quote = citation.get("quote")
            start, end = citation.get("start"), citation.get("end")
            require(isinstance(quote, str) and quote and quote in block, "卡片没有逐字保留引用原文")
            require(type(start) is int and type(end) is int
                    and 0 <= start < end <= len(document["body"]), "引用字符范围无效")
            require(document["body"][start:end] == quote, "引用偏移没有定位到示例资料的精确原文")
            require(excerpts[excerpt_index - 1] == (str(excerpt_index), f"字符 {start}–{end}"),
                    "卡片没有使用真实字符定位，或猜测了原件页码/章节")
            version = citation.get("version")
            require(type(version) is int and version > 0, "引用缺少有效的来源版本")
            cache_key = (document_id, version)
            if cache_key not in version_cache:
                version_cache[cache_key] = json_request(
                    base_url, f"/api/documents/{document_id}/versions/{version}",
                )
            saved = version_cache[cache_key]
            require(saved.get("body") == document["body"]
                    and saved.get("digest") == citation.get("digest")
                    and saved.get("title") == document["title"],
                    "HTTP 返回的来源版本与导入资料或引用摘要不一致")
    return card, {document_id: len(items) for document_id, items in grouped.items()}


def verify_no_match(result: dict, query: str, documents: dict) -> str:
    require(result.get("status") == "not_found" and result.get("citations") == [],
            "无匹配检索返回了结论证据或虚构引用")
    card, conclusion, evidence = card_sections(result, query)
    require("未检索到匹配内容" in conclusion and "无匹配来源" in evidence,
            "无匹配卡片没有给出清晰的无结果提示")
    require("### 来源 " not in evidence and "摘录 " not in evidence,
            "无匹配卡片生成了来源或摘录")
    require(all(document["title"] not in card for document in documents.values()),
            "无匹配卡片残留了其他检索的来源")
    return card


def run() -> int:
    require(SOURCES.is_dir(), f"示例资料目录不存在：{SOURCES}")
    sources = {path.name: path.read_bytes() for path in sorted(SOURCES.glob("*.md"))
               if path.name.lower() != "readme.md"}
    require(bool(sources), "examples/source_cards/ 中没有可导入的 Markdown 资料")
    source_bodies = {name: content.decode("utf-8-sig").strip() for name, content in sources.items()}
    multiple_names = {name for name, body in source_bodies.items() if MULTI_QUERY in body}
    repeated_names = {name for name, body in source_bodies.items() if body.count(REPEATED_QUERY) >= 3}
    missing_page_names = {name for name, body in source_bodies.items()
                          if MISSING_ORIGINAL_PAGE_MARKER in body}
    require(len(multiple_names) >= 2, "示例资料不能覆盖多来源命中")
    require(len(repeated_names) == 1, "示例资料不能唯一覆盖同源多段命中")
    require(len(missing_page_names) == 1, "示例资料缺少唯一的原件页码不可用案例")
    before_hashes = fixture_hashes()
    summary = {}
    try:
        with tempfile.TemporaryDirectory(prefix="knowledge-source-cards-") as temporary:
            run_directory = Path(temporary).resolve()
            database = run_directory / "knowledge.sqlite3"
            process = None
            with (run_directory / "uvicorn.log").open("w+", encoding="utf-8") as log:
                try:
                    port = free_port()
                    process = start_app(run_directory, database, port, log)
                    base_url = f"http://127.0.0.1:{port}"
                    imported = json_request(base_url, "/api/documents/import", "POST", {
                        "files": [{"filename": name,
                                   "content_base64": base64.b64encode(content).decode("ascii")}
                                  for name, content in sources.items()],
                    }, expected_status=201)
                    items = imported.get("imported", [])
                    require(imported.get("count") == len(sources) == len(items), "示例资料未完整导入")
                    require({item.get("title") for item in items} == set(sources), "导入结果文件名不完整")
                    documents = {item["id"]: {**item, "body": source_bodies[item["title"]]} for item in items}
                    require(len(documents) == len(sources), "导入结果缺少唯一文档 ID")
                    document_ids = list(documents)
                    version_cache = {}
                    cards = {}

                    standard = search(base_url, MULTI_QUERY, document_ids, answer_card=False)
                    require("answer_card_markdown" not in standard, "默认检索被强制切换为答案卡")
                    multiple = search(base_url, MULTI_QUERY, document_ids)
                    cards["multiple_sources"], multiple_counts = verify_matched(
                        base_url, MULTI_QUERY, multiple, documents, version_cache,
                    )
                    require(multiple.get("citations") == standard.get("citations"),
                            "答案卡输出模式改变了原有检索引用")
                    require(multiple_names <= {documents[document_id]["title"] for document_id in multiple_counts},
                            "多来源检索没有覆盖所有相关示例资料")

                    repeated_ids = [document_id for document_id, document in documents.items()
                                    if document["title"] in repeated_names]
                    repeated = search(base_url, REPEATED_QUERY, repeated_ids)
                    cards["repeated_source"], repeated_counts = verify_matched(
                        base_url, REPEATED_QUERY, repeated, documents, version_cache,
                    )
                    require(len(repeated_counts) == 1 and sum(repeated_counts.values()) >= 2,
                            "同一来源的多段摘录没有实际命中并合并")

                    missing_ids = [document_id for document_id, document in documents.items()
                                   if document["title"] in missing_page_names]
                    missing_page = search(base_url, MISSING_PAGE_QUERY, missing_ids)
                    cards["missing_original_page"], _ = verify_matched(
                        base_url, MISSING_PAGE_QUERY, missing_page, documents, version_cache,
                    )
                    require(any(MISSING_PAGE_QUERY in citation["quote"]
                                for citation in missing_page["citations"]),
                            "缺页码案例没有引用入口闸门的实际巡查文字")

                    no_match_query = "unmatched_source_card_" + uuid.uuid4().hex
                    no_match = search(base_url, no_match_query, document_ids)
                    cards["no_match"] = verify_no_match(no_match, no_match_query, documents)
                    for name, card in cards.items():
                        (run_directory / f"{name}.md").write_text(card, encoding="utf-8")
                    summary = {
                        "status": "ok", "transport": "real uvicorn HTTP",
                        "imported_files": len(documents), "search_requests": 5,
                        "matched_sources": len(multiple_counts),
                        "merged_excerpts": sum(repeated_counts.values()),
                        "no_match": "verified",
                        "missing_original_page": "verified; real character offsets preserved",
                        "missing_all_locators": "not exercised: normal import/search always return character offsets",
                        "temporary_runtime": True,
                    }
                except Exception:
                    stop_app(process)
                    log.flush()
                    log.seek(0)
                    server_log = log.read().strip()
                    if server_log:
                        print("Uvicorn 日志：\n" + server_log[-8000:], file=sys.stderr)
                    raise
                finally:
                    stop_app(process)
    finally:
        require(fixture_hashes() == before_hashes, "冒烟运行修改了 examples/source_cards/ 的源资料")
    summary["fixtures_unchanged"] = True
    summary["fixture_sha256"] = before_hashes
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except (OSError, RuntimeError, ValueError) as error:
        print(f"FAIL: {error}", file=sys.stderr)
        raise SystemExit(1) from None
