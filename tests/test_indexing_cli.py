import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def run_cli(*arguments):
    return subprocess.run(
        [sys.executable, "-m", "knowledge_navigator.indexing", *map(str, arguments)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def make_corpus(tmp_path):
    corpus = tmp_path / "中文资料"
    source = corpus / "观察记录.md"
    source.parent.mkdir(parents=True)
    source.write_text(
        "# 河口巡查\n\n"
        "电导 探头校准 后记录河口盐度。\n\n"
        "## 复核步骤\n\n"
        "探头校准 记录需要由第二位观察员复核。\n",
        encoding="utf-8",
    )
    return corpus


def test_search_cli_exports_selected_real_results_as_markdown(tmp_path):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    export_path = tmp_path / "导出目录" / "阅读清单.md"

    result = run_cli(
        "search", corpus, index_path, "探头校准", "--select", "1", "--export", export_path,
    )

    assert result.returncode == 0, result.stderr
    assert export_path.is_file()
    markdown = export_path.read_text(encoding="utf-8")
    assert "探头校准 记录需要由第二位观察员复核。" in markdown
    assert "`观察记录.md`" in markdown
    assert "`复核步骤`" in markdown
    assert "原文位置（字节）" in markdown
    assert "电导 探头校准 后记录河口盐度。" not in markdown
    assert "已导出 1 条结果" in result.stderr


def test_search_cli_keeps_json_as_default_output(tmp_path):
    corpus = make_corpus(tmp_path)
    result = run_cli("search", corpus, tmp_path / "index.json", "探头校准")

    assert result.returncode == 0, result.stderr
    rows = json.loads(result.stdout)
    assert len(rows) == 2
    assert rows[0]["citation"]["path"] == "观察记录.md"
    assert rows[0]["text"]


def test_search_cli_deduplicates_selected_numbers_and_never_overwrites(tmp_path):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    export_path = tmp_path / "reading-list.md"
    args = ("search", corpus, index_path, "探头校准", "--select", "2", "2", "--export", export_path)

    first = run_cli(*args)
    assert first.returncode == 0, first.stderr
    original = export_path.read_text(encoding="utf-8")
    assert "## 2." in original
    assert first.stderr.count("已导出") == 1

    second = run_cli(*args)
    assert second.returncode == 2
    assert "文件已存在" in second.stderr
    assert export_path.read_text(encoding="utf-8") == original


def test_search_cli_rejects_empty_and_out_of_range_selections(tmp_path):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    empty = run_cli("search", corpus, index_path, "探头校准", "--select", "--export", tmp_path / "empty.md")
    outside = run_cli(
        "search", corpus, index_path, "探头校准", "--select", "3", "--export", tmp_path / "outside.md",
    )

    assert empty.returncode == 2
    assert "--select 至少需要一个编号" in empty.stderr
    assert outside.returncode == 2
    assert "选择编号超出检索结果范围" in outside.stderr
    assert not (tmp_path / "empty.md").exists()
    assert not (tmp_path / "outside.md").exists()


def test_search_cli_exports_a_readable_empty_result(tmp_path):
    corpus = make_corpus(tmp_path)
    export_path = tmp_path / "no-matches.md"
    result = run_cli(
        "search", corpus, tmp_path / "index.json", "不存在的检索词", "--export", export_path,
    )

    assert result.returncode == 0, result.stderr
    assert "没有匹配结果" in export_path.read_text(encoding="utf-8")


def test_help_uses_chinese_positional_names(monkeypatch):
    monkeypatch.setenv("PYTHONIOENCODING", "ascii")
    result = run_cli("--help")

    assert result.returncode == 0
    for name in ("语料目录", "索引文件", "检索词", "Markdown路径"):
        assert name in result.stdout


def test_index_error_does_not_report_an_export_path(tmp_path):
    corpus = make_corpus(tmp_path)
    occupied_parent = tmp_path / "已有文件"
    occupied_parent.write_text("占位", encoding="utf-8")

    result = run_cli("index", corpus, occupied_parent / "index.json")

    assert result.returncode == 2
    assert occupied_parent.name in result.stderr
    assert "未覆盖" not in result.stderr
    assert "None" not in result.stderr


def test_search_cli_uses_utf8_with_legacy_output_encoding(tmp_path, monkeypatch):
    monkeypatch.setenv("PYTHONIOENCODING", "cp1252")
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    export_path = tmp_path / "阅读清单.md"

    search = run_cli("search", corpus, index_path, "探头校准")
    assert search.returncode == 0, search.stderr
    assert json.loads(search.stdout)[0]["citation"]["path"] == "观察记录.md"

    export = run_cli(
        "search", corpus, index_path, "探头校准", "--select", "1", "--export", export_path,
    )
    assert export.returncode == 0, export.stderr
    assert "已导出 1 条结果" in export.stderr


def test_search_cli_preserves_markdown_delimiters_in_source_and_excerpt(tmp_path):
    corpus = tmp_path / "中文资料"
    corpus.mkdir()
    source = corpus / "`巡查`.md"
    excerpt = "探头校准 对照 ```原文``` 记录。"
    source.write_text(f"# `章节`\n\n{excerpt}\n", encoding="utf-8")
    export_path = tmp_path / "阅读清单.md"

    result = run_cli(
        "search", corpus, tmp_path / "index.json", "探头校准",
        "--select", "1", "--export", export_path,
    )

    assert result.returncode == 0, result.stderr
    markdown = export_path.read_text(encoding="utf-8")
    assert "## 1. `` `巡查` ``" in markdown
    assert "- 来源：`` `巡查`.md ``" in markdown
    assert "- 章节：`` `章节` ``" in markdown
    assert f"````text\n{excerpt}\n````" in markdown
