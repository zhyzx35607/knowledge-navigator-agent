import base64

import pytest
from fastapi.testclient import TestClient

from navigator.main import create_app


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path / "note-links.sqlite3")) as session:
        for document in session.get("/api/documents").json():
            assert session.delete(f"/api/documents/{document['id']}").status_code == 204
        yield session


def create_document(client, title, body, source_path=None, collection_id=None):
    response = client.post("/api/documents", json={
        "title": title,
        "body": body,
        "source_path": source_path,
        "collection_id": collection_id,
    })
    assert response.status_code == 201, response.text
    return response.json()


def import_documents(client, files, collection_id=None):
    response = client.post("/api/documents/import", json={
        "files": [
            {"filename": source_path.rsplit("/", 1)[-1], "source_path": source_path,
             "content_base64": base64.b64encode(body.encode()).decode()}
            for source_path, body in files
        ],
        "collection_id": collection_id,
    })
    assert response.status_code == 201, response.text
    return {document["source_path"]: document for document in response.json()["imported"]}


def document_links(client, document_id):
    response = client.get(f"/api/documents/{document_id}/links")
    assert response.status_code == 200, response.text
    return response.json()


def test_document_source_paths_survive_ordinary_edits_and_can_be_cleared(client):
    document = create_document(client, "原始标题", "# 起点\n\n正文。", "知识库/专题/起点.md")
    response = client.put(f"/api/documents/{document['id']}", json={
        "title": "新标题", "body": document["body"], "expected_version": document["version"],
    })
    assert response.status_code == 200
    edited = response.json()
    assert edited["source_path"] == document["source_path"]
    assert document_links(client, document["id"])["source_path"] == document["source_path"]

    response = client.put(f"/api/documents/{document['id']}", json={
        "title": edited["title"], "body": edited["body"],
        "expected_version": edited["version"], "source_path": None,
    })
    assert response.status_code == 200
    assert response.json()["source_path"] is None
    assert document_links(client, document["id"])["source_path"] is None


@pytest.mark.parametrize("source_path", ["/private/note.md", "../note.md", "notes/../note.md", "C:/note.md", "notes\\note.md"])
def test_document_api_rejects_unsafe_source_paths_without_mutation(client, source_path):
    document = create_document(client, "原始标题", "正文。", "notes/note.md")
    before = client.get("/api/documents").json()
    response = client.put(f"/api/documents/{document['id']}", json={
        "title": "不应保存", "body": "不应保存。", "source_path": source_path,
    })
    assert response.status_code == 422
    assert client.get("/api/documents").json() == before


def test_unknown_document_links_return_not_found(client):
    response = client.get("/api/documents/not-a-document/links")
    assert response.status_code == 404


def test_links_resolve_relative_targets_anchors_and_incoming_context(client):
    home_body = "# 首页\n\n先读[指南](guide.md#阅读顺序)，再看[缺失文件](missing.md)。"
    guide_body = "# 指南\n\n## 阅读顺序\n\n回到[首页](home.md#首页)。\n"
    documents = import_documents(client, [
        ("notes/home.md", home_body),
        ("notes/guide.md", guide_body),
    ])
    home = documents["notes/home.md"]
    guide = documents["notes/guide.md"]
    stored_guide = next(item for item in client.get("/api/documents").json()
                        if item["id"] == guide["id"])

    links = document_links(client, home["id"])
    assert links["document_id"] == home["id"]
    assert links["source_path"] == "notes/home.md"
    assert len(links["outgoing"]) == 2
    guide_link, missing_link = links["outgoing"]
    assert guide_link["status"] == "resolved"
    assert guide_link["target_document_id"] == guide["id"]
    assert guide_link["target_source_path"] == "notes/guide.md"
    assert guide_link["target_version"] == stored_guide["version"]
    assert guide_link["target_digest"] == stored_guide["digest"]
    assert guide_link["fragment"] == "阅读顺序"
    assert guide_link["target_heading"] == "阅读顺序"
    assert guide_body[guide_link["target_start"]:guide_link["target_end"]].startswith("## 阅读顺序")
    assert guide_link["target_quote"] == guide_body[guide_link["target_start"]:guide_link["target_end"]]
    assert missing_link["status"] == "missing"
    assert missing_link["target_document_id"] is None

    body = home_body
    home_version = next(item["version"] for item in client.get("/api/documents").json()
                        if item["id"] == home["id"])
    for link in links["outgoing"]:
        assert body[link["start"]:link["end"]].startswith("[")
        assert body[link["context_start"]:link["context_end"]] == link["context"]
        assert link["source_document_id"] == home["id"]
        assert link["source_version"] == home_version

    incoming = document_links(client, guide["id"])["incoming"]
    assert len(incoming) == 1
    assert incoming[0]["source_document_id"] == home["id"]
    assert incoming[0]["text"] == "指南"
    assert incoming[0]["target_version"] == stored_guide["version"]
    assert incoming[0]["target_digest"] == stored_guide["digest"]
    assert "先读" in incoming[0]["context"]


def test_links_distinguish_same_basename_and_report_ambiguous_exact_path(client):
    documents = import_documents(client, [
        ("index.md", "[左](left/shared.md#章节) 和 [右](right/shared.md#章节)。"),
        ("left/shared.md", "# 左\n\n## 章节\n"),
        ("right/shared.md", "# 右\n\n## 章节\n"),
    ])
    index = documents["index.md"]
    left = documents["left/shared.md"]
    right = documents["right/shared.md"]
    outgoing = document_links(client, index["id"])["outgoing"]
    assert [link["target_document_id"] for link in outgoing] == [left["id"], right["id"]]
    assert [link["target_heading"] for link in outgoing] == ["章节", "章节"]

    duplicate = create_document(client, "重复", "# 重复\n\n## 章节", "left/shared.md")
    ambiguous = document_links(client, index["id"])["outgoing"][0]
    assert ambiguous["status"] == "ambiguous"
    assert ambiguous["target_document_id"] is None
    assert ambiguous["target_source_path"] == "left/shared.md"
    assert {(candidate["title"], candidate["source_path"]) for candidate in ambiguous["target_candidates"]} == {
        (left["title"], "left/shared.md"), (duplicate["title"], "left/shared.md"),
    }
    assert client.delete(f"/api/documents/{duplicate['id']}").status_code == 204


def test_links_are_collection_scoped_and_show_missing_heading(client):
    collection_a = client.post("/api/collections", json={"name": "集合 A"}).json()["id"]
    collection_b = client.post("/api/collections", json={"name": "集合 B"}).json()["id"]
    a = import_documents(client, [
        ("index.md", "[目标](target.md#不存在)"),
        ("target.md", "# 集合 A\n\n## 当前标题\n"),
    ], collection_a)
    b = import_documents(client, [
        ("target.md", "# 集合 B\n\n## 不同标题\n"),
        ("elsewhere.md", "[目标](target.md#不同标题)"),
    ], collection_b)

    outgoing = document_links(client, a["index.md"]["id"])["outgoing"]
    assert len(outgoing) == 1
    assert outgoing[0]["status"] == "missing_heading"
    assert outgoing[0]["target_document_id"] == a["target.md"]["id"]
    assert outgoing[0]["target_title"] == a["target.md"]["title"]
    incoming = document_links(client, a["target.md"]["id"])["incoming"]
    assert [link["source_document_id"] for link in incoming] == [a["index.md"]["id"]]
    assert b["elsewhere.md"]["id"] not in [link["source_document_id"] for link in incoming]


def test_link_results_follow_edits_and_deletions_without_mutating_documents(client):
    source = create_document(client, "来源", "# 来源\n\n[目标](target.md#目标)", "source.md")
    before = client.get("/api/documents").json()
    assert document_links(client, source["id"])["outgoing"][0]["status"] == "missing"
    assert client.get("/api/documents").json() == before

    target = create_document(client, "目标", "# 目标", "target.md")
    link = document_links(client, source["id"])["outgoing"][0]
    assert link["status"] == "resolved"
    assert link["target_document_id"] == target["id"]
    assert [item["source_document_id"] for item in document_links(client, target["id"])["incoming"]] == [source["id"]]

    updated = client.put(f"/api/documents/{source['id']}", json={
        "title": source["title"], "body": "没有链接。", "expected_version": source["version"],
    })
    assert updated.status_code == 200
    assert document_links(client, target["id"])["incoming"] == []
    updated = updated.json()
    linked = client.put(f"/api/documents/{source['id']}", json={
        "title": updated["title"], "body": "# 来源\n\n[目标](target.md#目标)",
        "expected_version": updated["version"],
    })
    assert linked.status_code == 200
    assert client.delete(f"/api/documents/{target['id']}").status_code == 204
    assert document_links(client, source["id"])["outgoing"][0]["status"] == "missing"
