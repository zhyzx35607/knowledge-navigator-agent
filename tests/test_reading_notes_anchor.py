from fastapi.testclient import TestClient

from navigator.main import create_app


def test_excerpt_offset_cannot_claim_a_different_paragraph(tmp_path):
    with TestClient(create_app(tmp_path / "reading-notes.sqlite3")) as client:
        source = client.post("/api/documents", json={
            "title": "野外记录", "body": "第一段原文。\n\n第二段原文。",
        }).json()
        quote = "第二段原文。"
        start = source["body"].index(quote)

        response = client.post("/api/reading-notes", json={
            "document_id": source["id"], "quote": quote, "paragraph_id": "p0001",
            "start": start, "end": start + len(quote),
        })

        assert response.status_code == 409
        assert client.get("/api/reading-notes").json() == []
