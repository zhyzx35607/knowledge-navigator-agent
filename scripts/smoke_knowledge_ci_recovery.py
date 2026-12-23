#!/usr/bin/env python3
"""通过正式 HTTP 导入和检索入口核验临时知识样例的 CI 恢复路径。"""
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
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_FILENAME = "ci-recovery-sample.md"
HIT_QUERY = "ci_recovery_unique_token"
SAMPLE_BODY = """# 临时知识样例 🐆

这段 Unicode 证据包含恢复窗口与雪豹 🐆，用于检查原文引用定位。
CI recovery marker: ci_recovery_unique_token.
"""
NO_MATCH_PREFIX = "ci_recovery_absent_"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def decode_response(raw: bytes) -> object:
    text = raw.decode("utf-8", errors="replace")
    if not text:
        return ""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return text


def request(base_url: str, path: str, payload: dict | None = None,
            *, timeout: float = 10) -> tuple[int, object]:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    method = "POST" if payload is not None else "GET"
    call = Request(base_url + path, data=data, headers=headers, method=method)
    opener = build_opener(ProxyHandler({}))
    try:
        response = opener.open(call, timeout=timeout)
    except HTTPError as error:
        response = error
    with response:
        return response.status, decode_response(response.read())


def stop_process(process: subprocess.Popen[bytes] | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def startup_failure(process: subprocess.Popen[bytes], log_path: Path, message: str) -> None:
    stop_process(process)
    log = log_path.read_text(encoding="utf-8", errors="replace").strip()
    if log:
        message += f"\nUvicorn 日志：\n{log[-4000:]}"
    raise RuntimeError(message)


def wait_until_ready(process: subprocess.Popen[bytes], base_url: str, log_path: Path) -> None:
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            startup_failure(process, log_path, "Uvicorn 在健康检查通过前退出")
        try:
            status, result = request(base_url, "/api/health", timeout=1)
            if status == 200 and isinstance(result, dict) and result.get("status") == "ok":
                return
        except (OSError, TimeoutError, URLError, ValueError):
            pass
        time.sleep(0.2)
    startup_failure(process, log_path, "等待本地 Uvicorn 服务就绪超时（60 秒）")


def verify_matched(result: object, document_id: str, original: str) -> int:
    require(isinstance(result, dict), "命中搜索响应不是 JSON 对象")
    require(result.get("status") == "matched", f"命中检索状态错误：{result!r}")
    require(result.get("model_called") is False, "本地检索调用了语言模型")
    require(result.get("scope_document_ids") == [document_id], "检索资料范围发生变化")
    retrieval = result.get("retrieval")
    require(isinstance(retrieval, dict) and retrieval.get("path") == "bm25", "命中检索未执行 BM25")
    citations = result.get("citations")
    require(isinstance(citations, list) and citations, "命中结果没有原文引用")
    matched = 0
    for citation in citations:
        require(isinstance(citation, dict), "原文引用不是对象")
        require(citation.get("document_id") == document_id, "引用超出了临时资料范围")
        quote = citation.get("quote")
        start, end = citation.get("start"), citation.get("end")
        require(isinstance(quote, str) and isinstance(start, int) and isinstance(end, int),
                "引用缺少原文字符偏移")
        require(0 <= start <= end <= len(original) and original[start:end] == quote,
                "引用字符偏移没有指向临时输入文件中的原文")
        if HIT_QUERY in quote:
            require("恢复窗口" in quote and "🐆" in quote, "命中引用缺少中文或 emoji 证据")
            matched += 1
    require(matched > 0, "命中引用没有包含唯一检索词")
    return len(citations)


def verify_no_match(result: object) -> None:
    require(isinstance(result, dict), "无匹配搜索响应不是 JSON 对象")
    require(result.get("status") == "not_found", f"无匹配检索状态错误：{result!r}")
    require(result.get("citations") == [], "无匹配检索返回了虚构引用")
    require(result.get("model_called") is False, "无匹配检索调用了语言模型")
    answer = result.get("answer")
    require(isinstance(answer, str) and "没有检索到证据" in answer, "无匹配结果没有给出提示")


def run_smoke() -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="knowledge-ci-recovery-") as temporary:
        run_directory = Path(temporary)
        sample_path = run_directory / SAMPLE_FILENAME
        sample_path.write_bytes(SAMPLE_BODY.encode("utf-8"))
        sample_bytes = sample_path.read_bytes()
        original_digest = hashlib.sha256(sample_bytes).hexdigest()

        database = run_directory / "knowledge.sqlite3"
        log_path = run_directory / "uvicorn.log"
        port = free_port()
        environment = os.environ.copy()
        environment.update({
            "KNOWLEDGE_DB": str(database),
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONPATH": os.pathsep.join(filter(None, [str(ROOT), environment.get("PYTHONPATH", "")])),
        })
        process = None
        try:
            with log_path.open("w", encoding="utf-8") as log_handle:
                process = subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "navigator.main:app",
                     "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
                    cwd=ROOT,
                    env=environment,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                )
            base_url = f"http://127.0.0.1:{port}"
            wait_until_ready(process, base_url, log_path)

            status, imported = request(base_url, "/api/documents/import", {
                "files": [{
                    "filename": sample_path.name,
                    "content_base64": base64.b64encode(sample_bytes).decode("ascii"),
                }],
            })
            require(status == 201 and isinstance(imported, dict),
                    f"临时知识样例导入失败：HTTP {status} {imported!r}")
            items = imported.get("imported")
            require(imported.get("count") == 1 and isinstance(items, list) and len(items) == 1,
                    f"导入结果不是恰好一份资料：{imported!r}")
            document_id = items[0].get("id") if isinstance(items[0], dict) else None
            require(isinstance(document_id, str) and document_id, "导入结果缺少文档 ID")

            status, matched = request(base_url, "/api/search", {
                "query": HIT_QUERY,
                "document_ids": [document_id],
                "retrieval_method": "bm25",
                "mode": "local",
            })
            require(status == 200, f"命中检索 HTTP 状态错误：{status} {matched!r}")
            citation_count = verify_matched(matched, document_id, sample_bytes.decode("utf-8"))

            status, missing = request(base_url, "/api/search", {
                "query": NO_MATCH_PREFIX + original_digest[:16],
                "document_ids": [document_id],
                "retrieval_method": "bm25",
                "mode": "local",
            })
            require(status == 200, f"无匹配检索 HTTP 状态错误：{status} {missing!r}")
            verify_no_match(missing)

            current_digest = hashlib.sha256(sample_path.read_bytes()).hexdigest()
            require(current_digest == original_digest, "检索流程修改了临时输入文件")
            return {"document_id": document_id, "citations": citation_count,
                    "input_unchanged": True}
        finally:
            stop_process(process)


if __name__ == "__main__":
    outcome = run_smoke()
    print(f"Knowledge CI recovery smoke passed: citations={outcome['citations']}, "
          f"no-match hint=passed, input unchanged={outcome['input_unchanged']}")
