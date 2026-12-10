from fastapi.testclient import TestClient

from navigator.main import create_app


def test_recent_reading_order_positions_removal_and_restart(tmp_path):
    database = tmp_path / "reading-history.db"
    body = "第一段记录观察时间。\n\n第二段核对样点读数。\n\n第三段整理维护日志。"

    with TestClient(create_app(database)) as client:
        documents = [
            client.post("/api/documents", json={
                "title": f"最近阅读资料 {index}", "body": body,
            }).json()
            for index in range(1, 4)
        ]

        opened = {}
        for index, document in enumerate(documents, start=1):
            response = client.post(f"/api/reading-history/{document['id']}/open")
            assert response.status_code == 200
            opened[document["id"]] = response.json()
            saved = client.patch(f"/api/reading-progress/{document['id']}", json={
                "current_paragraph_id": f"p{index:04d}",
            })
            assert saved.status_code == 200

        recent = client.get("/api/reading-history").json()
        assert [item["document_id"] for item in recent] == [
            documents[2]["id"], documents[1]["id"], documents[0]["id"],
        ]
        expected_positions = {
            document["id"]: (f"p{index:04d}", index)
            for index, document in enumerate(documents, start=1)
        }
        for item in recent:
            original = opened[item["document_id"]]
            paragraph_id, paragraph_number = expected_positions[item["document_id"]]
            assert item["title"] == original["title"]
            assert item["opened_at"] == original["opened_at"]
            assert item["last_paragraph_id"] == paragraph_id
            assert item["paragraph_number"] == paragraph_number
            assert item["paragraph_count"] == 3

        removed_id = documents[1]["id"]
        assert client.delete(f"/api/reading-history/{removed_id}").status_code == 204
        assert client.patch(f"/api/reading-progress/{removed_id}", json={
            "current_paragraph_id": "p0003",
        }).status_code == 200
        assert removed_id not in {
            item["document_id"] for item in client.get("/api/reading-history").json()
        }

    with TestClient(create_app(database)) as client:
        restored = client.get("/api/reading-history").json()
        assert [item["document_id"] for item in restored] == [
            documents[2]["id"], documents[0]["id"],
        ]
        assert documents[1]["id"] not in {item["document_id"] for item in restored}
        assert [item["last_paragraph_id"] for item in restored] == ["p0003", "p0001"]
        assert all(item["opened_at"] == opened[item["document_id"]]["opened_at"]
                   for item in restored)
