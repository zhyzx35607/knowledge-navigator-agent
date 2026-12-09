from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from navigator.main import create_app


EXAMPLES = Path(__file__).resolve().parents[1] / "examples" / "highlight_notebook"


def test_highlights_reopen_with_progress_order_and_source_markdown(tmp_path):
    database = tmp_path / "highlight-notebook.sqlite3"
    examples = (
        ("社区树荫步行记录.md", "条件一致的重复记录，才适合用来比较季节变化。",
         "回看时要核对天气和时段是否一致。"),
        ("街区树木养护交接.md", "先写下核查步骤，再记录是否补水，可以减少重复处理。",
         "这条记录能提醒团队把观察和处理分开。"),
    )
    documents = []

    with TestClient(create_app(database)) as client:
        for filename, quote, annotation in examples:
            body = (EXAMPLES / filename).read_text(encoding="utf-8")
            created = client.post("/api/documents", json={"title": filename, "body": body})
            assert created.status_code == 201
            source = created.json()
            documents.append((source, body, quote, annotation))

            progress = client.patch(f"/api/reading-progress/{source['id']}", json={
                "current_paragraph_id": "p0003",
                "read_paragraph_ids": ["p0001", "p0002"],
            })
            assert progress.status_code == 200

        topic = client.post("/api/highlight-notebooks", json={"name": "树木观察与养护"})
        assert topic.status_code == 201, topic.text
        topic_id = topic.json()["id"]

        saved = []
        for source, body, quote, annotation in documents:
            start = body.index(quote)
            response = client.post(f"/api/highlight-notebooks/{topic_id}/excerpts", json={
                "document_id": source["id"],
                "version": source["version"],
                "start": start,
                "end": start + len(quote),
                "quote": quote,
                "note": annotation,
            })
            assert response.status_code == 201, response.text
            saved.append(response.json()["excerpt"])

        changed = client.patch(
            f"/api/highlight-notebooks/{topic_id}/excerpts/{saved[0]['id']}",
            json={"note": "复核天气、时段和固定路线后再比较。"},
        )
        assert changed.status_code == 200
        moved = client.patch(
            f"/api/highlight-notebooks/{topic_id}/excerpts/{saved[1]['id']}",
            json={"position": 0},
        )
        assert moved.status_code == 200

        for excerpt in saved:
            location = parse_qs(urlsplit(excerpt["source_url"]).query)
            assert location["document_id"] == [excerpt["source_document_id"]]
            assert location["version"] == [str(excerpt["version"])]
            assert location["start"] == [str(excerpt["start"])]
            assert location["end"] == [str(excerpt["end"])]
            assert client.get(excerpt["source_url"]).status_code == 200

    with TestClient(create_app(database)) as client:
        restored = client.get(f"/api/highlight-notebooks/{topic_id}")
        assert restored.status_code == 200
        notebook = restored.json()
        excerpts = notebook["excerpts"]
        assert [item["source_title"] for item in excerpts] == [examples[1][0], examples[0][0]]
        assert [item["quote"] for item in excerpts] == [examples[1][1], examples[0][1]]
        assert excerpts[1]["note"] == "复核天气、时段和固定路线后再比较。"
        for excerpt in excerpts:
            location = parse_qs(urlsplit(excerpt["source_url"]).query)
            assert location["document_id"] == [excerpt["source_document_id"]]
            assert location["start"] == [str(excerpt["start"])]
            assert location["end"] == [str(excerpt["end"])]
            assert client.get(excerpt["source_url"]).status_code == 200

        for source, _, _, _ in documents:
            progress = client.get(f"/api/reading-progress/{source['id']}").json()
            assert progress["current_paragraph_id"] == "p0003"
            assert progress["read_paragraph_ids"] == ["p0001", "p0002"]

        exported = client.get(f"/api/highlight-notebooks/{topic_id}/export.md")
        assert exported.status_code == 200
        markdown = exported.text
        assert markdown.index(examples[1][1]) < markdown.index(examples[0][1])
        assert all(filename in markdown for filename, _, _ in examples)
        assert "复核天气、时段和固定路线后再比较。" in markdown
        assert all("字符 " in line for line in markdown.splitlines() if line.startswith("来源："))
        assert "来源索引" in markdown
