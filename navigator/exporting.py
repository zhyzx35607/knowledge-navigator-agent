"""Readable exports of immutable research snapshots with live freshness labels."""
import json
import re
from html import escape
from urllib.parse import urljoin


def block(text):
    text = str(text)
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall(r"`+", text)), default=0))
    return f"{fence}text\n{text}\n{fence}"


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


def answer_markdown(record, base_url):
    lines = ["# 问题", "", block(record.get("query", "")), "", "# 回答", "",
             block(record.get("answer", record.get("message", "本次未生成回答。"))), "", "# 引用"]
    citations = record.get("citations", [])
    if not citations:
        lines += ["", "无引用。"]
    for index, citation in enumerate(citations, 1):
        title = citation.get("title", "来源资料")
        source_url = citation.get("source_url")
        if source_url:
            title = f"[{title}]({urljoin(base_url, source_url)})"
        version = citation.get("version", "未知")
        start = citation.get("start", "未知")
        end = citation.get("end", "未知")
        lines += ["", f"## 引用 {index}", "", f"来源：{title} · v{version} · 字符 {start}–{end}",
                  "", block(citation.get("quote", citation.get("snippet", "")))]
    return "\n".join(lines) + "\n"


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
