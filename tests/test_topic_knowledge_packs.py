import base64
import copy
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from navigator.exporting import block, topic_pack_markdown
from navigator.main import create_app


def import_and_search(client, *, filename, body, query):
    imported = client.post("/api/documents/import", json={"files": [{
        "filename": filename,
        "content_base64": base64.b64encode(body.encode()).decode(),
    }]})
    assert imported.status_code == 201, imported.text
    document_id = imported.json()["imported"][0]["id"]
    searched = client.post("/api/search", json={
        "query": query,
        "document_ids": [document_id],
        "entry_ids": [],
        "mode": "local",
        "retrieval_method": "bm25",
    })
    assert searched.status_code == 200, searched.text
    return document_id, searched.json()


def test_topic_pack_survives_restart_and_exports_saved_research(tmp_path, monkeypatch):
    database = tmp_path / "topic-packs.sqlite3"
    body = "OrchidPackToken blooms beside the old stone path."
    with TestClient(create_app(database)) as client:
        document_id, research = import_and_search(
            client, filename="orchid-source.md", body=body, query="OrchidPackToken")
        before_ids = {item["id"] for item in client.get("/api/research").json()}

        def unexpected_call(*args, **kwargs):
            pytest.fail("topic-pack operations must not retrieve, call a model, or save research")

        monkeypatch.setattr(client.app.state.retriever, "search", unexpected_call)
        monkeypatch.setattr(client.app.state.model, "next_action", unexpected_call)
        monkeypatch.setattr(client.app.state.store, "save_research", unexpected_call)
        response = client.post("/api/topic-packs", json={
            "name": "Orchid field notes", "research_id": research["research_id"],
        })
        assert response.status_code == 201, response.text
        pack = response.json()
        assert pack["research_id"] == research["research_id"]
        assert pack["query"] == research["query"]
        assert pack["answer"] == research["answer"]
        for key, value in research["citations"][0].items():
            assert pack["citations"][0][key] == value
        assert pack["citations"][0]["document_id"] == document_id

        assert client.get("/api/topic-packs", params={"name": "Orchid field notes"}).json()[0]["id"] == pack["id"]
        assert client.get(f"/api/topic-packs/{pack['id']}").status_code == 200
        assert client.get(f"/api/topic-packs/{pack['id']}/export.md").status_code == 200
        assert {item["id"] for item in client.get("/api/research").json()} == before_ids

    with TestClient(create_app(database)) as client:
        listing = client.get("/api/topic-packs", params={"name": "Orchid field notes"})
        assert listing.status_code == 200
        assert len(listing.json()) == 1
        assert listing.json()[0]["id"] == pack["id"]
        saved = client.get(f"/api/topic-packs/{pack['id']}")
        assert saved.status_code == 200
        assert saved.json()["query"] == "OrchidPackToken"
        assert saved.json()["citations"][0]["quote"] == body

        exported = client.get(f"/api/topic-packs/{pack['id']}/export.md")
        assert exported.status_code == 200
        assert "text/markdown" in exported.headers["content-type"]
        assert "attachment;" in exported.headers["content-disposition"]
        markdown = exported.text
        assert "# 主题知识包" in markdown
        assert "## 问题" in markdown and "## 回答" in markdown and "## 来源 1" in markdown
        assert "Orchid field notes" in markdown and research["answer"] in markdown
        assert saved.json()["citations"][0]["title"] in markdown
        assert saved.json()["citations"][0]["digest"] in markdown
        assert body in markdown


def test_topic_pack_freshness_and_historical_source_link_survive_deletion(tmp_path):
    database = tmp_path / "topic-pack-history.sqlite3"
    original_body = "OrchidPackToken blooms beside the old stone path."
    with TestClient(create_app(database)) as client:
        document_id, research = import_and_search(
            client, filename="orchid-history.md", body=original_body, query="OrchidPackToken")
        citation = research["citations"][0]
        created = client.post("/api/topic-packs", json={
            "name": "Saved orchid source", "research_id": research["research_id"],
        })
        assert created.status_code == 201, created.text
        pack_id = created.json()["id"]

        relocated_body = "A prefatory sentence moves the source.\n" + original_body
        updated = client.put(f"/api/documents/{document_id}", json={
            "title": "Orchid history updated", "body": relocated_body, "expected_version": 1,
        })
        assert updated.status_code == 200, updated.text
        relocated = client.get(f"/api/topic-packs/{pack_id}").json()["citations"][0]
        assert relocated["freshness"] == "relocated" and relocated["stale"] is False
        assert relocated["version"] == citation["version"]
        assert relocated["digest"] == citation["digest"]
        assert relocated["start"] == citation["start"]
        assert relocated["current_version"] == 2
        assert relocated["current_start"] == relocated_body.index(citation["quote"])

        changed_body = "The new catalog lists several unrelated objects in storage."
        updated = client.put(f"/api/documents/{document_id}", json={
            "title": "Orchid history changed", "body": changed_body, "expected_version": 2,
        })
        assert updated.status_code == 200, updated.text
        changed = client.get(f"/api/topic-packs/{pack_id}").json()["citations"][0]
        assert changed["stale"] is True
        assert changed["freshness"] in {"changed", "missing"}
        assert changed["quote"] == citation["quote"]
        assert changed["version"] == citation["version"]

        assert client.delete(f"/api/research/{research['research_id']}").status_code == 204
        assert client.delete(f"/api/documents/{document_id}").status_code == 204
        assert client.get(f"/api/research/{research['research_id']}").status_code == 404

    with TestClient(create_app(database)) as client:
        saved = client.get(f"/api/topic-packs/{pack_id}")
        assert saved.status_code == 200
        deleted_citation = saved.json()["citations"][0]
        assert deleted_citation["freshness"] == "deleted"
        assert deleted_citation["stale"] is True
        assert deleted_citation["quote"] == citation["quote"]
        assert saved.json()["research_id"] == research["research_id"]
        exported = client.get(f"/api/topic-packs/{pack_id}/export.md")
        assert exported.status_code == 200
        assert "警告" in exported.text and "文档已删除" in exported.text
        links = [urlsplit(link).query for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", exported.text)]
        source_params = next(parse_qs(query) for query in links
                             if parse_qs(query).get("citation_id") == [citation["citation_id"]])
        assert source_params["document_id"] == [document_id]
        assert source_params["version"] == [str(citation["version"])]
        assert source_params["start"] == [str(citation["start"])]
        assert source_params["end"] == [str(citation["end"])]
        historical = client.get(
            f"/api/documents/{document_id}/versions/{source_params['version'][0]}")
        assert historical.status_code == 200
        source_body = historical.json()["body"]
        start, end = int(source_params["start"][0]), int(source_params["end"][0])
        assert source_body[start:end] == citation["quote"]


def test_topic_packs_are_independent_and_validate_inputs(tmp_path):
    with TestClient(create_app(tmp_path / "topic-pack-validation.sqlite3")) as client:
        first_doc, first_research = import_and_search(
            client, filename="first.md", body="PackAlphaToken grows in the courtyard.",
            query="PackAlphaToken")
        second_doc, second_research = import_and_search(
            client, filename="second.md", body="PackBetaToken appears near the river.",
            query="PackBetaToken")
        first = client.post("/api/topic-packs", json={
            "name": "Alpha pack", "research_id": first_research["research_id"],
        })
        second = client.post("/api/topic-packs", json={
            "name": "Beta pack", "research_id": second_research["research_id"],
        })
        assert first.status_code == 201 and second.status_code == 201
        first_pack, second_pack = first.json(), second.json()
        assert first_pack["research_id"] != second_pack["research_id"]
        assert first_pack["query"] == "PackAlphaToken"
        assert first_pack["citations"][0]["document_id"] == first_doc
        assert second_pack["query"] == "PackBetaToken"
        assert second_pack["citations"][0]["document_id"] == second_doc
        assert client.get("/api/topic-packs", params={"name": "Alpha pack"}).json()[0]["id"] == first_pack["id"]

        duplicate = client.post("/api/topic-packs", json={
            "name": "Alpha pack", "research_id": second_research["research_id"],
        })
        assert duplicate.status_code == 409
        for name in ("", "   "):
            assert client.post("/api/topic-packs", json={
                "name": name, "research_id": first_research["research_id"],
            }).status_code == 422
        assert client.post("/api/topic-packs", json={"name": "Missing id"}).status_code == 422
        assert client.post("/api/topic-packs", json={
            "name": "Blank id", "research_id": "   ",
        }).status_code == 422
        assert client.post("/api/topic-packs", json={
            "name": "Wrong id type", "research_id": [],
        }).status_code == 422
        assert client.post("/api/topic-packs", json={
            "research_id": first_research["research_id"],
        }).status_code == 422
        assert client.post("/api/topic-packs", json={
            "name": "Missing name", "research_id": first_research["research_id"],
            "answer": "forged", "citations": [], "query": "forged",
        }).status_code == 422
        assert client.post("/api/topic-packs", json={
            "name": "Unknown research", "research_id": "missing-research",
        }).status_code == 404
        assert client.get("/api/topic-packs/missing-pack").status_code == 404
        assert client.get("/api/topic-packs/missing-pack/export.md").status_code == 404

        no_hit = client.post("/api/search", json={
            "query": "NoMatchingTopicPackToken", "document_ids": [first_doc], "entry_ids": [],
        })
        assert no_hit.status_code == 200
        assert no_hit.json()["citations"] == []
        assert client.post("/api/topic-packs", json={
            "name": "No citations", "research_id": no_hit.json()["research_id"],
        }).status_code == 422
        assert len(client.get("/api/topic-packs").json()) == 2


def test_topic_pack_markdown_escapes_untrusted_content_and_encodes_source_links():
    payload = '### injected ``` ```` <script>alert(1)</script> [link](javascript:alert(1))'
    pack = {
        "id": "pack-1", "name": payload, "created_at": "now", "research_id": "research-1",
        "recorded_at": "then", "query": payload, "answer": payload,
        "mode": "local", "status": "matched", "evidence_status": "current",
        "checked_at": "now", "stale_citation_count": 0,
        "citations": [{
            "citation_id": "doc/1:v1:0#()", "document_id": "doc/1#()", "title": payload,
            "version": 1, "digest": "abc123", "quote": payload, "start": 7, "end": 20,
            "freshness": "current", "stale": False, "stale_reason": None,
        }],
    }
    original = copy.deepcopy(pack)
    markdown = topic_pack_markdown(pack)
    assert block(payload) in markdown
    assert "复核状态：\n\n" + block("保存的引用与当前文档一致") in markdown
    assert "<script>alert(1)</script>" in markdown
    assert pack == original
    link = re.search(r"\[打开保存版本来源\]\(([^)]+)\)", markdown).group(1)
    params = parse_qs(urlsplit(link).query)
    assert params["document_id"] == ["doc/1#()"]
    assert params["citation_id"] == ["doc/1:v1:0#()"]
