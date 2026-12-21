from urllib.parse import urljoin

from fastapi.testclient import TestClient

from navigator.citation_links import citation_source_url
from navigator.main import create_app


def save_record(store, *, query, citations, scope_document_ids):
    result = store.save_research({
        "query": query,
        "mode": "local",
        "status": "matched" if citations else "not_found",
        "answer": "test answer",
        "scope_document_ids": scope_document_ids,
        "scope_collection_ids": [],
        "scope_entry_ids": [],
        "citations": citations,
        "trace": [],
    })
    return result["research_id"]


def test_reading_list_exports_selected_citations_in_grouped_order(tmp_path):
    with TestClient(create_app(tmp_path / "knowledge.db")) as client:
        store = client.app.state.store
        documents = {
            "doc-a": ("Document A", "First exact quote. Second exact quote."),
            "doc-b": ("Document B", "Third exact quote."),
        }
        for document_id, (title, body) in documents.items():
            store.put(document_id, title, body, [])

        citations = []
        for citation_id, document_id, quote in (
            ("a1", "doc-a", "First exact quote."),
            ("a2", "doc-a", "Second exact quote."),
            ("b1", "doc-b", "Third exact quote."),
        ):
            document = store.get(document_id)
            start = document["body"].index(quote)
            citation = {
                "citation_id": citation_id,
                "document_id": document_id,
                "title": document["title"],
                "version": document["version"],
                "digest": document["digest"],
                "quote": quote,
                "start": start,
                "end": start + len(quote),
            }
            citation["source_url"] = citation_source_url(citation)
            citations.append(citation)
        record_id = save_record(store, query="chosen passages", citations=citations,
                                scope_document_ids=["doc-a", "doc-b"])

        response = client.post(
            f"/api/research/{record_id}/reading-list.md",
            json={"citation_ids": ["a2", "b1", "a1"]},
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/markdown")
        markdown = response.text
        assert "chosen passages" in markdown
        assert markdown.index("### Document A") < markdown.index("### Document B")
        assert markdown.index("Second exact quote.") < markdown.index("First exact quote.")
        assert markdown.index("First exact quote.") < markdown.index("Third exact quote.")
        for citation in citations:
            if citation["citation_id"] in {"a1", "a2", "b1"}:
                expected_url = urljoin(f"{response.request.url.scheme}://{response.request.url.host}/",
                                       citation["source_url"])
                assert expected_url in markdown
                assert f'v{citation["version"]} · 字符 {citation["start"]}–{citation["end"]}' in markdown


def test_reading_list_rejects_unknown_citations_and_missing_records(tmp_path):
    with TestClient(create_app(tmp_path / "knowledge.db")) as client:
        store = client.app.state.store
        record_id = save_record(store, query="no hits", citations=[], scope_document_ids=[])

        assert client.post("/api/research/missing/reading-list.md",
                           json={"citation_ids": []}).status_code == 404
        response = client.post(f"/api/research/{record_id}/reading-list.md",
                               json={"citation_ids": ["unknown"]})

        assert response.status_code == 422


def test_reading_list_explains_both_empty_selection_cases(tmp_path):
    with TestClient(create_app(tmp_path / "knowledge.db")) as client:
        store = client.app.state.store
        no_hits_id = save_record(store, query="no hits", citations=[], scope_document_ids=[])
        record_id = save_record(store, query="has hits", citations=[{
            "citation_id": "existing",
            "document_id": "missing-doc",
            "title": "Snapshot title",
            "version": 1,
            "digest": "snapshot-digest",
            "quote": "Snapshot quote.",
            "start": 0,
            "end": 14,
            "source_url": "/?document_id=missing-doc&read=1",
        }], scope_document_ids=["missing-doc"])

        no_hits = client.post(f"/api/research/{no_hits_id}/reading-list.md",
                              json={"citation_ids": []})
        unselected = client.post(f"/api/research/{record_id}/reading-list.md",
                                 json={"citation_ids": []})

        assert "无搜索命中" in no_hits.text
        assert "尚未选择任何片段" in unselected.text
