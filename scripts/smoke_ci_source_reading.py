#!/usr/bin/env python3
"""Verify the installed distribution can import, search, and read a source."""
from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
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
        raise RuntimeError(f"{label} failed with exit code {result.returncode}:\n{details}")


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
        raise RuntimeError(f"{method} {path} returned HTTP {exc.code}: {message}") from exc


def request_bytes(base_url: str, path: str) -> tuple[int, bytes]:
    request = Request(base_url + path, headers={"Accept": "*/*"})
    try:
        with urlopen(request, timeout=10) as response:
            return response.status, response.read()
    except HTTPError as exc:
        message = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GET {path} returned HTTP {exc.code}: {message}") from exc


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
    last_error = "server did not respond"
    while time.monotonic() < deadline:
        if process.poll() is not None:
            log = log_path.read_text(encoding="utf-8", errors="replace")
            raise RuntimeError(f"uvicorn exited with code {process.returncode}:\n{log[-6000:]}")
        try:
            status, health = request_json(base_url, "/api/health")
            if status == 200:
                return health
        except (URLError, TimeoutError, RuntimeError) as exc:
            last_error = str(exc)
        time.sleep(0.2)
    log = log_path.read_text(encoding="utf-8", errors="replace")
    raise RuntimeError(f"server did not become ready: {last_error}\n{log[-6000:]}")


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

    status, reader = request_json(base_url, f"/api/reading-queue/{document_id}/reader")
    assert status == 200, reader
    assert reader["document_id"] == document_id, reader
    assert "Quartzproofreader confirms the sanitized source is searchable." in reader["body"], reader
    assert "hiddenreadersecret" not in reader["body"], reader
    assert "hidden navigation text" not in reader["body"], reader
    assert "hidden footer text" not in reader["body"], reader
    assert len(reader["paragraphs"]) == 2, reader["paragraphs"]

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
    return document_id


def smoke(timeout: float) -> None:
    temp_root = os.environ.get("TMPDIR") or None
    with TemporaryDirectory(prefix="ci-source-reading-", dir=temp_root) as temporary:
        temporary_root = Path(temporary)
        environment = os.environ.copy()
        for name in ("PYTHONPATH", "PYTHONHOME", "MODEL_BASE_URL", "MODEL_NAME", "MODEL_API_KEY",
                     "OPENAI_BASE_URL", "OPENAI_MODEL", "OPENAI_API_KEY", "EMBEDDING_BASE_URL",
                     "EMBEDDING_NAME", "EMBEDDING_API_KEY"):
            environment.pop(name, None)
        environment["PYTHONNOUSERSITE"] = "1"

        venv_path = temporary_root / "venv"
        venv.EnvBuilder(with_pip=True).create(venv_path)
        python = venv_path / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        run_checked([str(python), "-m", "pip", "install", "--disable-pip-version-check",
                     "--no-input", str(ROOT)], cwd=temporary_root, env=environment,
                    label="packaged project installation")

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
            status, _ = request_json(base_url, "/api/reading-queue", method="POST",
                                     payload={"document_id": document_id})
            assert status == 201

            # Confirm the installed package serves its packaged frontend resources too.
            status, page = request_bytes(base_url, "/?document_id=" + document_id)
            assert status == 200 and b"<!doctype html>" in page.lower()
            status, app_js = request_bytes(base_url, "/static/app.js")
            assert status == 200 and app_js

            verify_imported_source(base_url, expected_document_id=document_id)
            stop_server(process)
            process = None

            process = start_server(python, port, database, workdir, log_path, environment)
            assert_local_health(wait_until_ready(process, base_url, log_path, timeout))
            verify_imported_source(base_url, expected_document_id=document_id)
        finally:
            stop_server(process)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--timeout", type=float, default=45,
                        help="seconds to wait for each installed app startup (default: 45)")
    args = parser.parse_args()
    if args.timeout <= 0:
        parser.error("--timeout must be greater than zero")
    smoke(args.timeout)
    print("CI source-reading smoke passed: installed package imported, searched, read, and reopened the source.")


if __name__ == "__main__":
    main()
