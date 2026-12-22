from copy import deepcopy
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import url2pathname

from knowledge_navigator.indexing.core import DocumentIndex
from knowledge_navigator.indexing.reading_list import (
    build_reading_list,
    export_reading_list_markdown,
)


def hit(path="notes.md", heading="Reading notes", text="Original passage", score=2.5,
        start=10, chunk_id="chunk-1"):
    return {"score": score, "text": text, "citation": {
        "path": path, "heading": heading, "start_byte": start,
        "end_byte": start + len(text.encode("utf-8")), "chunk_id": chunk_id,
    }}


def test_reading_list_preserves_ranked_hits_and_citation_metadata(tmp_path):
    hits = [hit(score=4.2), hit(text="A second passage", score=0.8, chunk_id="chunk-2")]
    original = deepcopy(hits)

    result = build_reading_list("reading", hits, tmp_path)

    assert result["query"] == "reading"
    assert [entry["position"] for entry in result["entries"]] == [1, 2]
    assert [entry["score"] for entry in result["entries"]] == [4.2, 0.8]
    assert [entry["summary"] for entry in result["entries"]] == [item["text"] for item in hits]
    assert [entry["citation"] for entry in result["entries"]] == [item["citation"] for item in hits]
    assert all(entry["path"] == "notes.md" for entry in result["entries"])
    assert all(entry["title"] == "Reading notes" for entry in result["entries"])
    assert hits == original
    result["entries"][0]["citation"]["heading"] = "Changed title"
    assert hits == original


def test_file_links_resolve_corpus_and_encode_special_path_characters(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    corpus = Path("corpus")
    path = "子目录/notes [draft] #1 (review).md"

    entry = build_reading_list("notes", [hit(path=path, heading="")], corpus)["entries"][0]

    assert entry["title"] == path
    assert entry["source"] == (corpus / path).resolve().as_uri()
    assert urlsplit(entry["source"]).scheme == "file"
    assert Path(url2pathname(urlsplit(entry["source"]).path)) == (corpus / path).resolve()


def test_markdown_retains_order_original_excerpts_and_source_locators(tmp_path):
    first = hit(path="雨量.md", heading="# 雨量 [记录] _draft_", text="Original 雨量\n`````text\nsource\n`````", score=3.0)
    second = hit(path="follow-up.txt", heading="Next source", score=1.0, chunk_id="chunk-2")
    reading_list = build_reading_list("雨量 [reading]", [first, second], tmp_path)

    markdown = export_reading_list_markdown(reading_list)

    assert "检索词 雨量 \\[reading\\]" in markdown
    assert markdown.index("## 1.") < markdown.index("## 2.")
    assert "[# 雨量 \\[记录\\] \\_draft\\_]" in markdown
    for entry in reading_list["entries"]:
        assert entry["source"] in markdown
        assert entry["summary"] in markdown
        assert entry["citation"]["chunk_id"] in markdown
        assert f"[{entry['citation']['start_byte']}, {entry['citation']['end_byte']})" in markdown
    assert "``````text\n" + first["text"] + "\n``````" in markdown
    assert markdown.endswith("\n")


def test_empty_reading_list_exports_explicit_no_matches(tmp_path):
    result = build_reading_list("missing", [], tmp_path)

    assert result == {"query": "missing", "entries": []}
    markdown = export_reading_list_markdown(result)
    assert "missing" in markdown
    assert "没有匹配的片段" in markdown
    assert "## 1." not in markdown


def test_real_search_retains_utf8_byte_provenance_after_reloading_index(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "观察.md").write_text("# Rainfall 观察\n\n☔ Rainfall observations remain in their original source.\n", encoding="utf-8")
    (corpus / "follow-up.txt").write_text("A rainfall follow-up question.\n", encoding="utf-8")
    index_path = tmp_path / "index.json"
    DocumentIndex(index_path).refresh(corpus)
    hits = DocumentIndex(index_path).search("rainfall", limit=10)

    reading_list = build_reading_list("rainfall", hits, corpus)

    assert len(reading_list["entries"]) == 2
    assert [entry["score"] for entry in reading_list["entries"]] == sorted(
        (entry["score"] for entry in reading_list["entries"]), reverse=True)
    for entry in reading_list["entries"]:
        citation = entry["citation"]
        source = (corpus / citation["path"]).read_bytes()
        assert source[citation["start_byte"]:citation["end_byte"]].decode("utf-8") == entry["summary"]
