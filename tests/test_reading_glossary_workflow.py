import base64
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from navigator.main import create_app


def test_manual_term_survives_restart_search_and_returns_to_its_source(tmp_path):
    database = tmp_path / "reading-glossary.sqlite3"
    body = (
        "📚 城市雨洪观察\n\n"
        "海绵城市通过植被和土壤滞留雨水。\n\n"
        "🌱 下凹式绿地可降低径流峰值并促进下渗。"
    )
    other_body = "其他资料正文。"

    with TestClient(create_app(database)) as client:
        imported = client.post("/api/documents/import", json={"files": [
            {
                "filename": "城市雨洪观察.md",
                "content_base64": base64.b64encode(body.encode("utf-8")).decode("ascii"),
            },
            {
                "filename": "其他资料.txt",
                "content_base64": base64.b64encode(other_body.encode("utf-8")).decode("ascii"),
            },
        ]})
        assert imported.status_code == 201
        assert imported.json()["count"] == 2
        source_import, other_import = imported.json()["imported"]
        documents = {item["id"]: item for item in client.get("/api/documents").json()}
        source = documents[source_import["id"]]
        other = documents[other_import["id"]]
        assert source["body"] == body
        assert other["body"] == other_body

        term = "下凹式绿地"
        start = body.index(term)
        end = start + len(term)
        # The reader uses Array.from() code-point offsets, which agree with Python
        # indexing even when an earlier emoji occupies two UTF-16 code units.
        utf16_start = len(body[:start].encode("utf-16-le")) // 2
        assert utf16_start > start
        created = client.post("/api/reading-glossary", json={
            "document_id": source["id"], "term": term,
            "explanation": "可暂存雨水并帮助雨水下渗的绿地。",
            "quote": term, "paragraph_id": "p0003", "start": start,
            "end": end, "source_version": source["version"],
            "source_digest": source["digest"],
        })
        assert created.status_code == 201
        item_id = created.json()["id"]
        edited = client.patch(f"/api/reading-glossary/{item_id}", json={
            "explanation": "修改后的解释：低于周边地面的植被区域，可暂存并促进入渗。",
        })
        assert edited.status_code == 200

    with TestClient(create_app(database)) as client:
        matches = client.get("/api/reading-glossary", params={
            "query": "促进入渗", "document_id": source["id"],
        }).json()
        assert len(matches) == 1
        item = matches[0]
        assert item["id"] == item_id
        assert item["term"] == term
        assert item["explanation"].startswith("修改后的解释")
        assert item["quote"] == term and item["location_valid"] is True
        assert (item["start"], item["end"]) == (start, end)
        location = parse_qs(urlsplit(item["reader_url"]).query)
        assert location["document_id"] == [source["id"]]
        assert location["start"] == [str(start)]
        assert location["end"] == [str(end)]
        assert client.get("/api/reading-glossary", params={
            "query": "促进入渗", "document_id": other["id"],
        }).json() == []
