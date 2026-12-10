from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from navigator.main import create_app


def test_topic_summary_edit_sources_and_markdown_download(tmp_path):
    database = tmp_path / "reading-summary.sqlite3"
    source_body = (
        "# Field journal\n\nRain gauges need weekly checks after storms.\n\n"
        "Keep the spare batteries dry."
    )

    with TestClient(create_app(database)) as client:
        document = client.post("/api/documents", json={
            "title": "Field journal", "body": source_body,
        }).json()
        quote = "Rain gauges need weekly checks after storms."
        start = source_body.index(quote)
        note = client.post("/api/reading-notes", json={
            "document_id": document["id"], "quote": quote,
            "note": "Inspect them after severe weather.",
            "source_version": document["version"], "source_digest": document["digest"],
            "start": start, "end": start + len(quote),
        })
        assert note.status_code == 201, note.text
        note = note.json()

        created = client.post("/api/reading-summaries", json={
            "title": "Weather station maintenance", "note_ids": [note["id"]],
        })
        assert created.status_code == 201, created.text
        summary_id = created.json()["id"]
        assert created.json()["source_count"] == 1
        assert created.json()["sources"][0]["note_id"] == note["id"]
        assert created.json()["sources"][0]["reader_url"] == note["reader_url"]
        assert "Inspect them after severe weather." in created.json()["body"]

        changed_note = client.patch(f"/api/reading-notes/{note['id']}", json={
            "quote": "Keep the spare batteries dry.", "note": "Use a sealed case.",
        })
        assert changed_note.status_code == 200, changed_note.text
        stable_source = client.get(f"/api/reading-summaries/{summary_id}").json()["sources"][0]
        assert stable_source["quote"] == quote
        assert stable_source["note"] == "Inspect them after severe weather."
        assert stable_source["reader_url"] == stable_source["source_url"]
        assert stable_source["location_valid"] is False

        edited = client.patch(f"/api/reading-summaries/{summary_id}", json={
            "body": "Check instruments after storms and record the battery condition.",
        })
        assert edited.status_code == 200, edited.text
        assert edited.json()["body"].startswith("Check instruments")

        source_link = edited.json()["sources"][0]["reader_url"]
        source_location = parse_qs(urlsplit(source_link).query)
        assert source_location["document_id"] == [document["id"]]
        assert "start" not in source_location
        assert client.get(source_link).status_code == 200

    # Reopening the app proves that the editable text and its note association persist.
    with TestClient(create_app(database)) as client:
        restored = client.get(f"/api/reading-summaries/{summary_id}")
        assert restored.status_code == 200
        assert restored.json()["body"] == "Check instruments after storms and record the battery condition."
        assert restored.json()["sources"][0]["note_id"] == note["id"]

        download = client.get(f"/api/reading-summaries/{summary_id}/export.md")
        assert download.status_code == 200
        assert download.headers["content-type"].startswith("text/markdown")
        markdown = download.text
        assert "# Weather station maintenance" in markdown
        assert "Check instruments after storms" in markdown
        assert quote in markdown
        assert note["source_url"] in markdown
        assert "出处：" in markdown
