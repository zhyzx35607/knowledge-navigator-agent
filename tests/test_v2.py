import base64
import io
import json
import sqlite3
import zipfile
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from navigator.chunking import hierarchy
from navigator.graph_index import entities
from navigator.importing import ImportFile, decode_files
from navigator.main import create_app
from navigator.retrieval import fuse
from navigator.store import Store
from navigator.verification import conflicts, verify_citation


def encoded(name, body):
    return ImportFile(filename=name, content_base64=base64.b64encode(body).decode())


@pytest.mark.parametrize("name,body,expected", [
    ("page.html", b"<nav>hiddenword</nav><main><h1>Title</h1><p>Useful text.</p></main>", "Useful text."),
    ("items.json", b'[{"name":"Lily","count":4}]', "count: 4"),
    ("table.csv", b"city,value\nA,7\n", "city: A"),
])
def test_structured_ingest(name, body, expected):
    assert expected in decode_files([encoded(name, body)])[0]["body"]
    assert "hiddenword" not in decode_files([encoded(name, body)])[0]["body"]


def test_zip_is_bounded_and_imported_atomically():
    payload = io.BytesIO()
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("folder/a.md", "# A\n\nA content")
        archive.writestr("b.csv", "x,y\n1,2")
    assert len(decode_files([encoded("bundle.zip", payload.getvalue())])) == 2
    with zipfile.ZipFile(payload, "w") as archive:
        archive.writestr("../bad.txt", "x")
    with pytest.raises(ValueError):
        decode_files([encoded("bundle.zip", payload.getvalue())])


def test_pdf_optional_dependency_degrades_cleanly(monkeypatch):
    import sys

    monkeypatch.setitem(sys.modules, "pypdf", None)
    with pytest.raises(ValueError, match="pypdf"):
        decode_files([encoded("input.pdf", b"%PDF-") ])


def test_parent_child_offsets_and_hierarchy():
    body = "# Header\n\n" + "needle " + "x" * 1200
    spans = list(hierarchy(body))
    assert len(spans) == 4
    for parent_start, parent_end, start, end in spans:
        assert body[start:end]
        assert body[parent_start:parent_end]


def test_version_chain_diff_survives_deletion(tmp_path):
    store = Store(tmp_path / "versions.db")
    store.initialize()
    store.put("custom", "Title", "alpha\nbeta", [])
    store.put("custom", "Title", "alpha\ngamma", [], expected_version=1)
    store.delete("custom")
    assert [item["version"] for item in store.versions("custom")] == [2, 1]
    assert any("+gamma" in line for line in store.version_diff("custom", 1, 2))


def test_graph_ranking_is_document_scoped(tmp_path):
    store = Store(tmp_path / "graph.db")
    store.initialize()
    store.put("one", "Alpha", "Orchid framework supports multi-hop graph ranking.", [])
    store.put("two", "Alpha", "Orchid framework supports scoped retrieval.", [])
    scoped = store.graph_chunks("Orchid framework graph", ["one"])
    assert scoped and {item["document_id"] for item in scoped} == {"one"}
    assert "orchid" in entities("Orchid")
    with store.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM graph_edges WHERE document_id='one'").fetchone()[0]


def test_three_channel_rrf_records_channels_and_tie_breaks():
    a, b, c = [{"citation_id": x, "quote": x} for x in "abc"]
    results = fuse([("bm25", 1, [a, b]), ("dense", 1, [b, c]), ("graph", 1.15, [c, a])], 3)
    assert results[0]["channel_ranks"] == {"dense": 2, "graph": 1}
    assert all("rrf_score" in item for item in results)


def test_conflict_pair_and_sentence_anchor_relocation():
    evidence = [
        {"citation_id": "a", "document_id": "a", "title": "A", "version": 1, "digest": "a",
         "quote": "timeout = 30 ms.", "start": 0},
        {"citation_id": "b", "document_id": "b", "title": "B", "version": 1, "digest": "b",
         "quote": "timeout = 60 ms.", "start": 0},
    ]
    assert len(conflicts(evidence)) == 1
    check = verify_citation(evidence[0], {"digest": "new", "version": 2, "body": "Preamble.\ntimeout = 30 ms."})
    assert check["freshness"] == "relocated" and not check["stale"]


def test_changed_citation_has_line_diff():
    citation = {"quote": "timeout = 30 ms.", "digest": "old", "version": 1, "start": 0}
    result = verify_citation(citation, {"digest": "new", "version": 2, "body": "timeout = 60 ms."})
    assert result["stale"] and result["diff"]


def test_research_tree_branch_cap_and_html(tmp_path):
    client = TestClient(create_app(tmp_path / "research.db"))
    with client:
        store = client.app.state.store
        records = []
        for depth in range(5):
            result = {"query": f"Q{depth}", "mode": "local", "status": "not_found",
                      "scope_document_ids": [], "scope_entry_ids": [], "citations": [], "trace": [],
                      "parent_research_id": records[-1] if records else None, "research_depth": depth}
            saved = store.save_research(result)
            records.append(saved["research_id"])
        assert store.research_depth(records[-1]) == 4
        tree = store.research_tree(records[0])
        assert tree["children"][0]["record"]["query"] == "Q1"
        assert 'aria-label="目录"' in client.get(f"/api/research/{records[0]}/export?format=html").text


def test_concurrent_writers_preserve_version_chain(tmp_path):
    store = Store(tmp_path / "concurrent.db")
    store.initialize()
    store.put("shared", "Title", "start", [])

    def update(number):
        return store.put("shared", "Title", f"body {number}", [])["version"]

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert len(set(pool.map(update, range(8)))) == 8
    assert len(store.versions("shared")) == 9


def test_scope_enforced_at_api_and_graph_level(tmp_path):
    client = TestClient(create_app(tmp_path / "scope.db"))
    with client:
        store = client.app.state.store
        store.put("inside", "Graph", "secretgraphterm", [])
        store.put("outside", "Graph", "secretgraphterm", [])
        response = client.post("/api/search", json={"query": "secretgraphterm", "mode": "local",
                                 "document_ids": ["inside"], "retrieval_method": "fusion"})
        assert response.status_code == 200
        assert {item["document_id"] for item in response.json()["citations"]} <= {"inside"}
