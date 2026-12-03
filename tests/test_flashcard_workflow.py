import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


def _free_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def _request(base, path, payload=None, method=None):
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(base + path, data=body, method=method,
                      headers={"Content-Type": "application/json"} if body else {})
    try:
        response = urlopen(request, timeout=5)
    except HTTPError as error:
        response = error
    with response:
        content = response.read().decode()
        if "application/json" in response.headers.get("Content-Type", ""):
            content = json.loads(content)
        return response.status, content


@contextmanager
def _server(database):
    port = _free_port()
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(database)
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--no-access-log"],
        cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base = f"http://127.0.0.1:{port}"
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError("Uvicorn exited before becoming ready")
            try:
                status, health = _request(base, "/api/health")
                if status == 200 and health["status"] == "ok":
                    break
            except (URLError, TimeoutError, ConnectionError):
                time.sleep(0.1)
        else:
            raise AssertionError("Uvicorn did not become ready")
        yield base
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def test_reading_trail_generates_deck_review_persists_and_exports(tmp_path):
    database = tmp_path / "knowledge.db"
    with _server(database) as base:
        status, trail = _request(base, "/api/trails", {
            "title": "Knowledge card review",
            "steps": [{"document_id": "learning-notes",
                       "question": "知识卡片的结构包括什么？",
                       "notes": "回忆问题，再核对原文。"}],
        })
        assert status == 201
        step = trail["steps"][0]
        status, generated = _request(base, f"/api/flashcards/from-trail/{trail['id']}", {
            "step_ids": [step["id"]],
        })
        assert status == 201
        card = generated[0]
        assert card["prompt"] == step["question"]
        assert card["answer"] == step["notes"]
        assert "知识卡片" in card["passage"]
        assert card["source_document_id"] == step["document_id"]
        assert card["trail_id"] == trail["id"]
        assert card["trail_step_id"] == step["id"]
        assert _request(base, card["source_url"])[0] == 200
        assert _request(base, card["trail_item_url"])[0] == 200

    # Restart the documented web entry point before opening and reviewing the card.
    with _server(database) as base:
        status, due = _request(base, "/api/flashcards/due")
        assert status == 200 and due["due_count"] == 1
        restored = _request(base, f"/api/flashcards/{card['id']}")[1]
        assert restored["passage"] == card["passage"]
        assert restored["source_url"] == card["source_url"]
        assert restored["trail_item_url"] == card["trail_item_url"]

        status, edited = _request(base, f"/api/flashcards/{card['id']}", {
            "prompt": "Name the parts of a useful knowledge card.",
            "answer": "A question, an explanation, an example, and the source.",
        }, method="PATCH")
        assert status == 200
        assert edited["answer"].startswith("A question")
        status, reviewed = _request(base, f"/api/flashcards/{card['id']}/review", {
            "confidence": "good",
        })
        assert status == 200 and reviewed["repetitions"] == 1
        assert _request(base, "/api/flashcards/due")[1]["cards"] == []

        markdown = _request(base, "/api/flashcards/export.md")[1]
        assert "Supporting passage" in markdown
        assert card["source_url"] in markdown
        assert card["trail_item_url"] in markdown
        csv = _request(base, "/api/flashcards/export.csv")[1]
        assert card["source_url"] in csv
        assert card["trail_item_url"] in csv
        assert "A question, an explanation" in csv

    with _server(database) as base:
        restored = _request(base, f"/api/flashcards/{card['id']}")[1]
        assert restored["last_confidence"] == "good"
        assert restored["repetitions"] == 1
        assert _request(base, "/api/flashcards/due")[1]["due_count"] == 0
