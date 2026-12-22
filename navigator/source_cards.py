"""Markdown serialization for evidence-backed answer cards."""
from __future__ import annotations

from .exporting import block


def _shorten(text, limit):
    text = str(text).strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _locator(citation):
    start, end = citation.get("start"), citation.get("end")
    if start is not None and end is not None:
        return f"字符 {start}–{end}"
    paragraph_id = citation.get("paragraph_id")
    if paragraph_id is not None and paragraph_id != "":
        return f"段落 {paragraph_id}"
    return "定位信息不可用"


def answer_card_markdown(query, result):
    """Render the returned answer and its exact source excerpts as Markdown."""
    if result.get("status") == "not_found":
        conclusion = "未检索到匹配内容。"
        citations = []
    else:
        citations = result.get("citations", [])
        if result.get("mode") == "local" and citations:
            excerpts = [_shorten(citation.get("quote", ""), 80) for citation in citations[:3]]
            conclusion = "原文摘录（未调用语言模型）：\n" + "\n".join(
                f"{index}. {excerpt}" for index, excerpt in enumerate(excerpts, 1))
        else:
            conclusion = _shorten(result.get("answer") or result.get("message") or "本次未生成结论。", 280)

    lines = ["# 答案卡", "", "## 问题", "", block(query), "", "## 结论", "", block(conclusion)]
    if not citations:
        lines.extend(["", "## 来源与证据", "", "无匹配来源。" if result.get("status") == "not_found"
                      else "本次没有可引用的来源。"])
        return "\n".join(lines) + "\n"

    sources = {}
    for citation in citations:
        document_id = citation.get("document_id") or citation.get("title") or "unknown-source"
        sources.setdefault(document_id, []).append(citation)

    lines.extend(["", "## 来源与证据"])
    for index, source_citations in enumerate(sources.values(), 1):
        first = source_citations[0]
        filename = first.get("filename")
        title = first.get("title")
        source_name = filename or title or first.get("document_id") or "来源资料"
        if filename and title and filename != title:
            source_name = f"{filename}（{title}）"
        lines.extend(["", f"### 来源 {index}", "", "文件/标题：", "", block(source_name)])
        for excerpt_index, citation in enumerate(source_citations, 1):
            lines.extend(["", f"摘录 {excerpt_index} · 定位：{_locator(citation)}", "",
                          block(citation.get("quote", ""))])
    return "\n".join(lines) + "\n"
