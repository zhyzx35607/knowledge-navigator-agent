import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit
import re

import httpx
from fastapi.testclient import TestClient

from navigator.main import create_app
from navigator.model import ModelClient, ModelConfig


FIXTURES = Path(__file__).parents[1] / "examples" / "quote-board"


def test_quote_board_search_persistence_organization_and_study_pack(tmp_path):
    database = tmp_path / "quotes.sqlite3"
    expected_documents = ["field-observation.md", "study-review.md"]
    board_id = None

    with TestClient(create_app(database)) as client:
        document_ids = {}
        for filename in expected_documents:
            created = client.post("/api/documents", json={
                "title": filename,
                "body": (FIXTURES / filename).read_text(encoding="utf-8"),
            })
            assert created.status_code == 201
            document_ids[filename] = created.json()["id"]

        board = client.post("/api/quote-boards", json={"title": "Evidence for a study pack"})
        assert board.status_code == 201
        board_id = board.json()["id"]

        saved = []
        for filename, query in (
            (expected_documents[0], "save exact sentence source heading paragraph"),
            (expected_documents[1], "compare quotation full source passage page heading"),
        ):
            search = client.post("/api/search", json={
                "query": query, "document_ids": [document_ids[filename]],
            })
            assert search.status_code == 200
            citation = next(item for item in search.json()["citations"]
                            if item["document_id"] == document_ids[filename])
            assert citation["start"] < citation["end"]
            assert citation["parent_quote"]
            payload = {"citation_id": citation["citation_id"], "document_id": citation["document_id"],
                       "annotation": f"Review evidence from {filename}", "tags": ["evidence", "review"]}
            response = client.post(f"/api/quote-boards/{board_id}/quotes", json=payload)
            assert response.status_code == 201
            saved.append(response.json()["quote"])

        duplicate_payload = {"citation_id": saved[0]["citation_id"], "document_id": saved[0]["document_id"]}
        duplicate = client.post(f"/api/quote-boards/{board_id}/quotes", json=duplicate_payload)
        assert duplicate.status_code == 200
        assert duplicate.json()["duplicate"] is True

        for quote, position in zip(saved, (1, 0)):
            changed = client.patch(f"/api/quote-boards/{board_id}/quotes/{quote['id']}", json={
                "annotation": f"Read alongside the source: {quote['title']}",
                "tags": ["evidence", quote["title"]],
                "position": position,
            })
            assert changed.status_code == 200

    # A fresh app instance proves quotes and board ordering survive a real reopen.
    with TestClient(create_app(database)) as client:
        board = client.get(f"/api/quote-boards/{board_id}").json()
        assert board["title"] == "Evidence for a study pack"
        assert [quote["title"] for quote in board["quotes"]] == list(reversed(expected_documents))
        assert all(quote["annotation"].startswith("Read alongside the source:") for quote in board["quotes"])
        assert all("evidence" in quote["tags"] and quote["context"] for quote in board["quotes"])
        assert len(board["quotes"]) == 2

        exported = client.get(f"/api/quote-boards/{board_id}/export.md")
        assert exported.status_code == 200
        markdown = exported.text
        assert markdown.index(expected_documents[1]) < markdown.index(expected_documents[0])
        assert all(filename in markdown for filename in expected_documents)
        assert all(all("> " + line in markdown for line in quote["quote"].splitlines())
                   and all("> " + line in markdown for line in quote["annotation"].splitlines())
                   for quote in board["quotes"])
        assert "Source index" in markdown or "Sources" in markdown
        links = re.findall(r"\[[^\]]+\]\(([^)]+)\)", markdown)
        assert any(parse_qs(urlsplit(link).query).get("document_id") for link in links)


def test_quote_from_model_answer_can_be_saved_with_its_source(tmp_path):
    actions = []

    def respond(request):
        messages = json.loads(request.content)["messages"]
        if not actions:
            action = {"action": "search", "query": "source linked observation"}
        else:
            tool = json.loads(messages[-1]["content"])
            citation_id = tool["result"][0]["citation_id"]
            action = ({"action": "read", "chunk_ids": [citation_id]} if tool["tool"] == "search"
                      else {"action": "final", "answer": "The observation supports the study.",
                            "citation_ids": [citation_id], "entry_ids": []})
        actions.append(action)
        return httpx.Response(200, json={"choices": [{"message": {
            "content": json.dumps(action),
        }}]})

    model = ModelClient(ModelConfig("http://model.test/v1", "quote-test"),
                        transport=httpx.MockTransport(respond))
    with TestClient(create_app(tmp_path / "answer-quotes.db", model_client=model)) as client:
        document = client.post("/api/documents", json={
            "title": "Observation", "body": "Source linked observation supports careful study.",
        }).json()
        answer = client.post("/api/search", json={
            "query": "observation", "document_ids": [document["id"]], "mode": "model",
        })
        assert answer.status_code == 200
        result = answer.json()
        assert result["answer"] == "The observation supports the study."
        citation = result["citations"][0]

        board = client.post("/api/quote-boards", json={"title": "Answer sources"}).json()
        saved = client.post(f"/api/quote-boards/{board['id']}/quotes", json={
            "citation_id": citation["citation_id"], "document_id": citation["document_id"],
        })
        assert saved.status_code == 201
        quote = saved.json()["quote"]
        assert quote["citation_id"] == citation["citation_id"]
        assert quote["document_id"] == document["id"]
        assert quote["quote"] == citation["quote"]
