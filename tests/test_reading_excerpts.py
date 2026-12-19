from copy import deepcopy
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from navigator.exporting import reading_excerpts_markdown
from navigator.main import create_app


@pytest.fixture
def excerpt_record():
    quote = "中文原文第一行。\n第二行保留 `字段` 和 ``` 围栏。\n尾行保留空格  "
    return {
        "research_id": "saved-research",
        "recorded_at": "2026-12-19T08:00:00+00:00",
        "query": "雨量核对\n保留检索词 ```",
        "answer": "不要把回答或摘要当成原文导出。",
        "citations": [
            {"citation_id": "first:v1:0", "document_id": "first", "title": "第一份现场记录",
             "quote": "雨量甲：保留第一条证据。", "version": 1, "start": 0, "end": 14},
            {"citation_id": "excluded:v2:0", "document_id": "excluded", "title": "未选择的来源",
             "quote": "雨量乙：这段不应被导出。", "version": 2, "start": 20, "end": 34},
            {"citation_id": "third:v3:1", "document_id": "真实 /[文档]#?&)",
             "title": "[现场记录](https://example.invalid/) ```\n# 不是标题",
             "quote": quote, "version": 3, "start": 17, "end": 17 + len(quote),
             "digest": "saved-digest", "freshness": "relocated", "stale": False,
             "current_version": 99, "current_start": 2048, "current_end": 2099},
        ],
    }


def test_markdown_preserves_selection_order_original_text_and_snapshot_coordinates(excerpt_record):
    original = deepcopy(excerpt_record)
    markdown = reading_excerpts_markdown(excerpt_record, [3, 1], base_url="https://reader.example/")
    selected = excerpt_record["citations"][2]

    assert re.findall(r"^## 结果 (\d+)$", markdown, re.M) == ["3", "1"]
    assert f"````text\n{excerpt_record['query']}\n````" in markdown
    assert f"````text\n{selected['quote']}\n````" in markdown
    assert f"````text\n标题：{selected['title']}\n文档 ID：" in markdown
    assert "未选择的来源" not in markdown
    assert excerpt_record["citations"][1]["quote"] not in markdown
    assert excerpt_record["answer"] not in markdown
    assert excerpt_record["research_id"] in markdown
    assert excerpt_record["recorded_at"] in markdown
    assert selected["citation_id"] in markdown
    assert "来源版本：3" in markdown and "起始字符偏移：17" in markdown
    assert "起始字符偏移：0" in markdown
    assert "结束位置不含" in markdown and "保留保存时的位置" in markdown
    assert "saved-digest" in markdown
    links = re.findall(r"\[打开来源文档\]\(([^)]+)\)", markdown)
    assert len(links) == 2
    assert urlsplit(links[0]).netloc == "reader.example"
    assert parse_qs(urlsplit(links[0]).query) == {
        "document_id": [selected["document_id"]], "version": ["3"], "start": ["17"],
        "end": [str(selected["end"])], "read": ["1"],
    }
    assert excerpt_record == original


def test_markdown_does_not_invent_missing_version_or_offsets(excerpt_record):
    citation = excerpt_record["citations"][2]
    for key in ("version", "start", "end"):
        citation.pop(key)
    markdown = reading_excerpts_markdown(excerpt_record, [3])
    source_url = re.search(r"\[打开来源文档\]\(([^)]+)\)", markdown).group(1)

    assert parse_qs(urlsplit(source_url).query) == {
        "document_id": [citation["document_id"]], "read": ["1"],
    }
    assert source_url.startswith("/?")
    assert "字符位置：未记录" in markdown
    assert "来源版本：" not in markdown
    assert "字符偏移：" not in markdown
    assert "2048" not in markdown and "2099" not in markdown
    assert "页码" not in markdown and "行号" not in markdown and "file://" not in markdown


@pytest.mark.parametrize("result_numbers", [
    [], None, (), "1", [1, 1], [0], [-1], [4], ["1"], [1.0], [True], [False], [1, None],
])
def test_markdown_rejects_invalid_result_numbers_in_chinese(excerpt_record, result_numbers):
    with pytest.raises(ValueError, match=r"[\u4e00-\u9fff]"):
        reading_excerpts_markdown(excerpt_record, result_numbers)


@pytest.mark.parametrize("revision", ["relocated", "replaced"])
def test_real_search_export_survives_reopen_and_opens_original_version(tmp_path, revision):
    database = tmp_path / "reading-excerpts.sqlite3"
    title = "现场[雨量]记录 `原稿`.md"
    body = ("雨量甲：第一段记录清晨读数。\n第二行保留中文和 `字段`。\n\n"
            "雨量乙：第二段记录午后读数。\n\n"
            "雨量丙：第三段保留 ``` 以及原始文字。")
    with TestClient(create_app(database)) as client:
        created = client.post("/api/documents", json={"title": title, "body": body})
        assert created.status_code == 201, created.text
        document = created.json()
        searched = client.post("/api/search", json={
            "query": "雨量", "document_ids": [document["id"]],
            "mode": "local", "retrieval_method": "bm25",
        })
        assert searched.status_code == 200, searched.text
        result = searched.json()
        assert len(result["citations"]) == 3
        endpoint = f"/api/research/{result['research_id']}/excerpts/export"
        exported = client.post(endpoint, json={"result_numbers": [3, 1]})
        assert exported.status_code == 200, exported.text
        assert exported.headers["content-type"].startswith("text/markdown")
        assert "charset=utf-8" in exported.headers["content-type"]
        assert exported.headers["content-disposition"] == (
            f'attachment; filename="reading-excerpts-{result["research_id"]}.md"'
        )
        original_markdown = exported.text
        assert re.findall(r"^## 结果 (\d+)$", original_markdown, re.M) == ["3", "1"]
        assert result["citations"][1]["quote"] not in original_markdown
        assert title in original_markdown and result["query"] in original_markdown

    with TestClient(create_app(database)) as client:
        reopened = client.post(endpoint, json={"result_numbers": [3, 1]})
        assert reopened.status_code == 200, reopened.text
        assert reopened.text == original_markdown
        changed_body = "更新说明：在原文前新增一段。\n\n" + body if revision == "relocated" else "新版本只有温度记录。"
        changed = client.put(f"/api/documents/{document['id']}", json={
            "title": "改后的标题", "body": changed_body, "entry_ids": [],
        })
        assert changed.status_code == 200, changed.text
        assert changed.json()["version"] > document["version"]
        saved = client.get(f"/api/research/{result['research_id']}").json()
        if revision == "relocated":
            assert all(citation["freshness"] == "relocated" for citation in saved["citations"])
            assert all(citation["current_start"] != citation["start"] for citation in saved["citations"])
        else:
            assert all(citation["stale"] for citation in saved["citations"])
        revised_export = client.post(endpoint, json={"result_numbers": [3, 1]})
        assert revised_export.status_code == 200, revised_export.text
        markdown = revised_export.text
        assert "文档已更新" in markdown
        assert "改后的标题" not in markdown and "更新说明" not in markdown
        source_links = re.findall(r"\[打开来源文档\]\(([^)]+)\)", markdown)
        assert len(source_links) == 2
        assert source_links == re.findall(r"\[打开来源文档\]\(([^)]+)\)", original_markdown)
        for source_url, number in zip(source_links, [3, 1]):
            citation = result["citations"][number - 1]
            assert citation["quote"] in markdown
            assert citation["citation_id"] in markdown
            params = parse_qs(urlsplit(source_url).query)
            assert params == {
                "document_id": [citation["document_id"]], "version": [str(citation["version"])],
                "start": [str(citation["start"])], "end": [str(citation["end"])], "read": ["1"],
            }
            assert client.get(source_url).status_code == 200
            original_source = client.get(
                f"/api/documents/{params['document_id'][0]}/versions/{params['version'][0]}"
            )
            assert original_source.status_code == 200, original_source.text
            source = original_source.json()
            assert source["title"] == title and source["body"] == body
            assert source["body"][int(params["start"][0]):int(params["end"][0])] == citation["quote"]


def test_export_api_rejects_invalid_selection_forged_content_and_missing_research(tmp_path):
    with TestClient(create_app(tmp_path / "invalid-excerpts.sqlite3")) as client:
        created = client.post("/api/documents", json={"title": "核对记录", "body": "雨量核对记录。"})
        assert created.status_code == 201, created.text
        searched = client.post("/api/search", json={
            "query": "雨量", "document_ids": [created.json()["id"]], "mode": "local",
        })
        assert searched.status_code == 200, searched.text
        result = searched.json()
        assert len(result["citations"]) == 1
        endpoint = f"/api/research/{result['research_id']}/excerpts/export"
        for result_numbers in ([], None, "1", [1, 1], [0], [-1], [2], ["1"], [1.0], [True], [False]):
            rejected = client.post(endpoint, json={"result_numbers": result_numbers})
            assert rejected.status_code == 422, (result_numbers, rejected.text)
            assert "text/markdown" not in rejected.headers["content-type"]
            assert re.search(r"[\u4e00-\u9fff]", rejected.text)
        assert client.post(endpoint, json={}).status_code == 422
        for field in ("query", "quote", "title", "citations", "research_id"):
            rejected = client.post(endpoint, json={"result_numbers": [1], field: "伪造来源或原文"})
            assert rejected.status_code == 422, (field, rejected.text)
        missing = client.post("/api/research/missing-record/excerpts/export", json={"result_numbers": [1]})
        assert missing.status_code == 404
        assert "研究记录不存在" in missing.text
        empty_search = client.post("/api/search", json={
            "query": "absentuniquetoken", "document_ids": [created.json()["id"]], "mode": "local",
        })
        assert empty_search.status_code == 200, empty_search.text
        assert empty_search.json()["citations"] == []
        empty_export = client.post(
            f"/api/research/{empty_search.json()['research_id']}/excerpts/export",
            json={"result_numbers": [1]},
        )
        assert empty_export.status_code == 422
