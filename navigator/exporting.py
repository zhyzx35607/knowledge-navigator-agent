"""Readable exports of immutable research snapshots with live freshness labels."""
import json
import re
from html import escape
from urllib.parse import urlencode


def block(text):
    text = str(text)
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", text)), default=0))
    return f"{fence}text\n{text}\n{fence}"


def reading_excerpts_markdown(record, result_numbers, *, base_url="") -> str:
    if not isinstance(result_numbers, list) or not result_numbers:
        raise ValueError("请提供非空的结果编号列表")
    if any(type(number) is not int for number in result_numbers):
        raise ValueError("结果编号必须是整数")
    if len(set(result_numbers)) != len(result_numbers):
        raise ValueError("结果编号不能重复")
    citations = record.get("citations", [])
    if any(number < 1 or number > len(citations) for number in result_numbers):
        raise ValueError("结果编号超出检索结果范围")

    lines = ["# 阅读摘录", "", "摘录保留保存时的检索原文，按所选编号顺序排列。", "", "## 检索词", "",
             block(record["query"])]
    for key, label in (("research_id", "检索记录"), ("recorded_at", "保存时间")):
        if record.get(key) is not None:
            lines += ["", block(f"{label}：{record[key]}")]
    for number in result_numbers:
        citation = citations[number - 1]
        metadata = [f"标题：{citation['title']}", f"文档 ID：{citation['document_id']}",
                    f"引用 ID：{citation['citation_id']}"]
        params = {"document_id": citation["document_id"]}
        for key, label in (("version", "来源版本"), ("start", "起始字符偏移"), ("end", "结束字符偏移")):
            if citation.get(key) is not None:
                metadata.append(f"{label}：{citation[key]}")
                params[key] = citation[key]
        if citation.get("start") is not None or citation.get("end") is not None:
            metadata.append("字符偏移从 0 起，结束位置不含。")
        else:
            metadata.append("字符位置：未记录")
        if citation.get("digest"):
            metadata.append(f"SHA256：{citation['digest']}")
        if citation.get("stale"):
            metadata.append("当前复核：" + citation.get("stale_reason", "引用已过期，请核对来源"))
        elif citation.get("freshness") == "relocated":
            metadata.append("当前复核：文档已更新，原文仍存在；此处保留保存时的位置。")
        params["read"] = 1
        source_url = base_url.rstrip("/") + "/?" + urlencode(params)
        lines += ["", f"## 结果 {number}", "", "### 来源", "", block("\n".join(metadata)), "",
                  f"[打开来源文档]({source_url})", "", "### 原文", "", block(citation["quote"])]
    return "\n".join(lines) + "\n"


def research_markdown(record):
    labels = {"stale": "存在过期引用，请重新检索", "current": "引用与当前文档一致", "none": "没有引用证据"}
    lines = ["# 研究记录", "", f"记录 ID：{record['research_id']}", f"保存时间：{record['recorded_at']}",
             f"复核时间：{record['checked_at']}", f"引用状态：{labels[record['evidence_status']]}",
             "", "这是保存时的检索快照；复核仅检查引用版本、哈希和原文，不验证回答语义。", "", "## 问题", "",
             block(record["query"]), "", "## 检索设置", "", block(json.dumps({key: record.get(key) for key in (
                 "mode", "status", "scope_document_ids", "scope_collection_ids", "scope_entry_ids", "model_calls",
                 "retrieval", "parent_research_id", "research_depth", "continuation_context")},
                 ensure_ascii=False, indent=2)), "", "## 回答", "", block(record.get("answer", record.get("message", "本次未生成回答。")))]
    for index, item in enumerate(record.get("citations", []), 1):
        lines += ["", f"## 引用 {index}", "", "状态：" + (item["stale_reason"] if item["stale"] else "文档已更新，引文仍有效" if item.get("freshness") == "relocated" else "当前版本一致"),
                  block(f"{item['title']}\n{item['citation_id']}\nSHA256 {item['digest']}"), "", block(item["quote"])]
        if item.get("diff"):
            lines += ["", block("\n".join(item["diff"]))]
    for pair in record.get("conflicts", []):
        lines += ["", "## 矛盾证据", "", block(pair["subject"])]
        for side in ("left", "right"):
            item = pair[side]
            lines += [block(f"{item['title']} v{item['version']} · {item['start']}–{item['end']}\n{item['quote']}")]
    lines += ["", "## 保存时的动作摘要", "", block(json.dumps(record.get("trace", []), ensure_ascii=False, indent=2)), ""]
    return "\n".join(lines)


def tree_export(tree, format, *, record_id=None):
    def flatten(node, depth=0):
        yield node["record"], depth
        for child in node["children"]:
            yield from flatten(child, depth + 1)

    records = list(flatten(tree))
    if format == "json":
        selected = next((record for record, _ in records if record["research_id"] == record_id), tree["record"])
        return json.dumps({**selected, "tree": tree}, ensure_ascii=False, indent=2)
    if format == "html":
        items = "".join(f'<li style="margin-inline-start:{depth}em"><a href="#node-{i}">'
                        f'{escape(record["query"])}</a></li>' for i, (record, depth) in enumerate(records, 1))
        sections = []
        for i, (record, _) in enumerate(records, 1):
            citations, references = [], []
            for j, item in enumerate(record.get("citations", []), 1):
                anchor = f"note-{i}-{j}"
                references.append(f'<a href="#{anchor}">[{j}]</a>')
                freshness = item.get("stale_reason") or (
                    "文档已更新，引文仍有效" if item.get("freshness") == "relocated" else "当前版本一致")
                diff = "\n".join(item.get("diff", []))
                version = item.get("version", "未知")
                start = item.get("start", 0)
                end = item.get("end", start + len(item["quote"]))
                digest = item.get("digest", "")
                citations.append(f'<li id="{anchor}"><strong>{escape(item["title"])} v{version}</strong>'
                                 f'<p>{escape(freshness)} · {start}–{end} · '
                                 f'SHA256 <code>{escape(digest)}</code></p>'
                                 f'<blockquote>{escape(item["quote"])}</blockquote>'
                                 + (f'<pre>{escape(diff)}</pre>' if diff else "") + '</li>')
            conflicts = []
            for pair in record.get("conflicts", []):
                evidence = []
                for side in ("left", "right"):
                    item = pair[side]
                    evidence.append(f'<blockquote><strong>{escape(item["title"])} v{item.get("version", "未知")} · '
                                    f'{item.get("start", 0)}–{item.get("end", len(item["quote"]))}</strong><br>'
                                    f'{escape(item["quote"])}</blockquote>')
                conflicts.append(f'<h3>矛盾证据 · {escape(pair["subject"])}</h3>{"".join(evidence)}')
            answer = escape(record.get("answer", record.get("message", "本次未生成回答。")))
            notes = f'<h3>引用</h3><ol>{"".join(citations)}</ol>' if citations else ""
            sections.append(f'<section id="node-{i}"><h2>{escape(record["query"])}</h2>'
                            f'<p><time>{escape(record["recorded_at"])}</time></p>'
                            f'<p class="answer">{answer} {" ".join(references)}</p>'
                            f'{"".join(conflicts)}{notes}</section>')
        return ('<!doctype html><html lang="zh"><meta charset="utf-8"><title>研究报告</title>'
                '<style>body{max-width:70ch;margin:3rem auto;padding:0 1rem;font:16px system-ui;overflow-wrap:anywhere}'
                'pre,blockquote,.answer{white-space:pre-wrap}@media print{h2,h3{break-after:avoid}'
                'blockquote{break-inside:avoid}body{margin:0;padding:0}}</style>'
                f'<h1>研究报告</h1><nav aria-label="目录"><ol>{items}</ol></nav>{"".join(sections)}</html>')
    toc, sections, notes = ["# 研究报告", "", "## 目录", ""], [], []
    for i, (record, depth) in enumerate(records, 1):
        label = " ".join(record["query"].split()).replace("[", "\\[").replace("]", "\\]")
        toc.append(f'{"  " * depth}- [{label}](#node-{i})')
        refs = []
        for j, citation in enumerate(record.get("citations", []), 1):
            note = f"{i}-{j}"
            refs.append(f"[^{note}]")
            title = " ".join(citation["title"].split())
            notes.append(f'[^{note}]: {title}, v{citation["version"]}, `{citation["citation_id"]}`')
        sections.extend(["", f'<a id="node-{i}"></a>', research_markdown(record), " ".join(refs)])
    return "\n".join(toc + sections + [""] + notes)
