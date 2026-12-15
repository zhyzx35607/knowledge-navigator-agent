"""在既有资料与 FTS5 索引中查找原文，不生成解释或模型结论。"""
from __future__ import annotations

from urllib.parse import urlencode

from navigator.store import terms


def _source_url(document_id: str, version: int, start: int, end: int) -> str:
    query = urlencode({"document_id": document_id, "read": 1, "version": version,
                       "start": start, "end": end})
    return "/?" + query


def _snippet(body: str, start: int, end: int, context_chars: int) -> dict:
    left, right = max(0, start - context_chars), min(len(body), end + context_chars)
    return {"before": body[left:start], "match": body[start:end], "after": body[end:right],
            "snippet": body[left:right]}


def _keyword_location(query: str, quote: str) -> tuple[int, int] | None:
    """返回命中原文片段内一个实际检索词的位置，避免高亮整段。"""
    folded_parts, original_positions = [], []
    for index, character in enumerate(quote):
        folded_character = character.casefold()
        folded_parts.append(folded_character)
        original_positions.extend([index] * len(folded_character))
    folded = "".join(folded_parts)
    phrase = query.strip()
    needles = ([phrase] if phrase else []) + terms(query)
    for needle in needles:
        needle_folded = needle.casefold()
        at = folded.find(needle_folded)
        if at >= 0 and needle_folded:
            return original_positions[at], original_positions[at + len(needle_folded) - 1] + 1
    return None


def lookup_sources(store, query: str, document_ids: list[str] | None,
                   current_document_id: str | None, include_keyword: bool = False,
                   limit: int = 20, context_chars: int = 90) -> dict:
    """在给定资料范围内返回精确命中及可选 BM25 命中。

    调用方负责按项目/集合筛选 ``document_ids``。结果位置均为 Unicode 字符偏移，
    可直接传给阅读器定位；每条结果保留原文摘录和相邻上下文。
    """
    query = query.strip()
    documents = store.documents()
    scope = list(dict.fromkeys(document_ids if document_ids is not None else
                                (document["id"] for document in documents)))
    if current_document_id:
        scope = [document_id for document_id in scope if document_id != current_document_id]
    allowed = set(scope)
    if not query or not scope:
        return {"exact_matches": [], "keyword_matches": []}

    by_id = {document["id"]: document for document in documents if document["id"] in allowed}
    exact_matches = []
    for document_id in scope:
        document = by_id.get(document_id)
        if not document:
            continue
        body = document["body"]
        cursor = 0
        while len(exact_matches) < limit:
            start = body.find(query, cursor)
            if start < 0:
                break
            end = start + len(query)
            parts = _snippet(body, start, end, context_chars)
            exact_matches.append({
                "document_id": document_id,
                "title": document["title"],
                "collection_id": document.get("collection_id"),
                "entry_ids": document.get("entry_ids", []),
                "version": document["version"],
                "digest": document["digest"],
                "start": start,
                "end": end,
                "quote": parts["match"],
                "before": parts["before"],
                "after": parts["after"],
                "context": parts["snippet"],
                "match_type": "exact",
                "source_url": _source_url(document_id, document["version"], start, end),
            })
            # Advance one Unicode character to preserve overlapping occurrences.
            cursor = start + 1
        if len(exact_matches) >= limit:
            break

    keyword_matches = []
    if include_keyword:
        for hit in store.retrieve(query, scope, limit=limit):
            document = by_id.get(hit["document_id"])
            if (not document or document["version"] != hit["version"]
                    or document["digest"] != hit["digest"]):
                continue
            location = _keyword_location(query, hit["quote"])
            # A title-only FTS hit has no matching body location to highlight.
            if location is None:
                continue
            local_start, local_end = location
            start, end = hit["start"] + local_start, hit["start"] + local_end
            body = document["body"]
            if end > len(body) or body[start:end] != hit["quote"][local_start:local_end]:
                continue
            parent = hit["parent_quote"]
            parent_start = hit["parent_start"]
            context_left = max(0, start - context_chars, parent_start)
            context_right = min(len(body), end + context_chars, parent_start + len(parent))
            keyword_matches.append({
                "document_id": document["id"],
                "title": document["title"],
                "collection_id": document.get("collection_id"),
                "entry_ids": document.get("entry_ids", []),
                "version": hit["version"],
                "digest": hit["digest"],
                "citation_id": hit["citation_id"],
                "start": start,
                "end": end,
                "quote": body[start:end],
                "before": body[context_left:start],
                "after": body[end:context_right],
                "context": body[context_left:context_right],
                "match_type": "keyword",
                "source_url": _source_url(document["id"], hit["version"], start, end),
            })

    return {"exact_matches": exact_matches, "keyword_matches": keyword_matches}
