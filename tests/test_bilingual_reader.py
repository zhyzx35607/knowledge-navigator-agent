import json

import httpx
from fastapi.testclient import TestClient

from navigator.main import create_app
from navigator.model import ModelClient, ModelConfig


def translation_client(database, calls):
    def respond(request):
        content = json.loads(request.content)["messages"][-1]["content"]
        source = json.loads(content)["source_text"]
        calls.append(source)
        return httpx.Response(200, json={"choices": [{"message": {
            "content": json.dumps({"translation": f"French: {source}"}),
        }}]})

    model = ModelClient(ModelConfig("http://provider.test/v1", "translator"),
                        transport=httpx.MockTransport(respond))
    return TestClient(create_app(database, model_client=model))


def test_selected_translation_correction_and_restart_preserve_source(tmp_path):
    database = tmp_path / "knowledge.db"
    calls = []
    source = "First paragraph.\n\nSecond paragraph.\n\nThird paragraph."
    with translation_client(database, calls) as client:
        document = client.post("/api/documents", json={"title": "Article", "body": source}).json()
        path = f"/api/bilingual/{document['id']}"
        initial = client.get(path, params={"target_language": "French"}).json()
        assert [item["id"] for item in initial["paragraphs"]] == ["p0001", "p0002", "p0003"]
        assert [item["original"] for item in initial["paragraphs"]] == source.split("\n\n")

        translated = client.post(path + "/translate", json={
            "target_language": "French", "paragraph_ids": ["p0002"],
        })
        assert translated.status_code == 200
        assert calls == ["Second paragraph."]
        view = client.get(path, params={"target_language": "French"}).json()
        assert [item["translation"] for item in view["paragraphs"]] == ["", "French: Second paragraph.", ""]

        correction = "Le deuxième paragraphe, vérifié."
        edited = client.put(path + "/paragraphs/p0002", json={
            "target_language": "French", "translation": correction,
        })
        assert edited.status_code == 200
        export = client.get(path + "/export.md", params={"target_language": "French"}).text
        assert "p0002" in export and initial["source_url"] in export and correction in export
        saved_source = next(item for item in client.get("/api/documents").json()
                            if item["id"] == document["id"])
        assert saved_source["body"] == source
        assert client.get(path, params={"target_language": "French"}).json()["paragraphs"][1]["original"] == "Second paragraph."

    calls = []
    with translation_client(database, calls) as client:
        reopened = client.get(path, params={"target_language": "French"}).json()
        assert reopened["paragraphs"][1]["translation"] == correction
        saved_source = next(item for item in client.get("/api/documents").json() if item["id"] == document["id"])
        assert saved_source["body"] == source
        assert reopened["source_url"] == initial["source_url"]


def test_source_revision_does_not_reuse_prior_translation(tmp_path):
    database = tmp_path / "knowledge.db"
    calls = []
    with translation_client(database, calls) as client:
        document = client.post("/api/documents", json={"title": "Article", "body": "Original paragraph."}).json()
        path = f"/api/bilingual/{document['id']}"
        assert client.post(path + "/translate", json={"target_language": "French"}).status_code == 200
        changed = client.put(f"/api/documents/{document['id']}", json={
            "title": "Article", "body": "Revised source paragraph.", "expected_version": 1,
        })
        assert changed.status_code == 200
        current = client.get(path, params={"target_language": "French"}).json()
        assert current["paragraphs"] == [{
            "id": "p0001", "original": "Revised source paragraph.", "translation": "",
        }]
