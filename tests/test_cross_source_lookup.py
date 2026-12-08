from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from navigator.main import create_app


def sources(client):
    for existing in client.get("/api/documents").json():
        client.delete(f"/api/documents/{existing['id']}")
    field = client.post("/api/collections", json={"name": "现场调查"}).json()
    archive = client.post("/api/collections", json={"name": "档案整理"}).json()
    documents = {}
    for title, body, entry_ids, collection_id in [
        ("当前阅读", "现场记录中的证据链可逐项复查。", ["journal"], field["id"]),
        ("湿地样点", "数据复核沿着证据链连接读数、校准记录和天气条件。", ["journal"], field["id"]),
        ("档案扫描", "档案证据链连接纸件编号、扫描文件与目录项。", ["learning"], archive["id"]),
        ("软件测试", "修复证据链要关联复现步骤、改动和测试结果。", ["studio"], field["id"]),
    ]:
        documents[title] = client.post("/api/documents", json={
            "title": title, "body": body, "entry_ids": entry_ids, "collection_id": collection_id,
        }).json()
    return documents, field, archive


def test_exact_lookup_excludes_current_source_and_filters_project_and_collection(tmp_path):
    with TestClient(create_app(tmp_path / "lookup.sqlite3")) as client:
        documents, field, archive = sources(client)
        origin = documents["当前阅读"]
        request = {"query": "证据链", "current_document_id": origin["id"]}

        all_results = client.post("/api/cross-source-lookup", json=request).json()
        assert all_results["searched_document_count"] == 3
        assert all(item["document_id"] != origin["id"] for item in all_results["exact_matches"])
        wetland = next(item for item in all_results["exact_matches"] if item["title"] == "湿地样点")
        source_body = documents["湿地样点"]["body"]
        assert wetland["quote"] == "证据链"
        assert source_body[wetland["start"]:wetland["end"]] == wetland["quote"]
        assert source_body[wetland["start"] - len(wetland["before"]):wetland["end"] + len(wetland["after"])] == wetland["context"]
        link = parse_qs(urlparse(wetland["source_url"]).query)
        assert link["read"] == ["1"] and link["version"] == [str(wetland["version"])]

        project = client.post("/api/cross-source-lookup", json={
            **request, "scope": "project", "entry_ids": ["journal"],
        }).json()
        assert {item["title"] for item in project["exact_matches"]} == {"湿地样点"}
        collection = client.post("/api/cross-source-lookup", json={
            **request, "scope": "collection", "collection_id": archive["id"],
        }).json()
        assert {item["title"] for item in collection["exact_matches"]} == {"档案扫描"}
        assert field["id"] != archive["id"]


def test_keyword_lookup_returns_source_text_and_empty_lookup_stays_empty(tmp_path):
    with TestClient(create_app(tmp_path / "lookup-keyword.sqlite3")) as client:
        documents, _, _ = sources(client)
        origin = documents["当前阅读"]
        keyword = client.post("/api/cross-source-lookup", json={
            "query": "证据链核对", "current_document_id": origin["id"], "include_keyword": True,
        }).json()
        assert keyword["keyword_matches"]
        for match in keyword["keyword_matches"]:
            body = documents[match["title"]]["body"]
            assert match["match_type"] == "keyword"
            assert body[match["start"]:match["end"]] == match["quote"]
            assert match["document_id"] != origin["id"]

        empty = client.post("/api/cross-source-lookup", json={
            "query": "火星海豚不存在", "current_document_id": origin["id"], "include_keyword": True,
        }).json()
        assert empty["exact_matches"] == empty["keyword_matches"] == []
        assert empty["searched_document_count"] == 3
