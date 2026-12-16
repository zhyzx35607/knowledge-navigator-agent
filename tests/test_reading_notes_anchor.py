from urllib.parse import parse_qs, urlsplit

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


def test_rendered_markdown_excerpt_keeps_verified_paragraph_anchor(tmp_path):
    with TestClient(create_app(tmp_path / "reading-notes.sqlite3")) as client:
        body = "巡查人员记录了**明显变化**，随后补充了现场情况。"
        source = client.post("/api/documents", json={
            "title": "巡查记录", "body": body,
        }).json()
        quote = "明显变化"
        rendered_start = body.index(quote) - 2

        response = client.post("/api/reading-notes", json={
            "document_id": source["id"], "quote": quote, "paragraph_id": "p0001",
            "start": rendered_start, "end": rendered_start + len(quote),
        })

        assert response.status_code == 201
        saved = response.json()
        assert saved["quote"] == quote
        assert saved["paragraph_id"] == "p0001"
        assert saved["start"] is None
        assert saved["end"] is None


def test_rendered_markdown_excerpt_without_offsets_keeps_verified_paragraph_anchor(tmp_path):
    with TestClient(create_app(tmp_path / "reading-notes-no-offsets.sqlite3")) as client:
        body = "巡查人员记录了**明显变化**，随后补充了现场情况。"
        source = client.post("/api/documents", json={
            "title": "巡查记录", "body": body,
        }).json()

        response = client.post("/api/reading-notes", json={
            "document_id": source["id"], "quote": "记录了明显变化", "paragraph_id": "p0001",
        })

        assert response.status_code == 201
        saved = response.json()
        assert saved["paragraph_id"] == "p0001"
        assert saved["start"] is None
        assert saved["end"] is None


def test_excerpt_without_offsets_cannot_claim_a_different_paragraph(tmp_path):
    with TestClient(create_app(tmp_path / "reading-notes-wrong-paragraph.sqlite3")) as client:
        source = client.post("/api/documents", json={
            "title": "野外记录", "body": "第一段原文。\n\n第二段原文。",
        }).json()

        response = client.post("/api/reading-notes", json={
            "document_id": source["id"], "quote": "第二段原文。", "paragraph_id": "p0001",
        })

        assert response.status_code == 400
        assert client.get("/api/reading-notes").json() == []


def test_rendered_markdown_excerpt_rejects_text_outside_selected_paragraph(tmp_path):
    with TestClient(create_app(tmp_path / "reading-notes.sqlite3")) as client:
        source = client.post("/api/documents", json={
            "title": "巡查记录", "body": "本段记录了**明显变化**。\n\n另一段写有不同内容。",
        }).json()

        response = client.post("/api/reading-notes", json={
            "document_id": source["id"], "quote": "另一段写有不同内容", "paragraph_id": "p0001",
            "start": 0, "end": len("另一段写有不同内容"),
        })

        assert response.status_code == 400
        assert client.get("/api/reading-notes").json() == []


def test_moved_unique_excerpt_keeps_note_without_guessing_location(tmp_path):
    with TestClient(create_app(tmp_path / "reading-notes.sqlite3")) as client:
        original_body = "观察记录\n\n旧段落包含一段需要保留的摘录。\n\n目标段记录了其他情况。"
        source = client.post("/api/documents", json={
            "title": "观察记录", "body": original_body,
        }).json()
        quote = "需要保留的摘录"
        start = original_body.index(quote)
        saved = client.post("/api/reading-notes", json={
            "document_id": source["id"], "quote": quote, "note": "之后回看现场记录。",
            "source_version": source["version"], "source_digest": source["digest"],
            "start": start, "end": start + len(quote),
        })
        assert saved.status_code == 201

        updated_body = "观察记录\n\n旧段落不再包含摘录。\n\n目标段新增了需要保留的摘录，需重新核对。"
        changed = client.put(f"/api/documents/{source['id']}", json={
            "title": "观察记录", "body": updated_body, "entry_ids": [],
        })
        assert changed.status_code == 200

        restored = client.get(f"/api/reading-notes/{saved.json()['id']}").json()
        assert restored["quote"] == quote
        assert restored["note"] == "之后回看现场记录。"
        assert restored["location_valid"] is False
        location = parse_qs(urlsplit(restored["reader_url"]).query)
        assert location["location_valid"] == ["0"]
        assert "start" not in location
        assert quote in client.get("/api/reading-notes/export.md").text


def test_rendered_excerpt_without_offsets_is_not_relocated_after_source_change(tmp_path):
    with TestClient(create_app(tmp_path / "rendered-reading-notes.sqlite3")) as client:
        original = "第一段包含 **需要回看的句子**，并保留现场说明。\n\n另一段记录其他信息。"
        source = client.post("/api/documents", json={"title": "现场记录", "body": original}).json()
        quote = "需要回看的句子"
        rendered_start = original.index(quote) - 2
        saved = client.post("/api/reading-notes", json={
            "document_id": source["id"], "quote": quote, "note": "对照纸本记录。",
            "paragraph_id": "p0001", "start": rendered_start,
            "end": rendered_start + len(quote),
        })
        assert saved.status_code == 201
        assert saved.json()["start"] is None

        changed = "第一段已改写。\n\n后来补入了需要回看的句子，位置已经变化。"
        assert client.put(f"/api/documents/{source['id']}", json={
            "title": "现场记录", "body": changed, "entry_ids": [],
        }).status_code == 200

        restored = client.get(f"/api/reading-notes/{saved.json()['id']}").json()
        assert restored["quote"] == quote
        assert restored["note"] == "对照纸本记录。"
        assert restored["location_valid"] is False
        location = parse_qs(urlsplit(restored["reader_url"]).query)
        assert location["location_valid"] == ["0"]
        assert "start" not in location
