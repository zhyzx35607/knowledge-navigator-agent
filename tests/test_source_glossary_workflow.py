import csv
import io
import json

import httpx
from fastapi.testclient import TestClient

from navigator.main import create_app
from navigator.model import ModelClient, ModelConfig


def test_manual_glossary_aliases_source_specific_senses_edit_and_exports_survive_restart(tmp_path):
    database = tmp_path / "glossary.sqlite3"
    bodies = {
        "Wetland monitoring": "The Data Quality Index (DQI), also called the quality score, rates a station visit.",
        "Archive migration": "A Digitization Queue Item (DQI), also called the scan packet, is one import bundle.",
    }
    glossary_id = None
    entry_ids = {}

    with TestClient(create_app(database)) as client:
        sources = {}
        for title, body in bodies.items():
            created = client.post("/api/documents", json={"title": title, "body": body})
            assert created.status_code == 201
            sources[title] = created.json()

        created = client.post("/api/source-glossaries", json={
            "title": "Project language", "mode": "manual",
            "document_ids": [source["id"] for source in sources.values()],
        })
        assert created.status_code == 201, created.text
        glossary = created.json()
        glossary_id = glossary["id"]

        for title, definition, alias in (
            ("Wetland monitoring", "A 0–3 rating of station-visit data quality.", "quality score"),
            ("Archive migration", "One package of scans and metadata awaiting import.", "scan packet"),
        ):
            source = sources[title]
            body, needle = bodies[title], "also called the " + alias
            start = body.index(needle)
            response = client.post(f"/api/source-glossaries/{glossary_id}/entries", json={
                "term": "DQI", "definition": definition, "abbreviations": ["DQI"],
                "aliases": [alias], "source_document_id": source["id"],
                "evidence": [{"document_id": source["id"], "start": start,
                              "end": start + len(needle)}],
            })
            assert response.status_code == 201, response.text
            glossary = response.json()
            entry = next(item for item in glossary["entries"] if item["aliases"] == [alias])
            entry_ids[title] = entry["id"]
            assert entry["source_document_id"] == source["id"]
            assert entry["evidence"][0]["quote"] == body[start:start + len(needle)]

        for alias, expected_source in (("quality score", "Wetland monitoring"),
                                       ("scan packet", "Archive migration")):
            found = client.get(f"/api/source-glossaries/{glossary_id}", params={"q": alias}).json()
            assert [item["source_title"] for item in found["entries"]] == [expected_source]
        all_senses = client.get(f"/api/source-glossaries/{glossary_id}", params={"q": "DQI"}).json()
        assert len(all_senses["entries"]) == 2
        assert {entry["source_title"] for entry in all_senses["entries"]} == set(bodies)

        edited = next(entry for entry in glossary["entries"] if entry["id"] == entry_ids["Wetland monitoring"])
        body = bodies["Wetland monitoring"]
        needle = "also called the quality score"
        start = body.index(needle)
        response = client.patch(
            f"/api/source-glossaries/{glossary_id}/entries/{edited['id']}", json={
                "expected_revision": glossary["revision"], "term": edited["term"],
                "definition": "The team's reviewed 0–3 station-visit quality rating.",
                "abbreviations": edited["abbreviations"], "aliases": edited["aliases"],
                "source_document_id": edited["source_document_id"],
                "evidence": [{"document_id": edited["source_document_id"], "start": start,
                              "end": start + len(needle)}],
            })
        assert response.status_code == 200, response.text
        edited_glossary = response.json()

    with TestClient(create_app(database)) as client:
        restored = client.get(f"/api/source-glossaries/{glossary_id}").json()
        assert restored["revision"] == edited_glossary["revision"]
        assert len(restored["entries"]) == 2
        wetland = next(entry for entry in restored["entries"] if entry["id"] == entry_ids["Wetland monitoring"])
        assert wetland["definition"] == "The team's reviewed 0–3 station-visit quality rating."
        assert wetland["evidence"][0]["title"] == "Wetland monitoring"
        assert wetland["evidence"][0]["quote"] == "also called the quality score"
        assert wetland["evidence"][0]["source_url"].startswith("/?document_id=")

        markdown = client.get(f"/api/source-glossaries/{glossary_id}/export.md")
        csv_export = client.get(f"/api/source-glossaries/{glossary_id}/export.csv")
        assert markdown.status_code == csv_export.status_code == 200
        assert "The team's reviewed 0–3 station-visit quality rating." in markdown.text
        assert "Wetland monitoring" in markdown.text and "Archive migration" in markdown.text
        assert "also called the quality score" in markdown.text
        assert "also called the scan packet" in markdown.text
        rows = list(csv.DictReader(io.StringIO(csv_export.text)))
        assert len(rows) == 2
        assert {row["source"] for row in rows} == set(bodies)
        assert all("/?document_id=" in row["evidence"] for row in rows)


def test_provider_generation_uses_only_selected_sources_and_their_evidence(tmp_path):
    selected_ids = set()
    seen_evidence = {}

    def respond(request):
        payload = json.loads(request.content)
        context = json.loads(payload["messages"][-1]["content"])
        assert {source["document_id"] for source in context["sources"]} == selected_ids
        assert "Excluded notes" not in json.dumps(context)
        passages = context["passages"]
        by_document = {passage["document_id"]: passage for passage in passages}
        assert set(by_document) == selected_ids
        seen_evidence.update({passage["id"]: passage["document_id"] for passage in passages})
        entries = [
            {"term": "DQI", "definition": "A station-visit data rating.",
             "abbreviations": ["DQI"], "aliases": ["quality score"],
             "evidence_ids": [by_document[wetland_id]["id"]]},
            {"term": "DQI", "definition": "A package of scans and metadata.",
             "abbreviations": ["DQI"], "aliases": ["scan packet"],
             "evidence_ids": [by_document[archive_id]["id"]]},
        ]
        assert all(entry["evidence_ids"][0] in seen_evidence for entry in entries)
        return httpx.Response(200, json={"choices": [{"message": {
            "content": json.dumps({"entries": entries}),
        }}]})

    model = ModelClient(ModelConfig("http://glossary.test/v1", "glossary-test"),
                        transport=httpx.MockTransport(respond))
    with TestClient(create_app(tmp_path / "generated-glossary.sqlite3", model_client=model)) as client:
        bodies = {
            "Wetland monitoring": "In the marsh project, DQI (Data Quality Index) rates a station visit; the team calls it the quality score.",
            "Archive migration": "In archive operations, DQI (Digitization Queue Item) is a scan packet of images and metadata.",
            "Excluded notes": "Unselected project notes contain a different DQI meaning and must stay outside this glossary.",
        }
        documents = {}
        for title, body in bodies.items():
            response = client.post("/api/documents", json={"title": title, "body": body})
            assert response.status_code == 201
            documents[title] = response.json()

        wetland_id = documents["Wetland monitoring"]["id"]
        archive_id = documents["Archive migration"]["id"]
        selected_ids.update((wetland_id, archive_id))
        generated = client.post("/api/source-glossaries", json={
            "title": "Generated project language", "mode": "generate",
            "document_ids": [wetland_id, archive_id],
        })
        assert generated.status_code == 201, generated.text
        glossary = generated.json()
        assert {entry["term"] for entry in glossary["entries"]} == {"DQI"}
        assert len(glossary["entries"]) == 2
        assert {entry["source_document_id"] for entry in glossary["entries"]} == selected_ids
        assert {entry["aliases"][0] for entry in glossary["entries"]} == {"quality score", "scan packet"}
        for entry in glossary["entries"]:
            assert entry["evidence"]
            for reference in entry["evidence"]:
                assert reference["citation_id"] in seen_evidence
                assert reference["document_id"] == seen_evidence[reference["citation_id"]]
                source = next(doc for doc in documents.values() if doc["id"] == reference["document_id"])
                assert reference["quote"] == source["body"][reference["start"]:reference["end"]]
