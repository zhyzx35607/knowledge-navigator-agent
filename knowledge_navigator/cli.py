"""知识导航命令行入口。"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from .indexing.core import DocumentIndex
from .indexing.reading_list import build_reading_list, export_reading_list_markdown


_DESCRIPTION = "增量构建本地文档索引，检索带引用的内容，并生成 Markdown 阅读清单"


def _export_conflict(path: Path, corpus: Path, index_path: Path) -> bool:
    """Return whether *path* would overwrite an indexed input file."""
    target = path.expanduser().resolve()
    protected_paths = [index_path.expanduser().resolve()]
    corpus_root = corpus.expanduser().resolve()
    if corpus_root.is_dir():
        protected_paths.extend(source for source in corpus_root.rglob("*") if source.is_file())

    for protected in protected_paths:
        resolved = protected.resolve()
        if target == resolved:
            return True
        if target.exists() and protected.exists() and target.samefile(protected):
            return True
    return False


def build_parser() -> argparse.ArgumentParser:
    """Build the parser shared by ``python -m`` and the console script."""
    parser = argparse.ArgumentParser(
        description=_DESCRIPTION,
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
        epilog=(
            "示例：knowledge-navigator index ./资料 ./索引.json；"
            "knowledge-navigator search ./资料 ./索引.json 关键词 "
            "--reading-list --export-md ./阅读清单.md"
        ),
    )
    parser.add_argument(
        "command",
        choices=("index", "search"),
        metavar="{index,search}",
        help="index 构建或更新索引，search 检索内容",
    )
    parser.add_argument("corpus", metavar="CORPUS", help="文档语料目录")
    parser.add_argument("index", metavar="INDEX", help="索引 JSON 文件路径")
    parser.add_argument("query", nargs="?", metavar="QUERY", help="检索词，仅用于 search")
    parser.add_argument(
        "--top-k",
        type=int,
        default=10,
        metavar="N",
        help="返回条目数，范围为 0 到 1000",
    )
    parser.add_argument(
        "--reading-list",
        action="store_true",
        help="以 Markdown 格式输出阅读清单",
    )
    parser.add_argument(
        "--export-md",
        metavar="PATH",
        help="将 Markdown 阅读清单写入指定文件，并同时输出到终端",
    )
    return parser


def _validate_arguments(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    if args.command == "index":
        if args.query is not None:
            parser.error("index 不接受检索词，请移除 QUERY")
        if args.reading_list or args.export_md is not None:
            parser.error("--reading-list 和 --export-md 仅适用于 search")
        return

    if args.query is None or not args.query.strip():
        parser.error("search 需要非空检索词")
    if not 0 <= args.top_k <= 1000:
        parser.error("--top-k 必须在 0 到 1000 之间")
    if args.export_md is not None and not args.export_md.strip():
        parser.error("--export-md 需要非空文件路径")
    if args.export_md is not None and _export_conflict(
        Path(args.export_md), Path(args.corpus), Path(args.index)
    ):
        parser.error("Markdown 导出路径不能覆盖索引文件或语料中的现有文件")


def _render_reading_list(args: argparse.Namespace, hits: list[dict]) -> str:
    reading_list = build_reading_list(args.query, hits, args.corpus)
    markdown = export_reading_list_markdown(reading_list)
    if args.export_md is not None:
        export_path = Path(args.export_md).expanduser()
        export_path.parent.mkdir(parents=True, exist_ok=True)
        export_path.write_text(markdown, encoding="utf-8")
    return markdown


def main(argv: Sequence[str] | None = None) -> int:
    """Run the local indexing CLI and return a process exit status."""
    parser = build_parser()
    args = parser.parse_args(argv)
    _validate_arguments(parser, args)

    index = DocumentIndex(args.index)
    changes = index.refresh(args.corpus)
    if args.command == "index":
        print(json.dumps(changes, ensure_ascii=False, sort_keys=True))
        return 0

    hits = index.search(args.query, args.top_k)
    if args.reading_list or args.export_md is not None:
        print(_render_reading_list(args, hits), end="")
        return 0

    print(json.dumps(hits, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
