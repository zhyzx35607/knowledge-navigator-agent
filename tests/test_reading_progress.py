from fastapi.testclient import TestClient

from navigator.main import create_app


def test_reading_progress_survives_app_restart(tmp_path):
    database = tmp_path / "reading-progress.db"
    body = "第一段记录降雨时间。\n\n第二段核对样点读数。\n\n第三段整理维护日志。"
    with TestClient(create_app(database)) as client:
        document = client.post("/api/documents", json={
            "title": "阅读进度示例", "body": body,
        }).json()
        document_id = document["id"]
        initial = client.get(f"/api/reading-progress/{document_id}").json()
        assert initial["paragraph_count"] == 3
        assert initial["progress_percent"] == 0

        saved = client.patch(f"/api/reading-progress/{document_id}", json={
            "current_paragraph_id": "p0002",
            "read_paragraph_ids": ["p0001", "p9999"],
        }).json()
        assert saved["current_paragraph_id"] == "p0002"
        assert saved["read_paragraph_ids"] == ["p0001"]
        assert saved["progress_percent"] == 33
        listed = next(item for item in client.get("/api/reading-progress").json()
                      if item["document_id"] == document_id)
        assert listed["current_paragraph_id"] == "p0002"
        assert listed["progress_percent"] == 33

        later = client.post("/api/reading-queue", json={
            "document_id": document_id, "status": "snoozed",
        })
        assert later.status_code == 201
        saved_later = client.patch(f"/api/reading-queue/{document_id}", json={
            "status": "snoozed", "paragraph_id": "p0002",
        }).json()
        assert saved_later["status"] == "snoozed"
        assert saved_later["paragraph_id"] == "p0002"

    with TestClient(create_app(database)) as client:
        restored = client.get(f"/api/reading-progress/{document_id}").json()
        assert restored["current_paragraph_id"] == "p0002"
        assert restored["read_paragraph_ids"] == ["p0001"]
        assert restored["progress_percent"] == 33
        queue_reader = client.get(f"/api/reading-queue/{document_id}/reader").json()
        assert queue_reader["queue"]["status"] == "snoozed"
        assert queue_reader["queue"]["paragraph_id"] == "p0002"

