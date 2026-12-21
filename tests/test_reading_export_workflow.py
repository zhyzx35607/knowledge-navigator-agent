import sqlite3

from fastapi.testclient import TestClient

from navigator.main import create_app


def test_filtered_reading_export_contains_real_progress_notes_and_source_links(tmp_path):
    database = tmp_path / "reading-export.sqlite3"
    selected_body = "第一段核对巡检时间。\n\n第二段记录雨量读数。\n\n第三段整理维护结论。"
    with TestClient(create_app(database)) as client:
        selected = client.post("/api/documents", json={
            "title": "雨量巡检记录", "body": selected_body,
        }).json()
        excluded = client.post("/api/documents", json={
            "title": "备用电池说明", "body": "保持电池干燥并定期检查。",
        }).json()
        never_opened = client.post("/api/documents", json={
            "title": "未读检查清单", "body": "先清点工具。\n\n再核验设备。",
        }).json()

        for document in (selected, excluded):
            assert client.post(f"/api/reading-history/{document['id']}/open").status_code == 200

        with sqlite3.connect(database) as connection:
            connection.execute(
                "UPDATE recent_reading SET opened_at=? WHERE document_id=?",
                ("2026-01-02T01:00:00+00:00", selected["id"]),
            )
            connection.execute(
                "UPDATE recent_reading SET opened_at=? WHERE document_id=?",
                ("2026-01-02T08:00:00+00:00", excluded["id"]),
            )

        sources = client.get("/api/reading-export/sources")
        assert sources.status_code == 200
        assert {item["document_id"] for item in sources.json()} == {
            selected["id"], excluded["id"],
        }
        progress = client.patch(f"/api/reading-progress/{selected['id']}", json={
            "current_paragraph_id": "p0002",
            "read_paragraph_ids": ["p0001", "p0002"],
        })
        assert progress.status_code == 200
        assert progress.json()["progress_percent"] == 67

        quote = "第二段记录雨量读数。"
        note = "下次对照周四的现场巡检表。"
        saved_note = client.post("/api/reading-notes", json={
            "document_id": selected["id"], "quote": quote, "note": note,
            "source_version": selected["version"], "source_digest": selected["digest"],
            "start": selected_body.index(quote),
            "end": selected_body.index(quote) + len(quote),
        })
        assert saved_note.status_code == 201, saved_note.text

        exported = client.get("/api/reading-export.md", params={
            "from_date": "2026-01-01",
            "to_date": "2026-01-01",
            "from_at": "2026-01-01T08:00:00+00:00",
            "before_at": "2026-01-02T08:00:00+00:00",
            "document_id": selected["id"],
        })
        assert exported.status_code == 200, exported.text
        assert "text/markdown" in exported.headers["content-type"]
        assert "attachment;" in exported.headers["content-disposition"]
        assert f"打开《雨量巡检记录》](http://testserver/?document_id={selected['id']}" in exported.text
        assert "67%" in exported.text
        assert quote in exported.text and note in exported.text
        assert "备用电池说明" not in exported.text

        selected_export = client.get("/api/reading-export/selected.md", params=[
            ("document_ids", selected["id"]),
            ("document_ids", never_opened["id"]),
            ("document_ids", selected["id"]),
        ])
        assert selected_export.status_code == 200, selected_export.text
        assert "attachment;" in selected_export.headers["content-disposition"]
        assert f"打开《雨量巡检记录》](http://testserver/?document_id={selected['id']}" in selected_export.text
        assert "67%" in selected_export.text
        assert quote in selected_export.text and note in selected_export.text
        assert "未读检查清单" in selected_export.text
        assert "备用电池说明" not in selected_export.text

        outside_range = client.get("/api/reading-export.md", params={
            "from_at": "2026-01-02T08:00:00+00:00",
            "before_at": "2026-01-03T08:00:00+00:00",
        })
        assert outside_range.status_code == 200
        assert "雨量巡检记录" not in outside_range.text

