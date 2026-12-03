from fastapi.testclient import TestClient

from navigator.main import create_app


def test_reading_trail_generates_deck_review_persists_and_exports(tmp_path):
    database = tmp_path / "knowledge.db"
    with TestClient(create_app(database)) as client:
        step_response = client.post("/api/trails", json={
            "title": "Knowledge card review",
            "steps": [{"document_id": "learning-notes",
                       "question": "知识卡片的结构包括什么？"}],
        })
        assert step_response.status_code == 201
        trail = step_response.json()
        step = trail["steps"][0]
        generated = client.post(f"/api/flashcards/from-trail/{trail['id']}", json={
            "step_ids": [step["id"]],
        })
        assert generated.status_code == 201
        card = generated.json()[0]
        assert card["prompt"] == step["question"]
        assert "知识卡片" in card["passage"]
        assert card["source_document_id"] == step["document_id"]
        assert card["trail_id"] == trail["id"]
        assert card["trail_step_id"] == step["id"]
        assert client.get(card["source_url"]).status_code == 200
        assert client.get(card["trail_item_url"]).status_code == 200
        assert client.get("/api/flashcards/due").json()["due_count"] == 1

        edited = client.patch(f"/api/flashcards/{card['id']}", json={
            "prompt": "Name the parts of a useful knowledge card.",
            "answer": "A question, an explanation, an example, and the source.",
        })
        assert edited.status_code == 200
        reviewed = client.post(f"/api/flashcards/{card['id']}/review", json={"confidence": "good"})
        assert reviewed.status_code == 200
        assert reviewed.json()["repetitions"] == 1
        assert client.get("/api/flashcards/due").json()["cards"] == []

    with TestClient(create_app(database)) as client:
        restored = client.get(f"/api/flashcards/{card['id']}").json()
        assert restored["prompt"] == "Name the parts of a useful knowledge card."
        assert restored["last_confidence"] == "good"
        assert restored["repetitions"] == 1
        markdown = client.get("/api/flashcards/export.md")
        assert markdown.status_code == 200
        assert restored["source_url"] in markdown.text
        assert restored["trail_item_url"] in markdown.text
        assert "Supporting passage" in markdown.text
        csv = client.get("/api/flashcards/export.csv")
        assert csv.status_code == 200
        assert restored["source_url"] in csv.text
        assert restored["trail_item_url"] in csv.text
        assert "A question, an explanation" in csv.text
