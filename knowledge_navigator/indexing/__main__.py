import argparse
import json
import re
import sys
from pathlib import Path

from .core import DocumentIndex


def _parse_selection(value: str, result_count: int) -> list[int]:
    parts = [part.strip() for part in value.split(",")]
    if not parts or any(not part for part in parts):
        raise ValueError("请用逗号分隔一个或多个结果编号")
    try:
        numbers = [int(part) for part in parts]
    except ValueError as exc:
        raise ValueError("结果编号必须是正整数") from exc
    if any(number < 1 or number > result_count for number in numbers):
        raise ValueError(f"结果编号必须在 1 到 {result_count} 之间")
    if len(set(numbers)) != len(numbers):
        raise ValueError("结果编号不能重复")
    return sorted(numbers)


def _prompt_selection(results: list[dict[str, object]]) -> list[int]:
    if not sys.stdin.isatty():
        raise ValueError("未提供 --select，交互选择需要终端 stdin；请使用 --select 1,3")
    print("搜索结果（按排名）：", file=sys.stderr)
    for number, result in enumerate(results, start=1):
        citation = result["citation"]
        title = citation["heading"] or citation["path"]
        print(f"  {number}. {title} — {citation['path']}", file=sys.stderr)
    print("请输入要导出的结果编号（逗号分隔）：", end="", file=sys.stderr, flush=True)
    selection = sys.stdin.readline()
    if not selection:
        raise ValueError("未读取到结果编号")
    return _parse_selection(selection, len(results))


def _fenced_block(value: str) -> str:
    longest = max((len(match.group(0)) for match in re.finditer(r"`+", value)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}text\n{value}\n{fence}"


def _reading_list(query: str, results: list[tuple[int, dict[str, object]]]) -> str:
    lines = ["# 阅读清单", "", "查询（原文）：", _fenced_block(query), "",
             "以下摘录均为来源原文，不是模型摘要。"]
    if not results:
        lines.extend(["", "没有匹配结果；阅读清单为空。"])
    for number, result in results:
        citation = result["citation"]
        heading = str(citation["heading"])
        path = str(citation["path"])
        title = heading if heading.strip() else path
        lines.extend([
            "",
            f"## 结果 {number}",
            "",
            f"- 标题：{title}",
            f"- 路径：`{path}`",
        ])
        if heading.strip():
            lines.append(f"- 章节：{heading}")
        lines.extend([
            f"- 引用字节偏移：start_byte={citation['start_byte']}, end_byte={citation['end_byte']}",
            "",
            "原文摘录：",
            _fenced_block(str(result["text"])),
        ])
    return "\n".join(lines) + "\n"


def _write_reading_list(path: str, query: str, selected: list[tuple[int, dict[str, object]]]) -> None:
    destination = Path(path)
    with destination.open("x", encoding="utf-8", newline="") as stream:
        stream.write(_reading_list(query, selected))


def main() -> None:
    parser = argparse.ArgumentParser(description="增量式、支持引用的本地文档索引与阅读清单工具")
    parser.add_argument("command", metavar="命令", choices=("index", "search"), help="建立或更新索引，或搜索文档")
    parser.add_argument("corpus", metavar="语料目录")
    parser.add_argument("index", metavar="索引文件")
    parser.add_argument("query", metavar="查询语句", nargs="?")
    parser.add_argument("--top-k", type=int, default=10, metavar="数量", help="最多返回的结果数（默认：10）")
    parser.add_argument("--select", metavar="编号列表", help="按搜索排名选择要导出的结果，编号从 1 开始，多个编号用逗号分隔")
    parser.add_argument("--export-reading-list", metavar="路径", help="将所选搜索结果导出到指定 Markdown 阅读清单文件")
    args = parser.parse_args()
    if args.command == "search" and args.query is None:
        parser.error("search 命令需要查询语句")
    if args.command == "index" and (args.select is not None or args.export_reading_list is not None):
        parser.error("--select and --export-reading-list can only be used with search")
    if args.select is not None and args.export_reading_list is None:
        parser.error("--select requires --export-reading-list")

    index = DocumentIndex(args.index)
    changes = index.refresh(args.corpus)
    if args.command == "index":
        print(json.dumps(changes, ensure_ascii=False, sort_keys=True))
    else:
        results = index.search(args.query, args.top_k)
        if args.export_reading_list is None:
            print(json.dumps(results, ensure_ascii=False))
            return

        try:
            if args.select is None:
                numbers = _prompt_selection(results) if results else []
            else:
                numbers = _parse_selection(args.select, len(results))
        except ValueError as exc:
            parser.error(str(exc))
        selected = [(number, results[number - 1]) for number in numbers]
        try:
            _write_reading_list(args.export_reading_list, args.query, selected)
        except FileExistsError:
            parser.error(f"输出文件已存在，拒绝覆盖：{args.export_reading_list}")
        except OSError as exc:
            parser.error(f"无法写入阅读清单：{exc}")
        print(json.dumps(results, ensure_ascii=False))
        print(f"阅读清单已导出：{args.export_reading_list}（{len(selected)} 条）", file=sys.stderr)


if __name__ == "__main__":
    main()
