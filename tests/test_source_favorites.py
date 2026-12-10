from fastapi.testclient import TestClient

from navigator.main import create_app


def test_source_favorite_survives_restart_opens_original_and_can_be_removed(tmp_path):
    database = tmp_path / "source-favorites.db"
    with TestClient(create_app(database)) as client:
        source = client.post("/api/documents", json={
            "title": "常用资料来源", "body": "原文仍保存在来源记录中。",
        }).json()

        added = client.post("/api/favorites", json={"document_id": source["id"]})
        assert added.status_code == 201
        assert added.json()["document_id"] == source["id"]
        assert added.json()["source_url"] == f"/?document_id={source['id']}&read=1"
        assert client.post("/api/favorites", json={"document_id": source["id"]}).status_code == 201
        assert len(client.get("/api/favorites").json()) == 1
        assert sum(item["id"] == source["id"] for item in client.get("/api/documents").json()) == 1

    # A fresh app instance represents a page refresh or later visit using the same profile DB.
    with TestClient(create_app(database)) as client:
        favorite = client.get("/api/favorites").json()[0]
        assert favorite["document_id"] == source["id"]

        page = client.get(favorite["source_url"])
        assert page.status_code == 200
        assert "知径" in page.text
        opened_source = client.get(f"/api/documents/{favorite['document_id']}/versions/1")
        assert opened_source.status_code == 200
        assert opened_source.json()["title"] == "常用资料来源"
        assert opened_source.json()["body"] == "原文仍保存在来源记录中。"

        assert client.delete(f"/api/favorites/{favorite['document_id']}").status_code == 204
        assert client.get("/api/favorites").json() == []
