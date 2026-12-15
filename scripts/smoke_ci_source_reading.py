#!/usr/bin/env python3
"""验证安装后的应用能够导入、检索和阅读来源，并在重启后继续阅读。"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
from urllib.parse import urlencode
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
import venv


ROOT = Path(__file__).resolve().parents[1]
QUERY = "quartzproofreader"
HTML_SOURCE = """<!doctype html>
<html><head><script>hiddenreadersecret</script></head><body>
<nav>hidden navigation text</nav><main><h1>Reading smoke fixture</h1>
<p>Quartzproofreader confirms the sanitized source is searchable.</p>
<p>The second paragraph remains available in the source reader.</p>
</main><footer>hidden footer text</footer></body></html>"""


def run_checked(command: list[str], *, cwd: Path, env: dict[str, str], label: str) -> None:
    result = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True)
    if result.returncode:
        details = (result.stdout + result.stderr)[-6000:]
        raise RuntimeError(f"{label}失败，退出码为 {result.returncode}。\n{details}")


def request_json(base_url: str, path: str, *, method: str = "GET", payload=None):
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    request = Request(base_url + path, data=body, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            raw = response.read()
            return response.status, json.loads(raw) if raw else None
    except HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {path} 返回 HTTP {exc.code}。{message}") from exc


def request_bytes(base_url: str, path: str) -> tuple[int, bytes]:
    request = Request(base_url + path, headers={"Accept": "*/*"})
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, response.read()
    except HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GET {path} 返回 HTTP {exc.code}。{message}") from exc


def verify_offline_reading_pack(base_url: str, document_id: str) -> None:
    path = "/api/offline-reading-pack"
    body = json.dumps({"document_ids": [document_id]}).encode("utf-8")
    request = Request(base_url + path, data=body,
                      headers={"Accept": "application/zip", "Content-Type": "application/json"},
                      method="POST")
    try:
        with urlopen(request, timeout=10) as response:
            assert response.status == 200, response.status
            assert response.headers.get("Content-Type", "").startswith("application/zip"), response.headers
            archive_bytes = response.read()
    except HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"POST {path} 返回 HTTP {exc.code}。{message}") from exc

    with zipfile.ZipFile(BytesIO(archive_bytes)) as archive:
        names = set(archive.namelist())
        required = {"index.html", "assets/reader.css", "assets/reader.js"}
        assert required <= names, f"已安装应用生成的离线阅读包缺少资源：{sorted(required - names)}"
        index = archive.read("index.html")
        assert b"assets/reader.css" in index and b"assets/reader.js" in index, index[:1000]
        assert archive.read("assets/reader.css"), "离线阅读包 CSS 资源为空"
        assert archive.read("assets/reader.js"), "离线阅读包 JavaScript 资源为空"


def reserve_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def start_server(python: Path, port: int, database: Path, workdir: Path,
                 log_path: Path, environment: dict[str, str]) -> subprocess.Popen:
    child_environment = environment.copy()
    child_environment["KNOWLEDGE_DB"] = str(database)
    command = [str(python), "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
               "--port", str(port), "--log-level", "warning", "--no-access-log"]
    log_file = log_path.open("w", encoding="utf-8")
    try:
        return subprocess.Popen(command, cwd=workdir, env=child_environment,
                                stdout=log_file, stderr=subprocess.STDOUT)
    finally:
        log_file.close()


def stop_server(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def wait_until_ready(process: subprocess.Popen, base_url: str, log_path: Path,
                     timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    last_error = "服务尚未响应"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log = log_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"uvicorn 已退出，退出码为 {process.returncode}。\n{log[-6000:]}")
        try:
            status, health = request_json(base_url, "/api/health")
            if status == 200:
                return health
        except (URLError, TimeoutError, RuntimeError) as exc:
            last_error = str(exc)
        time.sleep(0.2)
    log = log_path.read_text(encoding="utf-8", errors="replace")
    raise RuntimeError(f"等待服务启动超时。{last_error}\n{log[-6000:]}")


def assert_local_health(health: dict) -> None:
    assert health["status"] == "ok", health
    assert health["default_mode"] == "local", health
    assert health["model_configured"] is False, health
    assert health["embedding_configured"] is False, health


def verify_imported_source(base_url: str, *, expected_document_id: str | None = None) -> str:
    status, documents = request_json(base_url, "/api/documents")
    assert status == 200 and isinstance(documents, list), documents
    if expected_document_id is None:
        matches = [item for item in documents if item["title"] == "source-reading-smoke.html"]
        assert len(matches) == 1, documents
        document_id = matches[0]["id"]
    else:
        document_id = expected_document_id
        assert any(item["id"] == document_id for item in documents), documents

    status, search = request_json(base_url, "/api/search", method="POST", payload={
        "query": QUERY,
        "document_ids": [document_id],
        "mode": "local",
        "retrieval_method": "bm25",
    })
    assert status == 200, search
    assert search["status"] == "matched" and search["model_called"] is False, search
    assert search["citations"] and search["citations"][0]["document_id"] == document_id, search
    assert QUERY in search["citations"][0]["quote"].lower(), search["citations"][0]

    status, opened = request_json(
        base_url, f"/api/reading-history/{document_id}/open", method="POST")
    assert status == 200 and opened["document_id"] == document_id, opened

    status, versions = request_json(base_url, f"/api/documents/{document_id}/versions")
    assert status == 200 and versions, versions
    latest_version = versions[0]["version"]
    status, source = request_json(
        base_url, f"/api/documents/{document_id}/versions/{latest_version}")
    assert status == 200, source
    assert source["document_id"] == document_id, source
    assert "Quartzproofreader confirms the sanitized source is searchable." in source["body"], source
    assert "hiddenreadersecret" not in source["body"], source
    assert "hidden navigation text" not in source["body"], source
    assert "hidden footer text" not in source["body"], source
    return document_id


def verify_reader_deep_link(base_url: str, document_id: str) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError(
            "来源阅读冒烟需要 Playwright 和 Chromium。请按 README.md 安装浏览器依赖，"
            "也可用 PLAYWRIGHT_EXECUTABLE_PATH 指定已有 Chromium。"
        ) from exc

    with sync_playwright() as playwright:
        executable_path = os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH")
        if executable_path is None:
            executable_path = playwright.chromium.executable_path
        if not Path(executable_path).is_file():
            raise RuntimeError(
                f"找不到 Chromium 可执行文件 {executable_path}。请安装 Playwright Chromium，"
                "或设置 PLAYWRIGHT_EXECUTABLE_PATH。"
            )

        browser_environment = os.environ.copy()
        for variable, directory in (("XDG_CACHE_HOME", "cache"),
                                    ("XDG_CONFIG_HOME", "config"),
                                    ("XDG_DATA_HOME", "data")):
            path = Path.cwd() / directory
            path.mkdir(exist_ok=True)
            browser_environment[variable] = str(path)
        browser = playwright.chromium.launch(
            headless=True,
            executable_path=executable_path,
            args=["--no-sandbox"],
            env=browser_environment,
        )
        try:
            page = browser.new_page()
            browser_errors: list[str] = []

            def record_console(message) -> None:
                if message.type == "error":
                    location = message.location.get("url", "")
                    browser_errors.append(f"控制台错误 {message.text}（{location}）")

            def record_response(response) -> None:
                if response.status >= 500:
                    browser_errors.append(f"HTTP {response.status} {response.url}")

            page.on("console", record_console)
            page.on("pageerror", lambda error: browser_errors.append(f"页面脚本错误 {error}"))
            page.on("response", record_response)
            query = urlencode({"document_id": document_id, "read": "1"})
            page.goto(f"{base_url}/?{query}", wait_until="domcontentloaded")
            page.locator("#reading-dialog").wait_for(state="visible", timeout=15000)
            page.wait_for_function(
                "document.querySelector('#reading-body')?.innerText.includes("
                "'Quartzproofreader confirms the sanitized source is searchable.')",
                timeout=15000,
            )
            page.wait_for_load_state("networkidle", timeout=15000)

            title = page.locator("#reading-title").inner_text()
            body = page.locator("#reading-body").inner_text()
            assert title == "source-reading-smoke.html", title
            assert "Quartzproofreader confirms the sanitized source is searchable." in body, body
            for hidden_text in ("hiddenreadersecret", "hidden navigation text", "hidden footer text"):
                assert hidden_text not in body, body
            assert not browser_errors, browser_errors
        finally:
            browser.close()


def smoke(timeout: float) -> None:
    temp_root = os.environ.get("TMPDIR") or None
    with TemporaryDirectory(prefix="ci-source-reading-", dir=temp_root) as temporary:
        temporary_root = Path(temporary).resolve()
        environment = os.environ.copy()
        for name in ("PYTHONPATH", "PYTHONHOME", "MODEL_BASE_URL", "MODEL_NAME", "MODEL_API_KEY",
                     "OPENAI_BASE_URL", "OPENAI_MODEL", "OPENAI_API_KEY", "EMBEDDING_BASE_URL",
                     "EMBEDDING_NAME", "EMBEDDING_API_KEY"):
            environment.pop(name, None)
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        environment["PIP_CACHE_DIR"] = str(temporary_root / "cache" / "pip")
        temporary_files = temporary_root / "tmp"
        temporary_files.mkdir()
        for variable in ("TMPDIR", "TMP", "TEMP"):
            environment[variable] = str(temporary_files)
        browser_workdir = temporary_root / "browser"
        browser_workdir.mkdir()
        (browser_workdir / "tmp").mkdir()
        browser_environment = environment.copy()
        # 使用短相对路径满足 Chromium 的 Unix socket 限制，实际目录仍在用户 TMPDIR 内。
        for variable in ("TMPDIR", "TMP", "TEMP"):
            browser_environment[variable] = "tmp"
        for variable in ("PLAYWRIGHT_EXECUTABLE_PATH", "PLAYWRIGHT_BROWSERS_PATH"):
            value = browser_environment.get(variable)
            if value and value != "0":
                browser_environment[variable] = str(Path(value).resolve())
        environment["PYTHONNOUSERSITE"] = "1"

        venv_path = temporary_root / "venv"
        venv.EnvBuilder(with_pip=True).create(venv_path)
        python = venv_path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        source_copy = temporary_root / "project"
        shutil.copytree(
            ROOT,
            source_copy,
            ignore=shutil.ignore_patterns(
                ".git", ".venv", "venv", "__pycache__", "*.py[cod]", ".pytest_cache",
                "build", "dist", "*.egg-info",
            ),
        )
        run_checked([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                     "--no-input", "-r", str(source_copy / "requirements-dev.lock")],
                    cwd=temporary_root, env=environment, label="CI 锁定依赖安装")
        run_checked([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                     "--no-input", "--no-deps", "-e", "."], cwd=source_copy,
                    env=environment, label="项目 CI 安装")

        workdir = temporary_root / "outside-repository"
        workdir.mkdir()
        database = temporary_root / "data" / "smoke.sqlite3"
        database.parent.mkdir()
        port = reserve_port()
        base_url = f"http://127.0.0.1:{port}"
        process = None
        log_path = temporary_root / "uvicorn.log"
        try:
            process = start_server(python, port, database, workdir, log_path, environment)
            assert_local_health(wait_until_ready(process, base_url, log_path, timeout))

            _, imported = request_json(base_url, "/api/documents/import", method="POST", payload={
                "files": [{
                    "filename": "source-reading-smoke.html",
                    "content_base64": base64.b64encode(HTML_SOURCE.encode("utf-8")).decode("ascii"),
                }],
            })
            assert imported["count"] == 1 and len(imported["imported"]) == 1, imported
            document_id = imported["imported"][0]["id"]
            # Confirm the installed package serves its packaged frontend resources too.
            status, page = request_bytes(base_url, "/?document_id=" + document_id + "&read=1")
            assert status == 200 and b"<!doctype html>" in page.lower()
            status, app_js = request_bytes(base_url, "/static/app.js")
            assert status == 200 and app_js
            verify_offline_reading_pack(base_url, document_id)

            run_checked([sys.executable, str(Path(__file__).resolve()), "--verify-reader",
                         base_url, document_id], cwd=browser_workdir, env=browser_environment,
                        label="浏览器来源阅读验证")
            verify_imported_source(base_url, expected_document_id=document_id)
            stop_server(process)
            process = None

            process = start_server(python, port, database, workdir, log_path, environment)
            assert_local_health(wait_until_ready(process, base_url, log_path, timeout))
            run_checked([sys.executable, str(Path(__file__).resolve()), "--verify-reader",
                         base_url, document_id], cwd=browser_workdir, env=browser_environment,
                        label="重启后浏览器来源阅读验证")
            verify_imported_source(base_url, expected_document_id=document_id)
        finally:
            stop_server(process)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, usage="用法：%(prog)s [--timeout 秒]", add_help=False
    )
    options = parser.add_argument_group("选项")
    options.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    options.add_argument("--timeout", type=float, default=45,
                         help="每次等待已安装应用启动的秒数，默认 45")
    parser.add_argument("--verify-reader", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout 必须大于零")
    if args.verify_reader:
        verify_reader_deep_link(*args.verify_reader)
        return
    smoke(args.timeout)
    print("CI 来源阅读冒烟通过。隔离安装、导入、本地检索、真实浏览器打开来源及重启后再次阅读均已完成。")


if __name__ == "__main__":
    main()
