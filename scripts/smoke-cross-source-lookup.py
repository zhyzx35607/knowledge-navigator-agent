#!/usr/bin/env python3
"""通过隔离数据库和真实 Uvicorn HTTP 服务验证跨资料查找。"""
from __future__ import annotations

import base64
import argparse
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
    ("软件变更与测试记录.md", "当前资料", ["studio"]),
    ("湿地样点与数据复核.md", "湿地资料", ["journal"]),
    ("档案扫描与版本溯源.md", "档案资料", ["learning"]),
)
QUERY = "证据链"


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
                 payload: dict | None = None):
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
            health = json_request(base_url, "/api/health")
            if health.get("status") == "ok":
                return process
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.2)
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)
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


def create_collection(base_url: str, name: str) -> str:
    return json_request(base_url, "/api/collections", "POST", {"name": name})["id"]


def import_source(base_url: str, filename: str, collection_id: str,
                  entry_ids: list[str]) -> dict:
    content = (EXAMPLES / filename).read_bytes()
    result = json_request(base_url, "/api/documents/import", "POST", {
        "files": [{
            "filename": filename,
            "content_base64": base64.b64encode(content).decode("ascii"),
        }],
        "collection_id": collection_id,
        "entry_ids": entry_ids,
    })
    imported = result.get("imported", [])
    if result.get("count") != 1 or len(imported) != 1:
        raise RuntimeError(f"资料未按预期导入：{filename}")
    return imported[0]


def lookup(base_url: str, current_id: str, **scope) -> dict:
    return json_request(base_url, "/api/cross-source-lookup", "POST", {
        "query": QUERY,
        "current_document_id": current_id,
        **scope,
    })


def verify_source_evidence(base_url: str, result: dict, bodies: dict[str, str],
                           titles: dict[str, str]) -> int:
    matches = result.get("exact_matches")
    if not isinstance(matches, list) or not matches:
        raise RuntimeError("预期的精确原文匹配为空")
    count = 0
    for match in matches:
        document_id = match["document_id"]
        if document_id not in bodies:
            raise RuntimeError(f"结果引用了本次导入资料之外的来源：{document_id}")
        body = bodies[document_id]
        start, end = match["start"], match["end"]
        if body[start:end] != QUERY or match["quote"] != body[start:end]:
            raise RuntimeError(f"匹配偏移没有指向原文术语：{match.get('title')}")
        left, right = max(0, start - 90), min(len(body), end + 90)
        expected_before, expected_after = body[left:start], body[end:right]
        if (match["before"] != expected_before or match["after"] != expected_after
                or match["context"] != body[left:right]):
            raise RuntimeError(f"结果上下文与源文不一致：{match.get('title')}")
        if match["title"] != titles[document_id] or match["match_type"] != "exact":
            raise RuntimeError("结果标题或精确匹配类型不正确")

        parsed = urllib.parse.urlsplit(match["source_url"])
        params = urllib.parse.parse_qs(parsed.query)
        if parsed.path != "/" or params.get("read") != ["1"]:
            raise RuntimeError("结果链接没有通过 read=1 打开阅读器")
        if (params.get("document_id") != [document_id]
                or params.get("version") != [str(match["version"])]
                or params.get("start") != [str(start)]
                or params.get("end") != [str(end)]):
            raise RuntimeError("结果链接没有携带来源版本和精确字符偏移")

        version = json_request(base_url, f"/api/documents/{document_id}/versions/{match['version']}")
        if (version.get("body") != body or version.get("title") != titles[document_id]
                or version["body"][start:end] != QUERY):
            raise RuntimeError("结果链接指向的已保存版本或定位偏移不正确")
        count += 1
    return count


def run(browser: bool = False) -> None:
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    process = None
    with tempfile.TemporaryDirectory(prefix="cross-source-lookup-smoke-") as run_dir:
        database = Path(run_dir) / "knowledge.sqlite3"
        try:
            process = start_app(database, port)
            collection_ids = {name: create_collection(base_url, name) for _, name, _ in SOURCES}
            imported = {
                filename: import_source(base_url, filename, collection_ids[collection], entries)
                for filename, collection, entries in SOURCES
            }
            current = imported[SOURCES[0][0]]
            other_sources = [imported[filename] for filename, _, _ in SOURCES[1:]]
            bodies = {item["id"]: (EXAMPLES / filename).read_text(encoding="utf-8").strip()
                      for filename, _, _ in SOURCES for item in [imported[filename]]}
            titles = {item["id"]: item["title"] for item in imported.values()}

            all_result = lookup(base_url, current["id"], scope="all")
            all_ids = {item["document_id"] for item in all_result["exact_matches"]}
            if current["id"] in all_ids:
                raise RuntimeError("默认范围没有排除当前资料")
            other_ids = {item["id"] for item in other_sources}
            if not other_ids <= all_ids:
                raise RuntimeError("全部资料范围没有找到另外两份示例资料")
            checked = verify_source_evidence(base_url, all_result, bodies, titles)

            project_results = {}
            for entry_id in ("journal", "learning"):
                result = lookup(base_url, current["id"], scope="project", entry_ids=[entry_id])
                ids = {item["document_id"] for item in result["exact_matches"]}
                project_results[entry_id] = ids
            wetland_id = imported[SOURCES[1][0]]["id"]
            archive_id = imported[SOURCES[2][0]]["id"]
            if project_results != {"journal": {wetland_id}, "learning": {archive_id}}:
                raise RuntimeError("切换项目入口后结果没有按入口范围变化")
            for entry_id, expected in (("journal", wetland_id), ("learning", archive_id)):
                project_result = lookup(base_url, current["id"], scope="project", entry_ids=[entry_id])
                checked += verify_source_evidence(base_url, project_result, bodies, titles)

            collection_results = {}
            for filename, collection_name, _ in SOURCES:
                result = lookup(base_url, current["id"], scope="collection",
                                collection_id=collection_ids[collection_name])
                collection_results[filename] = {item["document_id"] for item in result["exact_matches"]}
            if collection_results != {
                SOURCES[0][0]: set(),
                SOURCES[1][0]: {wetland_id},
                SOURCES[2][0]: {archive_id},
            }:
                raise RuntimeError("切换知识集合后结果没有变化，或集合范围包含了当前资料")
            for collection_name, expected_id in (("湿地资料", wetland_id), ("档案资料", archive_id)):
                collection_result = lookup(base_url, current["id"], scope="collection",
                                           collection_id=collection_ids[collection_name])
                checked += verify_source_evidence(base_url, collection_result, bodies, titles)

            empty = lookup(base_url, current["id"], scope="all", include_keyword=True,
                           query="crosssourcefictionalterm9821")
            if empty.get("exact_matches") or empty.get("keyword_matches"):
                raise RuntimeError("无匹配查询返回了来源或虚构片段")

            target = next(item for item in all_result["exact_matches"]
                          if item["document_id"] == wetland_id)
            page, content_type = request(base_url, target["source_url"])
            if content_type != "text/html" or b'id="reading-body"' not in page:
                raise RuntimeError("来源链接未返回真实阅读器页面")
            index_html = (ROOT / "navigator" / "static" / "index.html").read_text(encoding="utf-8")
            for element_id in ("find-cross-source", "cross-source-panel", "cross-source-results",
                               "cross-source-back", "reading-dialog"):
                if f'id="{element_id}"' not in index_html:
                    raise RuntimeError(f"阅读器缺少跨资料操作入口：#{element_id}")

            if browser:
                fixture = {
                    "documents": [
                        {
                            "id": imported[filename]["id"],
                            "title": imported[filename]["title"],
                            "collection_id": collection_ids[collection],
                            "entry_ids": entries,
                        }
                        for filename, collection, entries in SOURCES
                    ],
                    "current_document_id": current["id"],
                    "target_document_id": wetland_id,
                    "target_collection_id": collection_ids["湿地资料"],
                    "project_entry_id": "journal",
                    "query": QUERY,
                }
                fixture_path = Path(run_dir) / "browser-fixture.json"
                fixture_path.write_text(json.dumps(fixture, ensure_ascii=False), encoding="utf-8")
                browser_env = os.environ.copy()
                subprocess_result = subprocess.run(
                    ["node", str(ROOT / "scripts" / "smoke-cross-source-lookup-browser.cjs"),
                     base_url, str(fixture_path)],
                    cwd=ROOT, env=browser_env, check=False,
                )
                if subprocess_result.returncode:
                    raise RuntimeError("真实导入后的浏览器交互冒烟失败")
        finally:
            stop_app(process)

    print(f"跨资料 HTTP 冒烟通过：实际导入 3 份资料，核对 {checked} 个原文匹配和上下文、项目/集合筛选、read=1 来源定位及无结果行为。")
    evidence_by_document = {}
    for match in all_result["exact_matches"]:
        evidence_by_document.setdefault(match["document_id"], match)
    print(f"来源定位证据：查询词“{QUERY}”；命中资料 {len(evidence_by_document)} 份。")
    for match in evidence_by_document.values():
        print(
            f"- 《{match['title']}》v{match['version']}，段落 {match['paragraph_id']}，"
            f"字符 [{match['start']}:{match['end']}]，原文逐字核对通过：“{match['quote']}”。"
        )
    if not browser:
        print("尚未执行浏览器中的选词、点击和返回交互；可加 --browser 运行完整阅读流程。")


def main() -> int:
    try:
        parser = argparse.ArgumentParser(description="真实导入三份原创资料并验证跨资料查找流程。")
        parser.add_argument("--browser", action="store_true",
                            help="继续使用隔离服务运行 Chromium 阅读器交互冒烟。")
        run(browser=parser.parse_args().browser)
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"跨资料 HTTP 冒烟失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
