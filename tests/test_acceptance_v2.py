"""Acceptance coverage for the v2 storage, retrieval and research contracts."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from navigator.chunking import hierarchy
from navigator.importing import parse_document
from navigator.main import create_app
from navigator.retrieval import fuse
from navigator.store import Store
from navigator.verification import conflicts, verify_citation


@pytest.fixture
def store(tmp_path):
    result = Store(tmp_path / "index.db")
    result.initialize()
    return result


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "api.db")) as result:
        yield result


@pytest.mark.parametrize("prefix", ["intro", "前言", "🧭 intro", "e\u0301", "  intro  ", ""])
@pytest.mark.parametrize("length", [499, 500, 501])
def test_section_offsets_roundtrip(store, prefix, length):
    section = "# Second\n\n" + "界" * length
    preamble = prefix + "\n\n" if prefix else ""
    body = preamble + section
    store.put("test", "Title", body, [])
    children = [row for row in store.scoped_chunks(["test"]) if row["parent_start"] == len(preamble)]
    assert len(children) == 1 + (length + 499) // 500
    assert {row["parent_quote"] for row in children} == {section}
    assert {row["parent_end"] for row in children} == {len(body)}
    assert all(body[row["start"]:row["end"]] == row["quote"] for row in children)
    assert "".join(row["quote"] for row in sorted(children, key=lambda row: row["start"])[1:]) == "界" * length


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_heading_inside_fenced_code_is_not_a_parent(fence):
    section = f"# First\n\n{fence}\n# Comment\n{fence}\n\n"
    body = section + "# Next\n\nreal text"
    assert {body[start:end] for start, end, _, _ in hierarchy(body)} == {section, body[len(section):]}


@pytest.mark.parametrize("weights", [(1, 1, 1.15), (3, 2, 1), (1, 3, 2), (.5, .75, 2)])
@pytest.mark.parametrize("limit", [1, 2, 5])
def test_weighted_rrf_accumulates_each_rank(weights, limit):
    routes = {"bm25": "ab", "dense": "bc", "graph": "ca"}
    results = fuse([(name, weight, [{"citation_id": key} for key in ranking])
                    for (name, ranking), weight in zip(routes.items(), weights)], limit)
    expected = {}
    for key in "abc":
        ranks = {name: ranking.index(key) + 1 for name, ranking in routes.items() if key in ranking}
        score = sum(dict(zip(routes, weights))[name] / (60 + rank) for name, rank in ranks.items())
        expected[key] = ranks, score
    assert [item["citation_id"] for item in results] == sorted(expected, key=lambda key: (-expected[key][1], key))[:limit]
    for item in results:
        ranks, score = expected[item["citation_id"]]
        assert item["channel_ranks"] == ranks
        assert item["rrf_score"] == pytest.approx(score)


@pytest.mark.parametrize("scope,expected", [
    (["a", "b", "c", "d"], {"a", "b", "c"}),
    (["a", "c", "d"], {"a"}),
    (["a", "b", "c"], {"a", "b", "c"}),
    (["a", "b"], {"a", "b"}),
    (["b", "c", "d"], set()),
    ([], set()),
])
def test_two_hop_graph_ranks_only_nodes_reachable_within_scope(store, scope, expected):
    for key, body in zip("abcd", ["Aster meets Birch.", "Birch meets Cedar.", "Cedar holds notes.", "Dahlia holds notes."]):
        store.put(key, key, body, [])
    assert {row["document_id"] for row in store.graph_chunks("Aster", scope)} == expected


@pytest.mark.parametrize("left,right,expected", [
    ("Timeout = 30 ms.", "Timeout = 60 ms.", True),
    ("Timeout = 30 ms.", "Timeout = 30.0 ms.", False),
    ("Timeout = 30 ms.", "Timeout = 30 s.", False),
    ("Launch is 2026-01-02.", "Launch was 2026/1/2.", False),
    ("Launch is 2026-01-02.", "Launch was 2026/1/3.", True),
    ("Cache is enabled.", "Cache is disabled.", True),
    ("Status is approved.", "Status is rejected.", True),
    ("配额为 4 个。", "配额为 5 个。", True),
    ("Quota = 4.", "Budget = 5.", False),
])
def test_conflict_versions_and_exact_sentence_offsets(left, right, expected):
    evidence = [{"document_id": doc, "title": doc, "citation_id": doc, "version": index,
                 "digest": doc, "quote": "Header. " + quote, "start": 13}
                for index, (doc, quote) in enumerate(zip("ab", (left, right)), 2)]
    pairs = conflicts(evidence)
    assert len(pairs) == int(expected)
    if expected:
        for key, row in zip(("left", "right"), evidence):
            ref = pairs[0][key]
            assert ref["version"] == row["version"] and ref["digest"] == row["digest"]
            assert row["quote"][ref["start"] - 13:ref["end"] - 13] == ref["quote"]


@pytest.mark.parametrize("body,state,replacement", [
    ("Header. Timeout = 30 ms.", "relocated", "Timeout = 30 ms."),
    ("Timeout  = 30 ms.", "relocated", "Timeout  = 30 ms."),
    ("Timeout = ３0 ms.", "relocated", "Timeout = ３0 ms."),
    ("Header. Timeout = 60 ms.", "changed", "Timeout = 60 ms."),
    ("Timeout = 40 ms.", "changed", "Timeout = 40 ms."),
    ("Notes.", "missing", ""),
    ("", "missing", ""),
    (None, "deleted", ""),
])
def test_citation_anchor_states_and_diff(body, state, replacement):
    original = "Timeout = 30 ms."
    citation = {"quote": original, "digest": "old", "version": 1, "start": 0}
    result = verify_citation(citation, {"body": body, "digest": "new", "version": 2} if body is not None else None)
    assert result["freshness"] == state
    assert result["current_quote"] == replacement
    if replacement:
        assert body[result["current_start"]:result["current_end"]] == replacement
    if state != "relocated":
        assert result["stale"] and "-" + original in result["diff"]
        if replacement:
            assert "+" + replacement in result["diff"]
    else:
        assert not result["stale"]


@pytest.mark.parametrize("method", ["bm25", "graph", "fusion"])
@pytest.mark.parametrize("intersection", [True, False])
def test_api_document_collection_intersection(client, method, intersection):
    store = client.app.state.store
    a, b = (store.save_collection(label)["id"] for label in ("Allowed", "Restricted"))
    for key, collection in [("inside", a), ("excluded", a), ("outside", b)]:
        store.put(key, "Quasar", "Quasar plugs into service.", [], collection_id=collection)
    result = client.post("/api/search", json={"query": "Quasar", "mode": "local", "retrieval_method": method,
                         "collection_ids": [a], "document_ids": ["inside", "outside"] if intersection else ["outside"]})
    assert result.status_code == 200
    expected = {"inside"} if intersection else set()
    assert set(result.json()["scope_document_ids"]) == expected
    assert {row["document_id"] for row in result.json()["citations"]} == expected


@pytest.mark.parametrize("workers", [2, 4, 8])
def test_concurrent_compare_and_swap_has_exactly_one_winner(store, workers):
    store.put("versioned", "Title", "Baseline", [])

    def try_write(number):
        try:
            return store.put("versioned", "Title", f"Candidate {number}", [], expected_version=1)
        except ValueError:
            return None

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(try_write, range(workers)))
    assert sum(result is not None for result in results) == 1
    assert [row["version"] for row in store.versions("versioned")] == [2, 1]


@pytest.mark.parametrize("before,after", [(1, 3), (3, 1), (2, 4), (4, 2), (2, 2)])
def test_document_diff_between_arbitrary_versions(client, before, after):
    store = client.app.state.store
    for version in range(1, 5):
        store.put("versioned", "Title", f"Unchanged\nVersion {version}", [])
    response = client.get(f"/api/documents/versioned/diff?before={before}&after={after}")
    assert response.status_code == 200
    lines = response.json()["diff"]
    if before == after:
        assert lines == []
    else:
        assert f"-Version {before}" in lines and f"+Version {after}" in lines


def test_deleted_document_keeps_history_but_hides_version_apis(client):
    store = client.app.state.store
    store.put("deleted", "Title", "First", [])
    store.put("deleted", "Title", "Second", [])

    assert client.delete("/api/documents/deleted").status_code == 204
    assert [item["version"] for item in store.versions("deleted")] == [2, 1]
    assert any("+Second" in line for line in store.version_diff("deleted", 1, 2))
    assert client.get("/api/documents/deleted/versions").status_code == 404
    assert client.get("/api/documents/deleted/versions/1").status_code == 404
    assert client.get("/api/documents/deleted/diff?before=1&after=2").status_code == 404


@pytest.mark.parametrize("branch_depth", [0, 1, 2, 3])
def test_api_can_branch_from_each_eligible_node(client, branch_depth):
    def search(query, parent=None):
        return client.post("/api/search", json={"query": query, "mode": "local", "document_ids": [],
                                               "parent_research_id": parent})

    chain = [search("Root question").json()["research_id"]]
    for depth in range(1, 5):
        response = search(f"Follow-up {depth}", chain[-1])
        assert response.status_code == 200 and response.json()["research_depth"] == depth
        chain.append(response.json()["research_id"])
    assert search("Too deep", chain[-1]).status_code == 409
    branch = search("Sibling question", chain[branch_depth])
    assert branch.status_code == 200 and branch.json()["research_depth"] == branch_depth + 1
    tree = client.get(f"/api/research/{branch.json()['research_id']}/tree").json()
    assert tree["record"]["research_id"] == chain[0]
    for _ in range(branch_depth):
        tree = tree["children"][0]
    assert {node["record"]["research_id"] for node in tree["children"]} == {
        chain[branch_depth + 1], branch.json()["research_id"]}


def test_optional_pdf_extracts_real_pages():
    pdf = pytest.importorskip("pypdf")
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    writer = pdf.PdfWriter()
    page = writer.add_blank_page(width=200, height=200)
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })})
    })
    content = DecodedStreamObject()
    content.set_data(b"BT /F1 12 Tf 10 40 Td (PDF fixture text) Tj ET")
    page.replace_contents(content)
    output = BytesIO()
    writer.write(output)
    assert parse_document("sample.pdf", output.getvalue()) == "## 第 1 页\n\nPDF fixture text"


def test_export_formats_cover_full_tree_and_the_selected_branch(client):
    import json

    store = client.app.state.store
    root = store.save_research({"query": "root", "mode": "local", "status": "matched",
        "scope_document_ids": [], "scope_entry_ids": [], "citations": [], "trace": [],
        "research_depth": 0, "answer": "root answer"})
    child = store.save_research({"query": "child", "mode": "local", "status": "matched",
        "scope_document_ids": [], "scope_entry_ids": [], "citations": [], "trace": [],
        "parent_research_id": root["research_id"], "research_depth": 1, "answer": "child answer"})
    citation = {"title": "Source", "version": 2, "citation_id": "doc:v2:c1",
                "quote": "verified text", "stale": False, "document_id": "doc", "digest": "abc"}
    with client.app.state.store.connection() as conn:
        row = conn.execute("SELECT snapshot FROM research_records WHERE id=?", (child["research_id"],)).fetchone()
        snapshot = json.loads(row["snapshot"])
        snapshot["citations"] = [citation]
        conn.execute("UPDATE research_records SET snapshot=? WHERE id=?",
                     (json.dumps(snapshot), child["research_id"]))
    markdown = client.get(f"/api/research/{root['research_id']}/export?format=md").text
    json_export = client.get(f"/api/research/{child['research_id']}/export?format=json").json()
    html = client.get(f"/api/research/{child['research_id']}/export?format=html").text
    assert "root" in markdown and "child" in markdown and "Source, v2" in markdown
    assert json_export["research_id"] == child["research_id"]
    assert len(json_export["tree"]["children"]) == 1
    assert "child" in html and "verified text" in html and "print{" in html
