#!/usr/bin/env python3
"""Exercise bilingual reading against a configured OpenAI-compatible model."""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from navigator.model import ModelConfig


ARTICLE = ROOT / "examples" / "bilingual_reader" / "attention-and-the-shape-of-a-day.md"
TARGET_LANGUAGE = "French"


def request(url: str, method: str = "GET", payload: dict | None = None) -> tuple[bytes, str]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    call = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(call, timeout=90) as response:
            return response.read(), response.headers.get_content_type()
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        suffix = f": {detail}" if isinstance(detail, str) and detail else ""
        raise RuntimeError(f"{method} {urllib.parse.urlsplit(url).path} returned HTTP {error.code}{suffix}") from None


def json_request(base_url: str, path: str, method: str = "GET", payload: dict | None = None):
    body, _ = request(base_url + path, method, payload)
    return json.loads(body)


def available_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_app(database: Path, port: int, environment: dict[str, str]) -> subprocess.Popen:
    environment["KNOWLEDGE_DB"] = str(database)
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT,
        env=environment,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("The app stopped before its health endpoint became available")
        try:
            health = json_request(base_url, "/api/health")
            if health.get("status") == "ok":
                return process
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.25)
    process.terminate()
    process.wait(timeout=10)
    raise RuntimeError("The app health endpoint did not become available")


def stop_app(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def open_reader(url: str, enabled: bool) -> None:
    if not enabled:
        print(f"Open this source in a browser: {url}")
    elif webbrowser.open_new_tab(url):
        print("Opened the bilingual reader in the default browser.")
    else:
        print(f"Default browser opener unavailable. Open this bilingual reader URL manually: {url}")


def run(open_browser: bool) -> None:
    if not ModelConfig.from_env().configured:
        raise RuntimeError("Set MODEL_BASE_URL and MODEL_NAME (or OPENAI_BASE_URL and OPENAI_MODEL) for a configured OpenAI-compatible provider first")
    article_text = ARTICLE.read_text(encoding="utf-8").strip()
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    environment = os.environ.copy()
    environment.pop("KNOWLEDGE_DB", None)
    run_dir = Path(tempfile.mkdtemp(prefix=".bilingual-reader-smoke-", dir=ROOT))
    database = run_dir / "knowledge.sqlite3"
    process = None
    try:
        process = start_app(database, port, environment)
        health = json_request(base_url, "/api/health")
        if not health.get("model_configured"):
            raise RuntimeError("The running app does not report a configured model provider")

        imported = json_request(base_url, "/api/documents/import", "POST", {
            "files": [{
                "filename": ARTICLE.name,
                "content_base64": base64.b64encode(article_text.encode("utf-8")).decode("ascii"),
            }],
        })
        documents = imported.get("imported", [])
        if len(documents) != 1:
            raise RuntimeError("The example article was not imported as one saved source")
        document_id = documents[0]["id"]
        route = f"/api/bilingual/{urllib.parse.quote(document_id)}"
        language_query = urllib.parse.urlencode({"target_language": TARGET_LANGUAGE})
        reader_url = f"{base_url}/?document_id={urllib.parse.quote(document_id)}&bilingual=1&target_language={urllib.parse.quote(TARGET_LANGUAGE)}"
        open_reader(reader_url, open_browser)

        original = json_request(base_url, route + "?" + language_query)
        paragraphs = original.get("paragraphs", [])
        if len(paragraphs) < 2 or "".join(item["original"] for item in paragraphs) == "":
            raise RuntimeError("The saved source did not produce aligned paragraphs")
        source_url = original.get("source_url")
        if not source_url:
            raise RuntimeError("The bilingual reader did not retain a source link")

        selected = paragraphs[1]
        selected_view = json_request(base_url, route + "/translate", "POST", {
            "target_language": TARGET_LANGUAGE,
            "paragraph_ids": [selected["id"]],
        })
        selected_paragraphs = selected_view.get("paragraphs", [])
        if [item["translation"].strip() != "" for item in selected_paragraphs] != [
                item["id"] == selected["id"] for item in paragraphs]:
            raise RuntimeError("Selected-paragraph translation changed paragraphs outside the selection")

        remaining_ids = [item["id"] for item in paragraphs if item["id"] != selected["id"]]
        json_request(base_url, route + "/translate", "POST", {
            "target_language": TARGET_LANGUAGE,
            "paragraph_ids": remaining_ids,
        })
        translated = json_request(base_url, route + "?" + language_query)
        translated_paragraphs = translated.get("paragraphs", [])
        if [item["id"] for item in translated_paragraphs] != [item["id"] for item in paragraphs]:
            raise RuntimeError("Paragraph identifiers changed during translation")
        if any(not item.get("translation", "").strip() for item in translated_paragraphs):
            raise RuntimeError("The provider did not return a translation for every paragraph")

        corrected_paragraph = translated_paragraphs[-1]
        correction = corrected_paragraph["translation"].rstrip() + " [checked against the original]"
        json_request(base_url, f"{route}/paragraphs/{urllib.parse.quote(corrected_paragraph['id'])}", "PUT", {
            "target_language": TARGET_LANGUAGE,
            "translation": correction,
        })
        corrected = json_request(base_url, route + "?" + language_query)
        corrected_selected = next(item for item in corrected["paragraphs"] if item["id"] == corrected_paragraph["id"])
        if corrected_selected["translation"] != correction:
            raise RuntimeError("The corrected wording was not saved")
        if corrected_selected["original"] != corrected_paragraph["original"]:
            raise RuntimeError("Saving a correction changed the original paragraph")
        if corrected.get("source_url") != source_url:
            raise RuntimeError("The original source link changed during translation")

        export, _ = request(base_url + route + "/export.md?" + language_query)
        exported = export.decode("utf-8")
        if corrected_paragraph["id"] not in exported or source_url not in exported:
            raise RuntimeError("The bilingual Markdown export is missing paragraph identifiers or its source link")

        stop_app(process)
        process = start_app(database, port, environment)
        reopened = json_request(base_url, route + "?" + language_query)
        reopened_selected = next(item for item in reopened["paragraphs"] if item["id"] == corrected_paragraph["id"])
        saved_document = next(item for item in json_request(base_url, "/api/documents")
                              if item["id"] == document_id)
        if reopened_selected["translation"] != correction:
            raise RuntimeError("The corrected translation did not survive the app restart")
        if saved_document["body"] != article_text:
            raise RuntimeError("The original saved source changed")
        if reopened.get("source_url") != source_url:
            raise RuntimeError("The source link changed after reopening")

        open_reader(reader_url, open_browser)
        page, _ = request(reader_url)
        if b"/static/app.js" not in page or b"/static/style.css" not in page:
            raise RuntimeError("The bilingual reader app page did not load its frontend")
        print(f"Bilingual provider smoke passed for {len(reopened['paragraphs'])} aligned paragraphs.")
        print("The original text, source link, Markdown export, and corrected translation survived restart.")
    finally:
        if process is not None:
            stop_app(process)
        shutil.rmtree(run_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true", help="skip opening the default browser")
    args = parser.parse_args()
    try:
        run(open_browser=not args.no_browser)
    except (OSError, RuntimeError, ValueError, KeyError, IndexError) as error:
        print(f"Bilingual reader smoke failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
