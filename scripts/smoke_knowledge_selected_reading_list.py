#!/usr/bin/env python3
"""启动隔离应用并通过真实 HTTP 验证精选阅读清单。"""
from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "reading_list"
SOURCE = "社区档案复核.md"
NO_HIT_QUERY = "qzxvneverfound20261221"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request(base_url: str, path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    call = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(call, timeout=20) as response:
            return response.status, response.headers, response.read()
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        raise RuntimeError(
            f"{method} {urllib.parse.urlsplit(path).path} 返回 HTTP {error.code}：{detail}"
        ) from None


def json_request(base_url: str, path: str, method: str = "GET", payload: dict | None = None):
    status, _, body = request(base_url, path, method, payload)
    require(200 <= status < 300, f"{method} {path} 返回 HTTP {status}")
    return json.loads(body)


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


def start_app(database: Path, port: int, log) -> tuple[subprocess.Popen, str]:
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(database)
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT), environment.get("PYTHONPATH", "")])
    )
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT,
        env=environment,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Uvicorn 在健康检查通过前退出")
            try:
                health = json_request(base_url, "/api/health")
                if health.get("status") == "ok":
                    return process, base_url
            except (OSError, RuntimeError, ValueError):
                time.sleep(0.2)
        raise RuntimeError("等待应用健康检查超时（60 秒）")
    except Exception:
        stop_app(process)
        raise


def output_path(argument: Path | None) -> Path:
    if argument is not None:
        path = argument.expanduser().resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        return path
    descriptor, name = tempfile.mkstemp(
        prefix="knowledge-selected-reading-list-", suffix=".md"
    )
    os.close(descriptor)
    return Path(name)


def verify_source_links(base_url: str, document: dict, citations: list[dict]) -> int:
    version = json_request(
        base_url,
        f"/api/documents/{document['id']}/versions/{document['version']}",
    )
    body = version["body"]
    require(version["version"] == document["version"], "读取到的来源版本与导入版本不符")
    checked = 0
    for citation in citations:
        required = ("citation_id", "document_id", "version", "quote", "start", "end", "source_url")
        require(all(key in citation for key in required), "搜索引用缺少精确定位字段")
        require(citation["document_id"] == document["id"], "搜索结果超出指定来源范围")
        require(citation["version"] == document["version"], "引用版本与来源当前版本不符")
        require(body[citation["start"]:citation["end"]] == citation["quote"],
                f"引用 {citation['citation_id']} 的字符范围未精确定位原文")

        source_url = urllib.parse.urljoin(base_url + "/", citation["source_url"])
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(source_url).query)
        expected = {
            "document_id": document["id"],
            "read": "1",
            "version": str(citation["version"]),
            "start": str(citation["start"]),
            "end": str(citation["end"]),
            "citation_id": citation["citation_id"],
            "source_digest": citation["digest"],
        }
        require({key: values[0] for key, values in query.items() if values} == expected,
                f"引用 {citation['citation_id']} 的来源链接参数不完整或不准确")
        checked += 1
    return checked


def run(output: Path | None) -> Path:
    source_path = EXAMPLES / SOURCE
    content = source_path.read_bytes()
    with tempfile.TemporaryDirectory(prefix="knowledge-selected-reading-list-") as run_dir:
        temporary = Path(run_dir)
        database = temporary / "knowledge.sqlite3"
        log_path = temporary / "uvicorn.log"
        process = None
        with log_path.open("w", encoding="utf-8") as log:
            try:
                process, base_url = start_app(database, free_port(), log)
                imported = json_request(base_url, "/api/documents/import", "POST", {
                    "files": [{
                        "filename": source_path.name,
                        "content_base64": base64.b64encode(content).decode("ascii"),
                    }]
                })["imported"]
                require(len(imported) == 1 and imported[0]["title"] == SOURCE,
                        "没有通过 HTTP 导入预期的阅读清单示例")
                document = imported[0]
                current = json_request(base_url, "/api/documents")
                current_document = next(item for item in current if item["id"] == document["id"])
                document["version"] = current_document["version"]

                search = json_request(base_url, "/api/search", "POST", {
                    "query": "证据链",
                    "document_ids": [document["id"]],
                    "mode": "local",
                    "retrieval_method": "bm25",
                })
                citations = search.get("citations", [])
                require(search.get("research_id") and len(citations) >= 2,
                        "搜索没有产生同一来源的多条可选引用")
                source_checked = verify_source_links(base_url, document, citations)

                selected = citations[:min(3, len(citations))]
                selection_order = list(reversed(selected))
                _, headers, markdown_bytes = request(
                    base_url,
                    f"/api/research/{search['research_id']}/reading-list.md",
                    "POST",
                    {"citation_ids": [citation["citation_id"] for citation in selection_order]},
                )
                require("text/markdown" in headers.get("Content-Type", ""),
                        "精选阅读清单没有返回 Markdown")
                markdown = markdown_bytes.decode("utf-8")
                title_heading = f"### {document['title']}"
                require(markdown.count(title_heading) == 1,
                        "同一来源的多条引用没有合并到单个来源分组")
                require(markdown.count("#### 片段 ") == len(selection_order),
                        "导出的引用片段数量与选择数量不符")
                quote_positions = [markdown.index(citation["quote"]) for citation in selection_order]
                require(quote_positions == sorted(quote_positions), "导出没有保留用户选择的引用顺序")
                for citation in selection_order:
                    source_link = urllib.parse.urljoin(base_url + "/", citation["source_url"])
                    require(source_link in markdown,
                            f"清单没有包含引用 {citation['citation_id']} 的完整来源链接")

                no_hit = json_request(base_url, "/api/search", "POST", {
                    "query": NO_HIT_QUERY,
                    "document_ids": [document["id"]],
                    "mode": "local",
                    "retrieval_method": "bm25",
                })
                require(no_hit.get("research_id") and no_hit.get("citations") == [],
                        "特意设置的无命中检索意外返回了引用")
                _, _, empty_bytes = request(
                    base_url,
                    f"/api/research/{no_hit['research_id']}/reading-list.md",
                    "POST",
                    {"citation_ids": []},
                )
                empty_markdown = empty_bytes.decode("utf-8")
                require("本次检索无搜索命中" in empty_markdown,
                        "空清单没有说明本次检索无搜索命中")

                target = output_path(output)
                target.write_text(markdown, encoding="utf-8")
                print(
                    f"精选阅读清单实跑通过：导入 1 篇资料、核对 {source_checked} 条原文定位，"
                    f"验证 {len(selection_order)} 条引用的分组与顺序及无命中说明；Markdown：{target}"
                )
                return target
            except Exception:
                log.flush()
                log.seek(0)
                print(log.read(), file=sys.stderr)
                raise
            finally:
                stop_app(process)


def main() -> int:
    parser = argparse.ArgumentParser(description="启动隔离应用并检查精选阅读清单")
    parser.add_argument("--output", type=Path, help="保留导出的 Markdown 文件到指定路径")
    arguments = parser.parse_args()
    run(arguments.output)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError, StopIteration) as error:
        print(f"精选阅读清单实跑失败：{error}", file=sys.stderr)
        raise SystemExit(1)
