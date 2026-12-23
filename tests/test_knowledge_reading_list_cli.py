import json

import pytest

from knowledge_navigator.indexing.__main__ import main


def _corpus(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    sources = {
        "a.md": "# Alpha\nquasar alpha material.\n",
        "b.md": "quasar beta material.\n",
        "c.md": "# Gamma\nquasar gamma material.\n",
    }
    for path, text in sources.items():
        (corpus / path).write_text(text, encoding="utf-8")
    return corpus, sources


def _run(monkeypatch, corpus, index_path, *arguments):
    monkeypatch.setattr(
        "sys.argv",
        ["knowledge_navigator.indexing", "search", str(corpus), str(index_path), "quasar", *arguments],
    )
    main()


def test_exports_selected_actual_ranked_results_and_byte_citations(tmp_path, monkeypatch, capsys):
    corpus, sources = _corpus(tmp_path)
    output = tmp_path / "reading-list.md"
    _run(monkeypatch, corpus, tmp_path / "index.json", "--select", "1,3", "--export-reading-list", str(output))

    captured = capsys.readouterr()
    ranked = json.loads(captured.out)
    assert [result["citation"]["path"] for result in ranked] == ["a.md", "b.md", "c.md"]
    assert "阅读清单已导出" in captured.err

    reading_list = output.read_text(encoding="utf-8")
    assert "查询（原文）" in reading_list
    assert "quasar" in reading_list
    assert "以下摘录均为来源原文，不是模型摘要。" in reading_list
    assert "## 结果 1" in reading_list
    assert "## 结果 3" in reading_list
    assert "## 结果 2" not in reading_list
    assert "- 标题：Alpha" in reading_list
    assert "- 章节：Alpha" in reading_list
    assert "- 标题：Gamma" in reading_list
    assert "- 章节：Gamma" in reading_list
    assert "- 路径：`a.md`" in reading_list
    assert "- 路径：`c.md`" in reading_list
    assert sources["a.md"].encode()[ranked[0]["citation"]["start_byte"]:ranked[0]["citation"]["end_byte"]].decode() in reading_list
    assert "quasar beta material." not in reading_list


def test_empty_search_exports_valid_empty_list_without_prompt(tmp_path, monkeypatch, capsys):
    corpus, _ = _corpus(tmp_path)
    output = tmp_path / "empty.md"
    monkeypatch.setattr(
        "sys.argv",
        ["knowledge_navigator.indexing", "search", str(corpus), str(tmp_path / "index.json"), "nonexistent",
         "--export-reading-list", str(output)],
    )

    main()

    captured = capsys.readouterr()
    assert json.loads(captured.out) == []
    assert "（0 条）" in captured.err
    assert "没有匹配结果；阅读清单为空。" in output.read_text(encoding="utf-8")


def test_refuses_to_overwrite_and_leaves_source_unchanged(tmp_path, monkeypatch):
    corpus, sources = _corpus(tmp_path)
    source_path = corpus / "a.md"
    before = source_path.read_bytes()
    output = tmp_path / "existing.md"
    output.write_text("keep this file\n", encoding="utf-8")

    with pytest.raises(SystemExit) as error:
        _run(monkeypatch, corpus, tmp_path / "index.json", "--select", "1", "--export-reading-list", str(output))

    assert error.value.code == 2
    assert output.read_text(encoding="utf-8") == "keep this file\n"
    assert source_path.read_bytes() == before
    assert sources["a.md"].encode() == before


def test_export_without_selection_rejects_noninteractive_stdin(tmp_path, monkeypatch, capsys):
    corpus, _ = _corpus(tmp_path)
    monkeypatch.setattr(
        "sys.argv",
        ["knowledge_navigator.indexing", "search", str(corpus), str(tmp_path / "index.json"), "quasar",
         "--export-reading-list", str(tmp_path / "interactive.md")],
    )

    with pytest.raises(SystemExit) as error:
        main()

    assert error.value.code == 2
    assert "交互选择需要终端 stdin" in capsys.readouterr().err
    assert not (tmp_path / "interactive.md").exists()
