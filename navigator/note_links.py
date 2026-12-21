"""Read-only Markdown note links with Unicode source offsets and relative paths."""
from __future__ import annotations

import html
import posixpath
import re
from bisect import bisect_right
from urllib.parse import unquote, urlsplit

from knowledge_navigator_agent.reading_progress import split_paragraphs

from .chunking import code_blocks

_ALL_COLLECTIONS = object()
_ESCAPE = re.compile(r"\\([!\"#$%&'()*+,\-./:;<=>?@\[\\\]^_`{|}~])")
_DEFINITION = re.compile(r"(?m)^ {0,3}\[((?:\\.|[^\]\\\r\n])+)\]:[ \t]*")
_TITLE = re.compile(r'''(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|\((?:\\.|[^)\\])*\))''')
_ATX = re.compile(r"(?m)^ {0,3}#{1,6}(?:[ \t]+|$)([^\r\n]*)")
_SETEXT = re.compile(r"(?m)^ {0,3}(\S[^\r\n]*)\r?\n {0,3}(?:=+|-+)[ \t]*(?=\r?$)")


def normalize_source_path(value: str | None) -> str | None:
    """Normalize a vault-relative path, refusing absolute paths and traversal."""
    if (not isinstance(value, str) or not value or ":" in value
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        return None
    value = value.replace("\\", "/")
    if value.startswith("/"):
        return None
    normalized = posixpath.normpath(value)
    if normalized in {".", ".."} or normalized.startswith("../"):
        return None
    return normalized


def _escaped(text, position):
    cursor = position - 1
    while cursor >= 0 and text[cursor] == "\\":
        cursor -= 1
    return (position - cursor - 1) % 2 == 1


def _blank(characters, start, end):
    for position in range(start, end):
        if characters[position] not in "\r\n":
            characters[position] = " "


def _without_code(body, *, inline=True):
    characters = list(body)
    for start, end in code_blocks(body):
        _blank(characters, start, end)
    for match in re.finditer(r"(?m)^(?: {0,3}(?:`{3,}|~{3,})[^\r\n]*|(?: {4}|\t)[^\r\n]*)", body):
        _blank(characters, match.start(), match.end())
    for match in re.finditer(r"<!--[\s\S]*?(?:-->|\Z)", "".join(characters)):
        _blank(characters, match.start(), match.end())
    if inline:
        visible = "".join(characters)
        markers = [match for match in re.finditer(r"`+", visible) if not _escaped(visible, match.start())]
        cursor = 0
        while cursor < len(markers):
            opening = markers[cursor]
            closing = next((index for index in range(cursor + 1, len(markers))
                            if len(markers[index].group()) == len(opening.group())), None)
            if closing is None:
                cursor += 1
            else:
                _blank(characters, opening.start(), markers[closing].end())
                cursor = closing + 1
    return "".join(characters)


def _destination(text, start):
    if start < len(text) and text[start] == "<":
        cursor = start + 1
        while cursor < len(text) and text[cursor] not in "\r\n<":
            if text[cursor] == ">" and not _escaped(text, cursor):
                return text[start + 1:cursor], cursor + 1
            cursor += 1
        return None
    cursor, depth = start, 0
    while cursor < len(text):
        character = text[cursor]
        if character == "\\" and cursor + 1 < len(text):
            cursor += 2
            continue
        if character.isspace() or (character == ")" and not depth):
            break
        if character == "(":
            depth += 1
        elif character == ")":
            depth -= 1
        cursor += 1
    return (text[start:cursor], cursor) if not depth else None


def _reference_key(label):
    return " ".join(_ESCAPE.sub(r"\1", label).split()).casefold()


def _references(visible):
    references, spans = {}, []
    for match in _DEFINITION.finditer(visible):
        cursor = match.end()
        if cursor < len(visible) and visible[cursor] in "\r\n":
            cursor = re.match(r"\r?\n[ \t]*", visible[cursor:]).end() + cursor
        destination = _destination(visible, cursor)
        if destination is None or not destination[0]:
            continue
        href, end = destination
        line_end = visible.find("\n", end)
        line_end = len(visible) if line_end < 0 else line_end
        tail = visible[end:line_end].strip()
        if tail and not _TITLE.fullmatch(tail):
            continue
        references.setdefault(_reference_key(match.group(1)), href)
        spans.append((match.start(), line_end))
    return references, spans


def _bracket_end(text, start):
    cursor, depth = start + 1, 1
    while cursor < len(text):
        if text[cursor] == "\\":
            cursor += 2
            continue
        if text[cursor] == "[":
            depth += 1
        elif text[cursor] == "]":
            depth -= 1
            if not depth:
                return cursor
        cursor += 1
    return None


def _inline_destination(text, start):
    cursor = start + 1
    while cursor < len(text) and text[cursor].isspace():
        cursor += 1
    destination = _destination(text, cursor)
    if destination is None:
        return None
    href, cursor = destination
    whitespace_start = cursor
    while cursor < len(text) and text[cursor].isspace():
        cursor += 1
    if cursor > whitespace_start:
        title = _TITLE.match(text, cursor)
        if title:
            cursor = title.end()
            while cursor < len(text) and text[cursor].isspace():
                cursor += 1
    if cursor < len(text) and text[cursor] == ")":
        return href, cursor + 1
    return None


def _link_tokens(body):
    visible = _without_code(body)
    references, spans = _references(visible)
    characters = list(visible)
    for start, end in spans:
        _blank(characters, start, end)
    visible, cursor = "".join(characters), 0
    while cursor < len(visible):
        start = visible.find("[", cursor)
        if start < 0:
            break
        if _escaped(visible, start):
            cursor = start + 1
            continue
        closing = _bracket_end(visible, start)
        if closing is None:
            cursor = start + 1
            continue
        label, cursor = body[start + 1:closing], closing + 1
        destination = None
        if cursor < len(visible) and visible[cursor] == "(":
            destination = _inline_destination(visible, cursor)
        else:
            reference_start = cursor
            while reference_start < len(visible) and visible[reference_start] in " \t":
                reference_start += 1
            if reference_start < len(visible) and visible[reference_start] == "[":
                reference_end = _bracket_end(visible, reference_start)
                if reference_end is not None:
                    key = visible[reference_start + 1:reference_end] or label
                    href = references.get(_reference_key(key))
                    if href is not None:
                        destination = href, reference_end + 1
            elif _reference_key(label) in references:
                destination = references[_reference_key(label)], cursor
        if destination is not None:
            href, cursor = destination
            if not (start and visible[start - 1] == "!" and not _escaped(visible, start - 1)):
                yield start, cursor, label, href


def _relative_target(source_path, href):
    href = html.unescape(_ESCAPE.sub(r"\1", href))
    try:
        parts = urlsplit(href)
    except ValueError:
        return None
    if parts.scheme or parts.netloc:
        return None
    path = unquote(parts.path)
    if path.startswith(("/", "\\")) or ":" in path:
        return None
    if path and not path.casefold().endswith(".md"):
        return None
    target = normalize_source_path(posixpath.join(posixpath.dirname(source_path), path)) if path else source_path
    return (target, unquote(parts.fragment)) if target else None


def _paragraph_locations(body):
    locations, cursor = [], 0
    for paragraph in split_paragraphs(body):
        original = paragraph["original"]
        start = body.index(original, cursor)
        cursor = start + len(original)
        locations.append({"paragraph_id": paragraph["id"], "context": original,
                          "context_start": start, "context_end": cursor})
    return locations


def parse_note_links(source_path: str | None, body: str, documents: list[dict], *,
                     collection_id=_ALL_COLLECTIONS) -> list[dict]:
    """Resolve local links without file I/O; pass collection_id to isolate vaults.

    Each occurrence includes text, href, decoded fragment, target_source_path,
    target_document_id, target_title, resolved, status (resolved/missing/ambiguous),
    and exact start/end and paragraph context offsets in Python Unicode characters.
    Duplicate paths never select an arbitrary document. Without a collection_id,
    paths are matched across all supplied documents; explicit None scopes ungrouped
    documents. Missing source paths do not guess a working directory.
    """
    source_path = normalize_source_path(source_path)
    if source_path is None:
        return []
    by_path = {}
    for document in documents:
        if collection_id is not _ALL_COLLECTIONS and document.get("collection_id") != collection_id:
            continue
        path = normalize_source_path(document.get("source_path"))
        if path is not None and document.get("id"):
            by_path.setdefault(path, {})[document["id"]] = document
    paragraphs = _paragraph_locations(body)
    starts = [paragraph["context_start"] for paragraph in paragraphs]
    result = []
    for start, end, label, href in _link_tokens(body):
        destination = _relative_target(source_path, href)
        if destination is None:
            continue
        path, fragment = destination
        matches = list(by_path.get(path, {}).values())
        target = matches[0] if len(matches) == 1 else None
        status = "resolved" if target else "ambiguous" if matches else "missing"
        result.append({
            "text": html.unescape(_ESCAPE.sub(r"\1", label)), "href": href,
            "target_source_path": path, "fragment": fragment,
            "target_document_id": target["id"] if target else None,
            "target_title": target.get("title") if target else None,
            "target_candidates": [
                {"id": match["id"], "title": match.get("title"),
                 "collection_id": match.get("collection_id")}
                for match in matches
            ],
            "resolved": target is not None, "status": status, "start": start, "end": end,
            **paragraphs[bisect_right(starts, start) - 1],
        })
    return result


def _heading_text(value):
    value = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", value)
    value = re.sub(r"<[^>]*>", "", value)
    value = re.sub(r"`+|(?<!\w)[*_]+|[*_]+(?!\w)|~~", "", value)
    return html.unescape(_ESCAPE.sub(r"\1", value)).strip()


def find_heading(body: str, fragment: str) -> dict | None:
    """Locate ATX/Setext headings by a Unicode slug, including duplicate suffixes."""
    wanted = unquote(fragment.removeprefix("#"))
    visible = _without_code(body, inline=False)
    headings = [(match.start(), match.end(), re.sub(r"[ \t]+#+[ \t]*$", "", match.group(1)))
                for match in _ATX.finditer(visible)]
    headings.extend((match.start(), match.end(), match.group(1))
                    for match in _SETEXT.finditer(visible) if not _ATX.match(match.group(1)))
    paragraphs = _paragraph_locations(body)
    starts = [paragraph["context_start"] for paragraph in paragraphs]
    counts = {}
    for start, end, raw_title in sorted(headings):
        title = _heading_text(raw_title)
        base = re.sub(r"\s+", "-", re.sub(r"[^\w\s-]", "", title.lower()))
        count = counts.get(base, 0)
        counts[base] = count + 1
        slug = f"{base}-{count}" if count else base
        if wanted == slug or wanted.casefold() == title.casefold():
            return {"title": title, "fragment": slug, "start": start, "end": end,
                    **paragraphs[bisect_right(starts, start) - 1]}
    return None
