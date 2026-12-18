#!/usr/bin/env python3
"""通过真实 HTTP 验证主题知识包跨重启保存、原始证据和 Markdown 导出。"""
from __future__ import annotations

import base64
import os
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
QUERY = "canopyledger"
PACK_NAME = "树荫维护的可复核证据"
CITATION_FIELDS = (
    "title", "quote", "citation_id", "document_id", "version", "digest", "start", "end",
)
SOURCES = {
    "树荫观测安排.md": f"# 树荫观测安排\n\n{QUERY} 记录：比较树荫时，应同时记录时段、路线和天气。\n",
    "街区养护交接.md": f"# 街区养护交接\n\n{QUERY} 记录：先核查土壤和树叶，再记录补水决定及复查日期。\n",
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def request(client: httpx.Client, method: str, path: str, status: int = 200, **kwargs) -> httpx.Response:
    response = client.request(method, path, **kwargs)
    require(response.status_code < 500, f"{method} {path} 返回服务端错误：{response.status_code} {response.text}")
    require(response.status_code == status,
            f"{method} {path} 应返回 {status}，实际为 {response.status_code}：{response.text}")
    return response


@contextmanager
def application(directory: Path) -> Iterator[httpx.Client]:
    port = free_port()
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(directory / "topic-packs.sqlite3")
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT), environment.get("PYTHONPATH", "")])
    )
    with (directory / "uvicorn.log").open("a", encoding="utf-8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
             "--port", str(port), "--log-level", "warning"],
            cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False) as client:
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    require(process.poll() is None, "Uvicorn 在就绪前退出。")
                    try:
                        health = request(client, "GET", "/api/health", timeout=1)
                    except httpx.TransportError:
                        time.sleep(0.2)
                        continue
                    require(health.json().get("status") == "ok", "应用健康检查未通过。")
                    break
                else:
                    raise RuntimeError("Uvicorn 在 60 秒内未就绪。")
                yield client
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)


def named_pack(client: httpx.Client) -> dict:
    packs = request(client, "GET", "/api/topic-packs", params={"name": PACK_NAME}).json()
    require(len(packs) == 1 and packs[0]["name"] == PACK_NAME, "按中文名称未找到唯一主题知识包。")
    return packs[0]


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="topic-knowledge-pack-") as temporary_directory:
        directory = Path(temporary_directory)
        try:
            files = []
            for filename, content in SOURCES.items():
                path = directory / filename
                path.write_text(content, encoding="utf-8")
                files.append({
                    "filename": filename,
                    "content_base64": base64.b64encode(path.read_bytes()).decode("ascii"),
                })

            with application(directory) as client:
                initial_count = len(request(client, "GET", "/api/research").json())
                imported = request(client, "POST", "/api/documents/import", status=201,
                                   json={"files": files}).json()
                documents = {item["title"]: item["id"] for item in imported["imported"]}
                require(imported["count"] == 2 and set(documents) == set(SOURCES), "两份原创 Markdown 未全部导入。")

                search = request(client, "POST", "/api/search", json={
                    "query": QUERY, "mode": "local", "retrieval_method": "bm25",
                    "document_ids": list(documents.values()), "entry_ids": [],
                }).json()
                require(search["status"] == "matched" and search["mode"] == "local"
                        and search["model_called"] is False, "本地检索未命中，或调用了模型。")
                research_id = search["research_id"]
                require(bool(research_id), "检索结果缺少研究记录 ID。")
                citations = search["citations"]
                require(len(citations) == 2
                        and {item["document_id"] for item in citations} == set(documents.values()),
                        "检索没有返回两份来源各自的引用。")
                expected_citations = [{field: item[field] for field in CITATION_FIELDS} for item in citations]
                for citation in expected_citations:
                    original = SOURCES[citation["title"]]
                    require(original[citation["start"]:citation["end"]] == citation["quote"],
                            f"{citation['title']} 的引用位置未指向原创原文。")

                research_count = len(request(client, "GET", "/api/research").json())
                require(research_count == initial_count + 1, "一次本地检索没有且仅新增一条研究记录。")
                saved = request(client, "POST", "/api/topic-packs", status=201,
                                json={"name": PACK_NAME, "research_id": research_id}).json()
                pack_id = saved["id"]
                require(named_pack(client)["id"] == pack_id, "保存后的主题知识包未出现在名称查询中。")
                require(len(request(client, "GET", "/api/research").json()) == research_count,
                        "保存或列出主题知识包新增了研究记录。")

            with application(directory) as client:
                require(len(request(client, "GET", "/api/research").json()) == research_count,
                        "重启后研究记录数量发生变化。")
                persisted = named_pack(client)
                require(persisted["id"] == pack_id, "重启后主题知识包 ID 未持久化。")
                detail = request(client, "GET", f"/api/topic-packs/{persisted['id']}").json()
                require(detail["name"] == PACK_NAME and detail["research_id"] == research_id,
                        "重启后主题知识包名称或研究记录关联发生变化。")
                require(detail["query"] == search["query"] and detail["answer"] == search["answer"],
                        "重启后原始问题或回答未完整保留。")
                actual_citations = [
                    {field: item[field] for field in CITATION_FIELDS} for item in detail["citations"]
                ]
                require(actual_citations == expected_citations, "重启后来源、引文、版本、摘要或位置发生变化。")

                export = request(client, "GET", f"/api/topic-packs/{pack_id}/export.md")
                require(export.headers.get("content-type", "").startswith("text/markdown"),
                        "主题知识包导出未返回 Markdown。")
                for value in (PACK_NAME, search["query"], search["answer"]):
                    require(value in export.text, "Markdown 缺少主题名称、原始问题或回答。")
                for citation in expected_citations:
                    for field, value in citation.items():
                        require(str(value) in export.text,
                                f"Markdown 缺少 {citation['title']} 的来源字段 {field}。")
                require(len(request(client, "GET", "/api/research").json()) == research_count,
                        "查看、按名称查询或导出主题知识包触发了重新检索。")
        except Exception:
            log_path = directory / "uvicorn.log"
            if log_path.exists():
                print("Uvicorn 日志：\n" + log_path.read_text(encoding="utf-8", errors="replace"), file=sys.stderr)
            raise
    print("主题知识包真实 HTTP 冒烟通过：两份原创来源、本地检索、中文名称查询、跨重启持久化和 Markdown 证据导出均已核对；查看与导出未重新检索，未调用模型。")


if __name__ == "__main__":
    main()
