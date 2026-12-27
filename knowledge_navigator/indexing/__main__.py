import argparse
import json
import sys
from pathlib import Path

from .core import DocumentIndex, search_markdown


def _positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("编号必须是正整数") from error
    if number < 1:
        raise argparse.ArgumentTypeError("编号必须是正整数")
    return number


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="为本地文档建立可增量更新的索引，并按检索结果生成 Markdown 阅读清单"
    )
    parser.add_argument(
        "command",
        choices=("index", "search"),
        help="index 更新索引，search 检索文档",
    )
    parser.add_argument(
        "corpus",
        metavar="语料目录",
        help="包含待索引文档的目录",
    )
    parser.add_argument(
        "index",
        metavar="索引文件",
        help="存储增量索引的 JSON 文件",
    )
    parser.add_argument(
        "query",
        nargs="?",
        metavar="检索词",
        help="search 命令使用的检索词",
    )
    parser.add_argument("--top-k", type=int, default=10, help="最多返回多少条检索结果，默认 10")
    parser.add_argument(
        "--select",
        nargs="*",
        type=_positive_int,
        metavar="编号",
        help="按检索排名选择结果，编号从 1 开始；重复编号会去重",
    )
    parser.add_argument(
        "--export",
        type=Path,
        metavar="Markdown路径",
        help="将所选结果导出为 Markdown 文件；有检索命中时必须同时提供 --select",
    )
    return parser


def _write_export(path: Path, markdown: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write(markdown)


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)

    if args.command == "index" and (args.query is not None or args.select is not None or args.export is not None):
        parser.error("index 命令不接受 query、--select 或 --export")
    if args.command == "search" and (args.query is None or not args.query.strip()):
        parser.error("search 命令需要非空检索词 query")
    if args.select is not None and not args.select:
        parser.error("--select 至少需要一个编号")
    if args.select is not None and args.export is None:
        parser.error("--select 需要与 --export 一起使用")

    try:
        index = DocumentIndex(args.index)
        changes = index.refresh(args.corpus)
        if args.command == "index":
            print(json.dumps(changes, ensure_ascii=False, sort_keys=True))
            return 0

        results = index.search(args.query, args.top_k)
        if args.export is None:
            print(json.dumps(results, ensure_ascii=False))
            return 0

        if results and args.select is None:
            parser.error("检索到结果，请使用 --select 指定要导出的编号")

        selected_numbers = sorted(set(args.select or []))
        invalid_numbers = [number for number in selected_numbers if number > len(results)]
        if invalid_numbers:
            available = f"1 到 {len(results)}" if results else "无可选编号"
            parser.error(
                f"选择编号超出检索结果范围：{', '.join(map(str, invalid_numbers))}；可选范围为{available}"
            )

        selected_results = [
            {**results[number - 1], "result_number": number}
            for number in selected_numbers
        ]
        markdown = search_markdown(args.query, selected_results)
        try:
            _write_export(args.export, markdown)
        except FileExistsError as error:
            if error.filename is not None and Path(error.filename) == args.export:
                print(f"indexing: 文件已存在，未覆盖：{args.export}", file=sys.stderr)
            else:
                print(f"indexing: {error}", file=sys.stderr)
            return 2
        print(
            f"已导出 {len(selected_results)} 条结果到 {args.export}",
            file=sys.stderr,
        )
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"indexing: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
