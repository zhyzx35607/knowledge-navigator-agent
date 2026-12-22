import json
import subprocess
import sys

from knowledge_navigator.cli import main
from knowledge_navigator.indexing.core import DocumentIndex


def run_cli(*args):
    return subprocess.run(
        [sys.executable, "-m", "knowledge_navigator.indexing", *map(str, args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )


def make_corpus(tmp_path):
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    (corpus / "rainfall.md").write_text(
        "# Rainfall observations\n\nRainfall patterns affect the watershed.\n",
        encoding="utf-8",
    )
    return corpus


def test_default_search_keeps_json_output(tmp_path):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    indexed = run_cli("index", corpus, index_path)
    assert indexed.returncode == 0, indexed.stderr

    searched = run_cli("search", corpus, index_path, "rainfall")

    assert searched.returncode == 0, searched.stderr
    assert json.loads(searched.stdout) == DocumentIndex(index_path).search("rainfall", 10)


def test_reading_list_and_export_print_identical_markdown(tmp_path):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    index_result = run_cli("index", corpus, index_path)
    assert index_result.returncode == 0, index_result.stderr
    export_path = tmp_path / "nested" / "reading-list.md"

    searched = run_cli(
        "search", corpus, index_path, "rainfall", "--top-k", "1",
        "--reading-list", "--export-md", export_path,
    )

    assert searched.returncode == 0, searched.stderr
    assert searched.stdout.startswith("# 阅读清单\n")
    assert searched.stdout.endswith("\n")
    assert export_path.read_text(encoding="utf-8") == searched.stdout
    assert "## 1. [Rainfall observations]" in searched.stdout


def test_export_md_alone_shows_and_writes_empty_search_results(tmp_path):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    indexed = run_cli("index", corpus, index_path)
    assert indexed.returncode == 0, indexed.stderr
    export_path = tmp_path / "empty.md"

    searched = run_cli("search", corpus, index_path, "no-match-term", "--export-md", export_path)

    assert searched.returncode == 0, searched.stderr
    assert "没有匹配的片段" in searched.stdout
    assert export_path.read_text(encoding="utf-8") == searched.stdout


def test_export_cannot_overwrite_corpus_or_index_files(tmp_path):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    indexed = run_cli("index", corpus, index_path)
    assert indexed.returncode == 0, indexed.stderr
    source_path = corpus / "rainfall.md"
    original_source = source_path.read_bytes()
    original_index = index_path.read_bytes()

    source_export = run_cli("search", corpus, index_path, "rainfall", "--export-md", source_path)
    index_export = run_cli("search", corpus, index_path, "rainfall", "--export-md", index_path)

    assert source_export.returncode != 0
    assert index_export.returncode != 0
    assert source_path.read_bytes() == original_source
    assert index_path.read_bytes() == original_index


def test_search_requires_query_and_valid_top_k(tmp_path):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"

    missing_query = run_cli("search", corpus, index_path)
    blank_query = run_cli("search", corpus, index_path, "   ")
    negative_limit = run_cli("search", corpus, index_path, "rainfall", "--top-k", "-1")
    oversized_limit = run_cli("search", corpus, index_path, "rainfall", "--top-k", "1001")
    list_on_index = run_cli("index", corpus, index_path, "--reading-list")

    assert all(result.returncode != 0 for result in (
        missing_query, blank_query, negative_limit, oversized_limit, list_on_index,
    ))


def test_zero_limit_is_valid_and_produces_empty_reading_list(tmp_path):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    indexed = run_cli("index", corpus, index_path)
    assert indexed.returncode == 0, indexed.stderr

    searched = run_cli("search", corpus, index_path, "rainfall", "--top-k", "0", "--reading-list")

    assert searched.returncode == 0, searched.stderr
    assert "没有匹配的片段" in searched.stdout


def test_formal_cli_main_accepts_argv_and_returns_success(tmp_path, capsys):
    corpus = make_corpus(tmp_path)
    index_path = tmp_path / "index.json"
    export_path = tmp_path / "reading-list.md"

    assert main(["index", str(corpus), str(index_path)]) == 0
    capsys.readouterr()
    assert main([
        "search", str(corpus), str(index_path), "rainfall",
        "--reading-list", "--export-md", str(export_path),
    ]) == 0

    output = capsys.readouterr().out
    assert output.startswith("# 阅读清单\n")
    assert export_path.read_text(encoding="utf-8") == output


def test_cli_help_is_simplified_chinese_and_lists_reading_list_options():
    result = run_cli("--help")

    assert result.returncode == 0
    assert "生成 Markdown 阅读清单" in result.stdout
    assert "--reading-list" in result.stdout
    assert "--export-md PATH" in result.stdout
