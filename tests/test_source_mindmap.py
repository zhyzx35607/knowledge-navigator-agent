import json
from urllib.parse import parse_qs, urlsplit
from xml.etree import ElementTree

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient

from knowledge_navigator_agent.source_mindmap import SourceMindmaps, create_router
from navigator.main import create_app
from navigator.model import ModelClient, ModelConfig
from navigator.store import Store


def provider(*, invalid_reference=False):
    def respond(request):
        payload = json.loads(request.content)
        context = json.loads(payload["messages"][-1]["content"])
        passages = context["passages"]
        first, second = passages[0], passages[-1]
        evidence = "invented:passage" if invalid_reference else first["citation_id"]
        proposal = {"nodes": [
            {"id": "root", "label": "Learning", "parent_id": None, "evidence_ids": [evidence]},
            {"id": "observation", "label": "Observation", "parent_id": "root",
             "evidence_ids": [first["citation_id"]]},
            {"id": "review", "label": "Review", "parent_id": "root",
             "evidence_ids": [second["citation_id"]]},
        ]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(proposal)}}]})

    return ModelClient(ModelConfig("http://provider.test/v1", "topic-test"),
                       transport=httpx.MockTransport(respond))


def app_for(database, *, invalid_reference=False):
    store = Store(database)
    store.initialize()
    maps = SourceMindmaps(store)
    maps.initialize()
    app = FastAPI()
    app.include_router(create_router(store, provider(invalid_reference=invalid_reference), maps))
    return app, store


def create_map(client, store):
    source_ids = []
    for index, body in enumerate((
        "# Learning\n\nObservation supplies an initial learning signal.\n\nReview changes what we notice.",
        "# Practice\n\nReview helps learners check a study method.\n\nPractice builds knowledge over time.",
    )):
        document_id = f"source-{index}"
        store.put(document_id, f"Source {index}", body, [])
        source_ids.append(document_id)
    response = client.post("/api/source-mindmaps", json={
        "title": "Learning", "document_ids": source_ids})
    assert response.status_code == 201, response.text
    return response.json(), source_ids


def test_passages_edits_reopening_and_both_exports(tmp_path):
    database = tmp_path / "mindmaps.sqlite3"
    app, store = app_for(database)
    with TestClient(app) as client:
        mindmap, source_ids = create_map(client, store)
        originals = {source_id: store.get(source_id) for source_id in source_ids}
        generated = [node for node in mindmap["nodes"] if node["origin"] == "generated"]
        assert len(generated) == 3
        for node in generated:
            assert node["evidence"]
            for evidence in node["evidence"]:
                source = originals[evidence["document_id"]]
                assert evidence["citation_id"] in {
                    item["citation_id"] for item in store.read_chunks([evidence["citation_id"]], [evidence["document_id"]])}
                assert evidence["quote"] == source["body"][evidence["start"]:evidence["end"]]
                parsed = parse_qs(urlsplit(evidence["source_url"]).query)
                assert parsed["document_id"] == [evidence["document_id"]]
                assert parsed["citation_id"] == [evidence["citation_id"]]
                assert int(parsed["start"][0]) == evidence["start"]
                assert int(parsed["end"][0]) == evidence["end"]

        added = client.patch(f"/api/source-mindmaps/{mindmap['id']}", json={
            "expected_revision": mindmap["revision"], "action": "add_node",
            "parent_id": "root", "label": "My question"})
        assert added.status_code == 200, added.text
        unsupported = next(node for node in added.json()["nodes"] if node["label"] == "My question")
        assert unsupported["origin"] == "user" and unsupported["evidence"] == []
        renamed = client.patch(f"/api/source-mindmaps/{mindmap['id']}", json={
            "expected_revision": added.json()["revision"], "action": "rename_node",
            "node_id": unsupported["id"], "label": "Review prompt"})
        assert renamed.status_code == 200, renamed.text
        saved = renamed.json()
        saved_node = next(node for node in saved["nodes"] if node["id"] == unsupported["id"])
        moved = client.patch(f"/api/source-mindmaps/{mindmap['id']}", json={
            "expected_revision": saved["revision"], "action": "move_node",
            "node_id": "review", "parent_id": "root", "position": 0})
        assert moved.status_code == 200, moved.text
        current = moved.json()
        assert next(node for node in current["nodes"] if node["id"] == "review")["position"] == 0
        saved_view = client.patch(f"/api/source-mindmaps/{mindmap['id']}", json={
            "expected_revision": current["revision"], "action": "set_view",
            "x": 20, "y": 35, "zoom": 1.4})
        assert saved_view.status_code == 200
        saved = saved_view.json()

    reopened = SourceMindmaps(store).get(mindmap["id"])
    assert reopened["revision"] == saved["revision"]
    assert reopened["viewport"] == {"x": 20, "y": 35, "zoom": 1.4}
    restored_node = next(node for node in reopened["nodes"] if node["id"] == saved_node["id"])
    assert restored_node["label"] == "Review prompt" and restored_node["origin"] == "user"
    assert restored_node["evidence"] == []

    with TestClient(app) as client:
        markdown = client.get(f"/api/source-mindmaps/{mindmap['id']}/export.md")
        svg = client.get(f"/api/source-mindmaps/{mindmap['id']}/export.svg")
        assert markdown.status_code == svg.status_code == 200
        assert "Unsupported user-added node" in markdown.text and "Review prompt" in markdown.text
        assert all(item in markdown.text for item in source_ids)
        assert all(reference["citation_id"] in markdown.text for node in reopened["nodes"]
                   for reference in node["evidence"])
        root = ElementTree.fromstring(svg.text)
        text = " ".join(root.itertext())
        assert "Review prompt" in text and "Unsupported user-added node" in text
        links = [item.attrib["href"] for item in root.findall(".//{http://www.w3.org/2000/svg}a")]
        assert any("citation_id=" in url for url in links)
        assert "model-suggested" in text.lower()


def test_unknown_citation_and_unsafe_move_are_rejected(tmp_path):
    bad_app, bad_store = app_for(tmp_path / "bad.sqlite3", invalid_reference=True)
    with TestClient(bad_app) as client:
        bad_store.put("only-source", "Source", "An indexed source passage.", [])
        response = client.post("/api/source-mindmaps", json={
            "title": "Bad map", "document_ids": ["only-source"]})
        assert response.status_code == 502

    app, store = app_for(tmp_path / "good.sqlite3")
    with TestClient(app) as client:
        mindmap, _ = create_map(client, store)
        response = client.patch(f"/api/source-mindmaps/{mindmap['id']}", json={
            "expected_revision": mindmap["revision"], "action": "move_node",
            "node_id": "root", "parent_id": "review"})
        assert response.status_code == 422
        valid = client.patch(f"/api/source-mindmaps/{mindmap['id']}", json={
            "expected_revision": mindmap["revision"], "action": "rename_node",
            "node_id": "observation", "label": "Field notes"})
        assert valid.status_code == 200
        stale_revision = client.patch(f"/api/source-mindmaps/{mindmap['id']}", json={
            "expected_revision": mindmap["revision"], "action": "rename_node",
            "node_id": "observation", "label": "Old edit"})
        assert stale_revision.status_code == 409


def test_source_reader_resolves_the_exact_saved_version(tmp_path):
    with TestClient(create_app(tmp_path / "source-version.sqlite3", model_client=provider())) as client:
        original = client.post("/api/documents", json={
            "title": "Versioned source", "body": "First exact passage."}).json()
        revised = client.put(f"/api/documents/{original['id']}", json={
            "title": original["title"], "body": "A later passage.",
            "expected_version": original["version"]})
        assert revised.status_code == 200
        saved = client.get(f"/api/documents/{original['id']}/versions/1")
        assert saved.status_code == 200
        assert saved.json()["body"] == "First exact passage."
