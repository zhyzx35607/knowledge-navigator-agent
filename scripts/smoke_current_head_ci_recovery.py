#!/usr/bin/env python3
"""用隔离数据库和真实 HTTP 服务验证导入后的小测验及出处回看。"""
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
EXAMPLE = ROOT / "examples" / "研究方法.md"


def request(base_url: str, path: str, method: str = "GET",
            payload: dict | None = None) -> tuple[bytes, str]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    url = urllib.parse.urljoin(base_url.rstrip("/") + "/", path)
    call = urllib.request.Request(url, data=data, headers=headers, method=method)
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
            f"{method} {urllib.parse.urlsplit(url).path} 返回 HTTP {error.code}{suffix}"
        ) from None


def json_request(base_url: str, path: str, method: str = "GET",
                 payload: dict | None = None) -> dict | list:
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
    try:
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("Uvicorn 在健康检查通过前退出")
            try:
                health = json_request(base_url, "/api/health")
                if health.get("status") == "ok":
                    return process
            except (OSError, RuntimeError, ValueError):
                time.sleep(0.2)
        raise RuntimeError("等待应用健康检查超时（60 秒）")
    except Exception:
        stop_app(process)
        raise


def import_example(base_url: str) -> dict:
    content = EXAMPLE.read_bytes()
    result = json_request(base_url, "/api/documents/import", "POST", {
        "files": [{
            "filename": EXAMPLE.name,
            "content_base64": base64.b64encode(content).decode("ascii"),
        }],
    })
    imported = result.get("imported", [])
    if result.get("count") != 1 or len(imported) != 1:
        raise RuntimeError("示例资料没有通过真实导入接口导入")
    document = imported[0]
    if document.get("title") != EXAMPLE.name or not document.get("id"):
        raise RuntimeError("导入资料标题或 ID 不符合预期")
    current = next(
        (item for item in json_request(base_url, "/api/documents")
         if item["id"] == document["id"]),
        None,
    )
    if current is None:
        raise RuntimeError("导入资料没有出现在资料列表中")
    version = json_request(
        base_url,
        f"/api/documents/{document['id']}/versions/{current['version']}",
    )
    if version.get("title") != EXAMPLE.name:
        raise RuntimeError("导入资料的已保存版本标题不正确")
    return {**document, "version": current["version"], "body": version["body"]}


def run() -> None:
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    process = None
    with tempfile.TemporaryDirectory(
        prefix="knowledge-ci-head-recovery-", dir=tempfile.gettempdir()
    ) as run_dir:
        database = Path(run_dir) / "knowledge.sqlite3"
        try:
            process = start_app(database, port)
            document = import_example(base_url)
            paragraphs = [
                part for part in document["body"].split("\n\n")
                if part and not part.startswith("#")
            ]
            selection = "\n\n".join(paragraphs[:2])
            if len(paragraphs) < 2 or not selection:
                raise RuntimeError("示例资料不足以生成两道测验题")

            quiz = json_request(base_url, "/api/reading-quizzes", "POST", {
                "document_id": document["id"],
                "title": "研究方法冒烟测验",
                "selection": selection,
                "question_count": 2,
            })
            questions = quiz["questions"]
            if quiz["document_id"] != document["id"] or len(questions) != 2:
                raise RuntimeError("测验未绑定实际导入的资料或题目数量不正确")
            if any("correct_index" in question for question in questions):
                raise RuntimeError("创建响应不应提前暴露正确答案")

            ordered_question = next(
                (question for question in questions
                 if question["source"]["quote"] == "核对原文"),
                None,
            )
            if (ordered_question is None
                    or ordered_question["prompt"] != "根据原文，首先应该做什么？"
                    or ordered_question["source"]["quote"] != "核对原文"
                    or "核对原文" not in ordered_question["options"]):
                raise RuntimeError("顺序题没有将原文首项作为正确答案和出处")
            other_question = next(
                question for question in questions if question is not ordered_question
            )
            ordered_correct_index = ordered_question["options"].index("核对原文")
            other_correct_index = other_question["options"].index(
                other_question["source"]["quote"]
            )
            other_wrong_index = next(
                index for index in range(len(other_question["options"]))
                if index != other_correct_index
            )
            first_answer = json_request(
                base_url,
                f"/api/reading-quizzes/{quiz['id']}/answers",
                "POST",
                {"question_id": ordered_question["id"],
                 "selected_index": ordered_correct_index},
            )
            if first_answer.get("correct") is not True:
                raise RuntimeError("顺序题的原文首项没有被识别为正确答案")
            second_answer = json_request(
                base_url,
                f"/api/reading-quizzes/{quiz['id']}/answers",
                "POST",
                {"question_id": other_question["id"],
                 "selected_index": other_wrong_index},
            )
            if second_answer.get("correct") is not False:
                raise RuntimeError("错题未被识别")

            result = json_request(
                base_url, f"/api/reading-quizzes/{quiz['id']}/submit", "POST", {}
            )
            review = json_request(base_url, f"/api/reading-quizzes/{quiz['id']}/review")
            incorrect = review["incorrect"]
            if (result.get("score") != 50 or review.get("score_percent") != 50
                    or len(incorrect) != 1):
                raise RuntimeError("测验得分或错题数量不符合预期")

            citation = incorrect[0]["source"]
            query = urllib.parse.parse_qs(urllib.parse.urlsplit(citation["reader_url"]).query)
            expected_query = {
                "document_id": [document["id"]],
                "paragraph_id": [citation["paragraph_id"]],
                "start": [str(citation["start"])],
                "end": [str(citation["end"])],
                "version": [str(document["version"])],
            }
            if any(query.get(key) != value for key, value in expected_query.items()):
                raise RuntimeError("错题出处链接缺少精确的原文段落或版本定位")
            if (citation["document_id"] != document["id"]
                    or citation["quote"] not in selection
                    or document["body"][citation["start"]:citation["end"]] != citation["quote"]):
                raise RuntimeError("错题出处没有指向导入资料中的对应原文")
            source, content_type = request(base_url, citation["reader_url"])
            if content_type != "text/html" or b'id="reading-body"' not in source:
                raise RuntimeError("错题出处没有打开阅读器页面")
        finally:
            stop_app(process)

    print(
        f"小测验 HTTP 冒烟通过：经真实导入接口导入示例资料，完成答题与评分，"
        f"并打开了错题原文出处（测验 {quiz['id']}，得分 {result['score']} 分）。"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    try:
        run()
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"小测验 HTTP 冒烟失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
