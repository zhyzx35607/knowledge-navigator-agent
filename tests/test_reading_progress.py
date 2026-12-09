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

    with TestClient(create_app(database)) as client:
        restored = client.get(f"/api/reading-progress/{document_id}").json()
        assert restored["current_paragraph_id"] == "p0002"
        assert restored["read_paragraph_ids"] == ["p0001"]
        assert restored["progress_percent"] == 33

