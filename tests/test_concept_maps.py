import json
from xml.etree import ElementTree

import httpx
from fastapi.testclient import TestClient

from navigator.main import create_app
from navigator.model import ModelClient, ModelConfig


def model_adapter(*, fabricated_reference=False):
    def respond(request):
        payload = json.loads(request.content)
        assert request.url.path == "/v1/chat/completions"
        assert payload["model"] == "concept-test"
        context = json.loads(payload["messages"][-1]["content"])
        by_document = {item["document_id"]: item["id"] for item in context["passages"]}
        assert len(by_document) == 2
        first, second = list(by_document.values())
        graph = {
            "nodes": [{"id": "a", "label": "Observation"},
                      {"id": "b", "label": "Evidence"},
                      {"id": "c", "label": "Learning"}],
            "relationships": [
                {"source": "a", "target": "c", "label": "supports",
                 "evidence_ids": ["outside-source" if fabricated_reference else first]},
                {"source": "b", "target": "c", "label": "supports", "evidence_ids": [second]},
                {"source": "a", "target": "b", "label": "informs", "evidence_ids": [first]},
            ],
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(graph)}}]})

    return ModelClient(ModelConfig("http://model.test/v1", "concept-test"),
                       transport=httpx.MockTransport(respond))


def create_map(client):
    documents = [client.post("/api/documents", json={"title": title, "body": body}).json()
                 for title, body in [
                     ("Observation notes", "Observation supplies evidence for learning."),
                     ("Study notes", "Evidence supports learning through careful comparison."),
                 ]]
    response = client.post("/api/concept-maps", json={
        "title": "Learning & evidence", "document_ids": [doc["id"] for doc in documents]})
    assert response.status_code == 201, response.text
    return response.json(), documents


def test_correction_survives_restart_and_exports_keep_source_references(tmp_path):
    database = tmp_path / "concepts.db"
    with TestClient(create_app(database, model_client=model_adapter())) as client:
        graph, documents = create_map(client)
        assert all(not edge["confirmed"] for edge in graph["relationships"])
        originals = {doc["id"]: doc for doc in documents}
        for edge in graph["relationships"]:
            for reference in edge["evidence"]:
                doc = originals[reference["document_id"]]
                assert reference["quote"] == doc["body"][reference["start"]:reference["end"]]
                assert (reference["version"], reference["digest"]) == (doc["version"], doc["digest"])
                assert client.get(reference["source_url"]).status_code == 200
        edge = graph["relationships"][0]
        response = client.patch(f"/api/concept-maps/{graph['id']}", json={
            "expected_revision": graph["revision"], "action": "rename_relationship",
            "relationship_id": edge["id"], "label": "helps explain", "confirmed": True})
        assert response.status_code == 200, response.text
        corrected = response.json()

    with TestClient(create_app(database)) as client:
        restored = client.get(f"/api/concept-maps/{graph['id']}").json()
        assert restored["revision"] == corrected["revision"]
        saved_edge = next(item for item in restored["relationships"] if item["id"] == edge["id"])
        assert saved_edge["label"] == "helps explain" and saved_edge["confirmed"]
        assert saved_edge["evidence"] == edge["evidence"]
        markdown = client.get(f"/api/concept-maps/{graph['id']}/export.md")
        svg = client.get(f"/api/concept-maps/{graph['id']}/export.svg")
        assert markdown.status_code == svg.status_code == 200
        assert "helps explain" in markdown.text
        root = ElementTree.fromstring(svg.text)
        assert "helps explain" in " ".join(root.itertext())
        svg_links = {link.attrib["href"] for link in root.findall("{http://www.w3.org/2000/svg}a")}
        for reference in saved_edge["evidence"]:
            assert reference["source_url"] in markdown.text
            assert reference["quote"] in markdown.text
            assert reference["source_url"] in svg_links


def test_merge_unions_evidence_and_removes_self_relationships(tmp_path):
    with TestClient(create_app(tmp_path / "merge.db", model_client=model_adapter())) as client:
        graph, documents = create_map(client)
        nodes = {item["label"]: item["id"] for item in graph["nodes"]}
        response = client.patch(f"/api/concept-maps/{graph['id']}", json={
            "expected_revision": graph["revision"], "action": "merge_nodes",
            "node_id": nodes["Observation"], "target_node_id": nodes["Evidence"]})
        assert response.status_code == 200, response.text
        merged = response.json()
        assert len(merged["nodes"]) == 2 and len(merged["relationships"]) == 1
        edge = merged["relationships"][0]
        assert edge["source"] == nodes["Evidence"] and edge["target"] == nodes["Learning"]
        assert {item["document_id"] for item in edge["evidence"]} == {doc["id"] for doc in documents}
        assert client.get(f"/api/concept-maps/{graph['id']}").json()["relationships"] == merged["relationships"]


def test_fabricated_evidence_and_invalid_edits_cannot_replace_saved_sources(tmp_path):
    database = tmp_path / "sources.db"
    with TestClient(create_app(database, model_client=model_adapter(fabricated_reference=True))) as client:
        docs = [client.post("/api/documents", json={"title": str(i), "body": f"Original passage {i}."}).json()
                for i in range(2)]
        response = client.post("/api/concept-maps", json={"title": "Invalid",
            "document_ids": [doc["id"] for doc in docs]})
        assert response.status_code == 502
        assert client.get("/api/concept-maps").json() == []

    with TestClient(create_app(database, model_client=model_adapter())) as client:
        graph, documents = create_map(client)
        url = f"/api/concept-maps/{graph['id']}"
        for revision, node_id, status in [(graph["revision"], "unknown", 422),
                                          (graph["revision"] + 1, graph["nodes"][0]["id"], 409)]:
            response = client.patch(url, json={"expected_revision": revision,
                "action": "remove_node", "node_id": node_id})
            assert response.status_code == status, response.text
            assert client.get(url).json() == graph
        source = documents[0]
        update = client.put(f"/api/documents/{source['id']}", json={
            "title": source["title"], "body": "The original passage has been replaced.",
            "expected_version": source["version"]})
        assert update.status_code == 200
        references = [item for edge in client.get(url).json()["relationships"]
                      for item in edge["evidence"] if item["document_id"] == source["id"]]
        assert references and all(item["stale"] for item in references)
        assert all(item["version"] == source["version"] and item["quote"] in source["body"]
                   for item in references)
