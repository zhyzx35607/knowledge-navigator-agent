"""Readable exports of immutable research snapshots with live freshness labels."""
import json
import re
from html import escape
from urllib.parse import urlencode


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


def topic_pack_markdown(pack):
    freshness_labels = {
        "current": "保存的引用与当前文档一致",
        "relocated": "原文仍存在，但在当前版本中的位置已变化",
        "changed": "警告：保存的引用已过期，当前内容已变化",
        "missing": "警告：保存的引用已过期，当前版本中未找到原文",
        "deleted": "警告：保存引用所对应的文档已删除",
    }
    metadata_keys = (
        "id", "created_at", "research_id", "recorded_at", "mode", "status",
        "evidence_status", "checked_at", "stale_citation_count",
    )
    lines = [
        "# 主题知识包", "", "## 名称", "", block(pack["name"]), "",
        "## 保存信息", "", block(json.dumps(
            {key: pack.get(key) for key in metadata_keys}, ensure_ascii=False, indent=2)), "",
        "这是保存的研究结果快照。引用复核只比较来源版本和原文，不验证回答语义；导出不会重新检索或调用模型。",
        "", "## 当前引用状态", "", block(json.dumps({
            "evidence_status": pack.get("evidence_status"),
            "checked_at": pack.get("checked_at"),
            "stale_citation_count": pack.get("stale_citation_count"),
        }, ensure_ascii=False, indent=2)),
    ]
    if pack.get("stale_citation_count", 0):
        lines += ["", "警告：一个或多个保存的引用已过期，请查看各来源的复核状态。"]
    lines += ["", "## 问题", "", block(pack["query"]), "",
              "## 回答", "", block(pack.get("answer", pack.get("message", "本次未生成回答。")))]

    for index, citation in enumerate(pack.get("citations", []), 1):
        freshness = citation.get("freshness", "unknown")
        label = freshness_labels.get(freshness, "引用状态未知")
        if citation.get("stale_reason"):
            label = "警告：" + str(citation["stale_reason"])
        metadata = {key: value for key, value in citation.items()
                    if key not in {"quote", "parent_quote", "current_quote"}}
        original_url = "/?" + urlencode({
            "document_id": citation.get("document_id", ""),
            "version": citation.get("version", ""),
            "start": citation.get("start", ""),
            "end": citation.get("end", ""),
            "citation_id": citation.get("citation_id", ""),
        })
        lines += [
            "", f"## 来源 {index}", "", "复核状态：", "", block(label), "",
            "保存的来源信息、版本、位置与 SHA256：", "",
            block(json.dumps(metadata, ensure_ascii=False, indent=2)), "",
            "保存时的原文引句：", "", block(citation.get("quote", "")), "",
            f"[打开保存版本来源]({original_url})",
        ]
        if citation.get("parent_quote") is not None:
            lines += ["", "保存时的上下文：", "", block(citation["parent_quote"])]
        if citation.get("current_quote"):
            lines += ["", "复核时当前版本匹配到的原文：", "", block(citation["current_quote"])]
        if freshness == "relocated" and citation.get("current_version") is not None:
            current_url = "/?" + urlencode({
                "document_id": citation.get("document_id", ""),
                "version": citation["current_version"],
                "start": citation.get("current_start", ""),
                "end": citation.get("current_end", ""),
                "citation_id": citation.get("citation_id", ""),
            })
            lines += ["", f"[打开当前版本位置]({current_url})"]
    lines.append("")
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
