"""Reading lists built directly from ranked, citation-bearing local search hits."""
from __future__ import annotations

import re
from pathlib import Path


def build_reading_list(query: str, hits: list[dict], corpus: str | Path) -> dict:
    """Keep every hit in retrieval order with its original text and byte locator."""
    root = Path(corpus).resolve()
    entries = []
    for position, hit in enumerate(hits, 1):
        citation = dict(hit["citation"])
        entries.append({
            **hit,
            "position": position,
            "title": citation["heading"] or citation["path"],
            "summary": hit["text"],
            "source": (root / citation["path"]).resolve().as_uri(),
            "path": citation["path"],
            "citation": citation,
        })
    return {"query": query, "entries": entries}


def _markdown_text(value: str) -> str:
    single_line = " ".join(value.splitlines())
    return re.sub(r"([\\`*_\[\]<>])", r"\\\1", single_line)


def export_reading_list_markdown(reading_list: dict) -> str:
    """Render a portable reading list with verbatim excerpts and source links."""
    entries = reading_list["entries"]
    lines = ["# 阅读清单", "", f"检索词 {_markdown_text(reading_list['query'])}", ""]
    if not entries:
        lines.extend(["没有匹配的片段。", ""])
        return "\n".join(lines)

    for entry in entries:
        citation = entry["citation"]
        title = _markdown_text(entry["title"])
        fence = "`" * max(3, max((len(run) + 1 for run in re.findall(r"`+", entry["summary"])), default=3))
        lines.extend([
            f"## {entry['position']}. [{title}]({entry['source']})",
            "",
            f"- **相关度** {entry['score']:.6g}",
            f"- **来源路径** {_markdown_text(entry['path'])}",
            f"- **UTF-8 字节范围** [{citation['start_byte']}, {citation['end_byte']})",
            f"- **片段 ID** {_markdown_text(citation['chunk_id'])}",
            "",
            f"{fence}text",
            entry["summary"],
            fence,
            "",
        ])
    return "\n".join(lines)
