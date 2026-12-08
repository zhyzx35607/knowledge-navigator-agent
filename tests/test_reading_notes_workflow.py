from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from navigator.main import create_app


def test_reading_notes_filter_reopen_reanchor_export_and_delete(tmp_path):
    database = tmp_path / "reading-notes.sqlite3"
    sources = {
        "Field journal": "# Field journal\n\nRain gauges need weekly checks after storms.\n\nKeep the spare batteries dry.",
        "Archive guide": "# Archive guide\n\nA clear filename preserves context during handoff.",
    }
    notes = {}

    with TestClient(create_app(database)) as client:
        documents = {}
        for title, body in sources.items():
            response = client.post("/api/documents", json={"title": title, "body": body})
            assert response.status_code == 201
            documents[title] = response.json()

        first_quote = "Rain gauges need weekly checks after storms."
        first_start = sources["Field journal"].index(first_quote)
        for title, quote, annotation in (
            ("Field journal", first_quote, "Compare this with the Thursday inspection log."),
            ("Archive guide", "A clear filename preserves context during handoff.",
             "Use this rule for exported reading notes."),
        ):
            source = documents[title]
            saved = client.post("/api/reading-notes", json={
                "document_id": source["id"], "quote": quote, "note": annotation,
                "source_version": source["version"], "source_digest": source["digest"],
                "start": sources[title].index(quote),
                "end": sources[title].index(quote) + len(quote),
            })
            assert saved.status_code == 201, saved.text
            notes[title] = saved.json()
            assert notes[title]["quote"] == quote
            assert notes[title]["location_valid"] is True

        field_notes = client.get("/api/reading-notes", params={
            "document_id": documents["Field journal"]["id"],
        }).json()
        assert [item["id"] for item in field_notes] == [notes["Field journal"]["id"]]
        assert client.get("/api/reading-notes", params={"q": "Thursday inspection"}).json()[0]["id"] == notes["Field journal"]["id"]
        assert client.get("/api/reading-notes", params={"q": "exported reading notes"}).json()[0]["id"] == notes["Archive guide"]["id"]

        location = parse_qs(urlsplit(notes["Field journal"]["reader_url"]).query)
        assert location["document_id"] == [documents["Field journal"]["id"]]
        assert location["read"] == ["1"]
        assert location["version"] == [str(documents["Field journal"]["version"])]
        assert location["start"] == [str(first_start)]
        assert location["end"] == [str(first_start + len(first_quote))]
        assert client.get(notes["Field journal"]["reader_url"]).status_code == 200

        changed = client.put(f"/api/documents/{documents['Field journal']['id']}", json={
            "title": "Field journal",
            "body": "# Field journal\n\nRain gauges need monthly checks after storms.\n\nKeep the spare batteries dry.",
            "entry_ids": [],
        })
        assert changed.status_code == 200
        stale = client.get(f"/api/reading-notes/{notes['Field journal']['id']}").json()
        assert stale["quote"] == first_quote
        assert stale["location_valid"] is False
        stale_location = parse_qs(urlsplit(stale["reader_url"]).query)
        assert stale_location == {
            "document_id": [documents["Field journal"]["id"]],
            "read": ["1"],
            "location_valid": ["0"],
        }

        edited = client.patch(f"/api/reading-notes/{notes['Field journal']['id']}", json={
            "note": "Check weekly during the wet season; compare the Thursday log.",
        })
        assert edited.status_code == 200
        assert client.delete(f"/api/reading-notes/{notes['Archive guide']['id']}").status_code == 204

    with TestClient(create_app(database)) as client:
        restored = client.get(f"/api/reading-notes/{notes['Field journal']['id']}").json()
        assert restored["note"].startswith("Check weekly during the wet season")
        exported = client.get("/api/reading-notes/export.md")
        assert exported.status_code == 200
        assert "### 原文摘录" in exported.text and first_quote in exported.text
        assert "### 我的旁注" in exported.text and restored["note"] in exported.text
        assert "Field journal" in exported.text
        assert "Archive guide" not in exported.text


def test_editing_excerpt_revalidates_and_updates_its_anchor(tmp_path):
    database = tmp_path / "reading-note-edit-excerpt.sqlite3"
    body = "# Field journal\n\nRain gauges need weekly checks after storms.\n\nKeep the spare batteries dry."

    with TestClient(create_app(database)) as client:
        source = client.post("/api/documents", json={"title": "Field journal", "body": body}).json()
        quote = "weekly checks after storms"
        start = body.index(quote)
        saved = client.post("/api/reading-notes", json={
            "document_id": source["id"], "quote": quote, "note": "Compare the inspection log.",
            "source_version": source["version"], "source_digest": source["digest"],
            "start": start, "end": start + len(quote),
        })
        assert saved.status_code == 201
        note_id = saved.json()["id"]

        edited_quote = "checks after storms"
        edited_start = body.index(edited_quote)
        edited = client.patch(f"/api/reading-notes/{note_id}", json={"quote": edited_quote})
        assert edited.status_code == 200
        assert (edited.json()["quote"], edited.json()["start"], edited.json()["end"]) == (
            edited_quote, edited_start, edited_start + len(edited_quote),
        )

        missing_quote = client.patch(f"/api/reading-notes/{note_id}", json={"quote": "not in the source"})
        assert missing_quote.status_code == 400
        assert client.get(f"/api/reading-notes/{note_id}").json()["quote"] == edited_quote

        changed_body = body.replace(edited_quote, "monthly safety inspections")
        changed = client.put(f"/api/documents/{source['id']}", json={
            "title": "Field journal", "body": changed_body, "entry_ids": [],
        })
        assert changed.status_code == 200
        stale_edit = client.patch(f"/api/reading-notes/{note_id}", json={"quote": edited_quote})
        assert stale_edit.status_code == 400

        repaired_quote = "monthly safety inspections"
        repaired_start = changed_body.index(repaired_quote)
        repaired = client.patch(f"/api/reading-notes/{note_id}", json={"quote": repaired_quote}).json()
        location = parse_qs(urlsplit(repaired["reader_url"]).query)
        assert repaired["quote"] == repaired_quote and repaired["note"] == "Compare the inspection log."
        assert repaired["source_version"] == changed.json()["version"]
        assert (repaired["start"], repaired["end"]) == (repaired_start, repaired_start + len(repaired_quote))
        assert location["document_id"] == [source["id"]]
        assert location["version"] == [str(changed.json()["version"])]
        assert location["start"] == [str(repaired_start)]
        assert location["end"] == [str(repaired_start + len(repaired_quote))]


def test_reading_note_reanchors_duplicate_quote_by_saved_context(tmp_path):
    database = tmp_path / "reading-notes-reanchor.sqlite3"
    quote = "A sentence worth remembering."
    before = "A" * 110
    after = "B" * 110
    original_body = before + quote + after

    with TestClient(create_app(database)) as client:
        source = client.post("/api/documents", json={
            "title": "Field notes", "body": original_body,
        }).json()
        start = len(before)
        saved = client.post("/api/reading-notes", json={
            "document_id": source["id"],
            "quote": quote,
            "note": "Keep the surrounding context with this excerpt.",
            "source_version": source["version"],
            "source_digest": source["digest"],
            "start": start,
            "end": start + len(quote),
        })
        assert saved.status_code == 201, saved.text

        updated_body = "C" * len(before) + quote + "\n\n" + before + quote + after
        changed = client.put(f"/api/documents/{source['id']}", json={
            "title": "Field notes", "body": updated_body, "entry_ids": [],
        })
        assert changed.status_code == 200

        restored = client.get(f"/api/reading-notes/{saved.json()['id']}").json()
        moved_start = updated_body.rfind(quote)
        assert restored["location_valid"] is True
        assert restored["location_updated"] is True
        assert restored["start"] == moved_start
        assert restored["end"] == moved_start + len(quote)
        location = parse_qs(urlsplit(restored["reader_url"]).query)
        assert location["start"] == [str(moved_start)]
