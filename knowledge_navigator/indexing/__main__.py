import argparse
import json
from pathlib import Path

from .core import DocumentIndex
from .reading_list import build_reading_list, export_reading_list_markdown


def _export_conflict(path: Path, corpus: Path, index_path: Path) -> bool:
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


def main() -> None:
    parser = argparse.ArgumentParser(description="增量构建本地文档索引并检索带引用的内容")
    parser.add_argument("command", choices=("index", "search"), help="index 构建或更新索引，search 检索内容")
    parser.add_argument("corpus", help="文档语料目录")
    parser.add_argument("index", help="索引 JSON 文件路径")
    parser.add_argument("query", nargs="?", help="检索词，仅用于 search")
    parser.add_argument("--top-k", type=int, default=10, help="返回条目数，范围为 0 到 1000")
    parser.add_argument("--reading-list", action="store_true", help="以 Markdown 展示阅读清单")
    parser.add_argument("--export-md", metavar="PATH", help="将 Markdown 阅读清单导出到指定文件")
    args = parser.parse_args()

    if args.command == "index":
        if args.reading_list or args.export_md is not None:
            parser.error("--reading-list 和 --export-md 仅适用于 search")
    else:
        if args.query is None or not args.query.strip():
            parser.error("search 需要非空检索词")
        if not 0 <= args.top_k <= 1000:
            parser.error("--top-k 必须在 0 到 1000 之间")
        if args.export_md is not None and not args.export_md.strip():
            parser.error("--export-md 需要非空文件路径")
        if args.export_md is not None and _export_conflict(Path(args.export_md), Path(args.corpus), Path(args.index)):
            parser.error("Markdown 导出路径不能覆盖索引文件或语料中的现有文件")

    index = DocumentIndex(args.index)
    changes = index.refresh(args.corpus)
    if args.command == "index":
        print(json.dumps(changes, ensure_ascii=False, sort_keys=True))
        return

    hits = index.search(args.query, args.top_k)
    if args.reading_list or args.export_md is not None:
        reading_list = build_reading_list(args.query, hits, args.corpus)
        markdown = export_reading_list_markdown(reading_list)
        if args.export_md is not None:
            export_path = Path(args.export_md).expanduser()
            export_path.parent.mkdir(parents=True, exist_ok=True)
            export_path.write_text(markdown, encoding="utf-8")
        print(markdown, end="")
        return

    print(json.dumps(hits, ensure_ascii=False))


if __name__ == "__main__":
    main()
