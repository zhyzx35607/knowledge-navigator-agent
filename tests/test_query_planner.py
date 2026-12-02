import sqlite3

from fastapi.testclient import TestClient

from navigator.main import create_app
from navigator.query_planner import EntityConstraint, QueryIntent, plan_query
from navigator.store import Store


def graph():
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE graph_edges(chunk_id TEXT, document_id TEXT, source TEXT, target TEXT);
        CREATE TABLE graph_mentions(chunk_id TEXT, document_id TEXT, entity TEXT);
        INSERT INTO graph_edges VALUES
            ('c1','d1','alpha','beta'),('c2','d1','beta','gamma'),
            ('c3','d1','gamma','delta'),('c4','d1','delta','alpha');
        INSERT INTO graph_mentions VALUES
            ('c1','d1','alpha'),('c1','d1','beta'),
            ('c2','d1','beta'),('c2','d1','gamma'),
            ('c3','d1','gamma'),('c3','d1','delta'),
            ('c4','d1','delta'),('c4','d1','alpha');
    """)
    conn.row_factory = sqlite3.Row
    return conn


def test_traversal_is_bounded_cycle_safe_and_provenance_bearing():
    conn = graph()
    intent = QueryIntent((EntityConstraint("alpha", "topic"),), ("co_occurs",), ("d1",), 2, 10)
    result = plan_query(conn, intent)
    assert [item["entity"] for item in result["results"]] == ["beta", "delta", "gamma"]
    gamma = next(item for item in result["results"] if item["entity"] == "gamma")
    assert len(gamma["path"]) == 2
    assert gamma["source_ids"] == ["c1", "c2"]
    assert all(step["document_id"] == "d1" for step in gamma["path"])
    assert result["plan"]["max_hops"] == 2


def test_disallowed_relation_and_empty_matches_return_no_results():
    conn = graph()
    base = (EntityConstraint("alpha"),)
    assert plan_query(conn, QueryIntent(base, ("depends_on",), ("d1",)))["results"] == []
    assert plan_query(conn, QueryIntent((EntityConstraint("missing"),), ("co_occurs",), ("d1",)))["results"] == []
    assert plan_query(conn, QueryIntent(base, ("co_occurs",), ("absent",)))["results"] == []


def test_graph_query_api_emits_plan_and_rejects_out_of_scope_documents(tmp_path):
    store = Store(tmp_path / "knowledge.sqlite3")
    store.initialize()
    client = TestClient(create_app(tmp_path / "api.sqlite3"))
    with client:
        response = client.post("/api/graph/query", json={
            "entities": [{"name": "knowledge"}],
            "allowed_relations": ["co_occurs"],
            "document_ids": ["missing"],
        })
        assert response.status_code == 403
        docs = [item["id"] for item in client.get("/api/documents").json()]
        response = client.post("/api/graph/query", json={
            "entities": [{"name": "knowledge", "entity_type": "concept"}],
            "allowed_relations": ["co_occurs"],
            "document_ids": docs,
            "max_hops": 1,
            "limit": 3,
        })
        assert response.status_code == 200
        payload = response.json()
        assert payload["plan"]["max_hops"] == 1
        assert len(payload["results"]) <= 3
