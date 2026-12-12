import json
import os
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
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
        if content and "application/json" in response.headers.get("Content-Type", ""):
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

        document = next(item for item in _request(base, "/api/documents")[1]
                        if item["id"] == "learning-notes")
        selected_text = "知识卡片的结构是"
        start = document["body"].index(selected_text)
        source_locator = {
            "document_id": document["id"], "selected_text": selected_text,
            "start": start, "end": start + len(selected_text),
            "paragraph_id": "p0002", "page_number": None,
            "source_version": document["version"],
        }
        status, located_card = _request(base, "/api/flashcards", {
            "prompt": "知识卡片包含哪些内容？", "answer": "问题、解释、例子和出处。",
            "passage": selected_text, "source_document_id": document["id"],
            "source_version": document["version"], "paragraph_id": "p0002",
            "start": start, "end": start + len(selected_text),
            "source_locator": source_locator,
        })
        assert status == 201
        assert located_card["passage"] == selected_text
        assert located_card["source_locator"] == source_locator
        assert located_card["source_position"] == {
            "paragraph_id": "p0002", "start": start, "end": start + len(selected_text),
        }

    # Restart the documented web entry point before opening and reviewing the card.
    with _server(database) as base:
        status, due = _request(base, "/api/flashcards/due")
        assert status == 200 and due["due_count"] == 2
        restored = _request(base, f"/api/flashcards/{card['id']}")[1]
        assert restored["passage"] == card["passage"]
        assert restored["source_url"] == card["source_url"]
        assert restored["trail_item_url"] == card["trail_item_url"]
        restored_location = _request(base, f"/api/flashcards/{located_card['id']}")[1]
        assert restored_location["source_version"] == document["version"]
        assert restored_location["passage"] == selected_text
        assert restored_location["source_locator"] == source_locator
        assert restored_location["source_position"] == located_card["source_position"]
        assert restored_location["source_url"] == located_card["source_url"]
        assert _request(base, restored_location["source_url"])[0] == 200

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
        assert _request(base, "/api/flashcards/due")[1]["due_count"] == 1
        status, location_reviewed = _request(
            base, f"/api/flashcards/{located_card['id']}/review", {"confidence": "easy"})
        assert status == 200 and location_reviewed["mastered"] is True
        assert _request(base, "/api/flashcards/due")[1]["cards"] == []

        markdown = _request(base, "/api/flashcards/export.md")[1]
        assert "原文摘录" in markdown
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
        restored_location = _request(base, f"/api/flashcards/{located_card['id']}")[1]
        assert restored_location["last_confidence"] == "easy"
        assert restored_location["source_url"] == located_card["source_url"]
        assert _request(base, "/api/flashcards/due")[1]["due_count"] == 0
        assert _request(base, f"/api/documents/{document['id']}", method="DELETE")[0] == 204
        assert _request(base, restored_location["source_url"])[0] == 404
        status, retained_version = _request(
            base, f"/api/documents/{document['id']}/versions/{document['version']}"
        )
        assert status == 200
        assert retained_version["document_id"] == document["id"]
        assert retained_version["version"] == document["version"]
        assert retained_version["body"] == document["body"]
        unavailable_source_card = _request(base, f"/api/flashcards/{located_card['id']}")[1]
        assert unavailable_source_card["answer"] == "问题、解释、例子和出处。"
        assert unavailable_source_card["source_locator"] == source_locator


def test_set_scoped_review_filter_persists_over_http_restart(tmp_path):
    database = tmp_path / "knowledge.db"
    with _server(database) as base:
        status, deck = _request(base, "/api/flashcard-sets", {"title": "重点概念"})
        assert status == 201 and deck["card_count"] == 0

        cards = []
        for index in range(2):
            status, card = _request(base, "/api/flashcards", {
                "prompt": f"重点问题 {index + 1}", "answer": f"重点答案 {index + 1}",
                "passage": f"原文摘录 {index + 1}", "source_document_id": "learning-notes",
                "set_id": deck["id"],
            })
            assert status == 201
            cards.append(card)

        status, other = _request(base, "/api/flashcards", {
            "prompt": "其他问题", "answer": "其他答案", "passage": "其他原文摘录",
            "source_document_id": "learning-notes",
        })
        assert status == 201

        query = urlencode({"set_id": deck["id"]})
        status, listed = _request(base, f"/api/flashcards?{query}")
        assert status == 200
        assert {card["id"] for card in listed} == {card["id"] for card in cards}
        assert other["id"] not in {card["id"] for card in listed}

        unmastered_query = urlencode({"set_id": deck["id"], "unmastered": "true"})
        status, unmastered = _request(base, f"/api/flashcards?{unmastered_query}")
        assert status == 200
        assert {card["id"] for card in unmastered} == {card["id"] for card in cards}

        status, reviewed = _request(base, f"/api/flashcards/{cards[0]['id']}/review", {
            "confidence": "good",
        })
        assert status == 200
        assert reviewed["mastered"] is True
        assert reviewed["last_confidence"] == "good"

    with _server(database) as base:
        restored = _request(base, f"/api/flashcards/{cards[0]['id']}")[1]
        assert restored["mastered"] is True
        assert restored["set_id"] == deck["id"]
        unmastered_query = urlencode({"set_id": deck["id"], "unmastered": "true"})
        unmastered = _request(base, f"/api/flashcards?{unmastered_query}")[1]
        assert {card["id"] for card in unmastered} == {cards[1]["id"]}
        sets = _request(base, "/api/flashcard-sets")[1]
        assert next(item["card_count"] for item in sets if item["id"] == deck["id"]) == 2
