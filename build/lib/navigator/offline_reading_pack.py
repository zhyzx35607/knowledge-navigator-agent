"""Build self-contained ZIP files for offline reading of saved documents."""
from __future__ import annotations

import base64
import binascii
import html
import json
import re
import zipfile
from importlib.resources import files
from io import BytesIO
from pathlib import PurePosixPath
from urllib.parse import urlsplit


_DATA_URI = re.compile(r"^data:([a-zA-Z0-9.+/-]+);base64,([a-zA-Z0-9+/=\r\n]+)$", re.DOTALL)
_INLINE = re.compile(r"(!?)\[([^\]]*)\]\(([^)]*)\)|`([^`]+)`|(\*\*|__)(.+?)\5|(\*|_)(.+?)\7")
_RESOURCE_EXTENSIONS = {
    "7z", "avi", "csv", "doc", "docx", "epub", "gif", "gz", "jpeg", "jpg", "m4a",
    "mkv", "mov", "mp3", "mp4", "odt", "ods", "odp", "pdf", "png", "ppt", "pptx",
    "rar", "rtf", "svg", "tar", "txt", "webp", "xls", "xlsx", "xml", "zip",
}
_SOURCE_LINK_LABELS = {"来源", "来源链接", "原文", "原文链接"}
_IMAGE_TYPES = {
    "image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/webp": "webp",
    "image/bmp": "bmp", "image/avif": "avif",
}
_ATTACHMENT_TYPES = {
    "text/csv": "csv", "text/plain": "txt", "application/pdf": "pdf",
    "application/zip": "zip", "application/x-zip-compressed": "zip",
    "application/rtf": "rtf", "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation": "pptx",
    "application/msword": "doc", "application/vnd.ms-excel": "xls",
    "application/vnd.ms-powerpoint": "ppt",
}


def _safe_http_url(value: object) -> str:
    if not isinstance(value, str):
        return ""
    parsed = _url_parts(value)
    if parsed is None or parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return ""
    return value.strip()


def _url_parts(value: str):
    try:
        return urlsplit(value.strip())
    except (AttributeError, ValueError):
        return None


def _data_resource(uri: str, *, image: bool, name: str, resource_index: int):
    """Return a packaged resource tuple for a valid, supported saved data URI."""
    match = _DATA_URI.fullmatch(uri.strip())
    if not match:
        return None
    mime_type, encoded = match.groups()
    mime_type = mime_type.lower()
    extension = _IMAGE_TYPES.get(mime_type) if image else _ATTACHMENT_TYPES.get(mime_type)
    if not extension:
        return None
    try:
        payload = base64.b64decode(re.sub(r"\s+", "", encoded), validate=True)
    except (binascii.Error, ValueError):
        return None
    if not payload:
        return None
    prefix = "resources" if image else "attachments"
    path = f"{prefix}/{resource_index}.{extension}"
    return path, payload, name or f"附件 {resource_index}.{extension}"


def _resource_url(value: str) -> bool:
    parsed = _url_parts(value)
    return parsed is not None and parsed.scheme.lower() in {"http", "https"}


def _is_resource_reference(value: str, *, image: bool) -> bool:
    if value.strip().lower().startswith("data:"):
        return True
    parsed = _url_parts(value)
    if parsed is None:
        return False
    suffix = PurePosixPath(parsed.path).suffix.lower().lstrip(".")
    if image:
        return suffix in {"avif", "bmp", "gif", "jpeg", "jpg", "png", "webp", "svg"}
    return suffix in _RESOURCE_EXTENSIONS


def _explicit_source_url(body: str) -> str:
    fence_character = ""
    fence_length = 0
    for line in body.splitlines():
        if fence_character:
            closing = re.match(r"^\s*(`+|~+)\s*$", line)
            if closing and closing.group(1)[0] == fence_character and len(closing.group(1)) >= fence_length:
                fence_character = ""
                fence_length = 0
            continue

        fence = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if fence:
            fence_character = fence.group(1)[0]
            fence_length = len(fence.group(1))
            continue

        visible_line = re.sub(r"`+[^`]*`+", "", line)
        for match in _INLINE.finditer(visible_line):
            marker, label, destination = match.group(1), match.group(2), match.group(3)
            if marker or destination is None or label.strip().lower() not in _SOURCE_LINK_LABELS:
                continue
            destination = destination.strip()
            if destination.startswith("<") and destination.endswith(">"):
                destination = destination[1:-1]
            destination = destination.split(None, 1)[0] if destination else ""
            source_url = _safe_http_url(destination)
            if source_url:
                return source_url
    return ""


def _render_inline(text: str, state: dict, depth: int = 0) -> str:
    if depth > 4:
        return html.escape(text)

    def replace(match: re.Match) -> str:
        marker, label, destination, inline_code, strong_marker, strong_text, emphasis_marker, emphasis_text = match.groups()
        if destination is not None:
            destination = destination.strip()
            if destination.startswith("<") and destination.endswith(">"):
                destination = destination[1:-1]
            destination = destination.split(None, 1)[0] if destination else ""
            is_image = bool(marker)
            if destination.lower().startswith("data:"):
                resource = _data_resource(destination, image=is_image, name=label, resource_index=state["resource_index"])
                if resource:
                    path, payload, resource_name = resource
                    state["resource_index"] += 1
                    state["files"][path] = payload
                    if is_image:
                        return f'<img src="{path}" alt="{html.escape(label, quote=True)}" loading="lazy">'
                    state["attachments"].append({"path": path, "name": resource_name})
                    return f'<a href="{path}" download>{html.escape(label or resource_name)}</a>'
                if is_image or _is_resource_reference(destination, image=False):
                    state["missing"].append(f"{label or '附件'}（正文中的已保存资源格式不受支持）")
                    return html.escape(label or "缺失资源")
            if is_image:
                if _resource_url(destination):
                    state["missing"].append(f"{label or '图片'}（未保存的远程资源：{destination}）")
                    safe_url = _safe_http_url(destination)
                    if safe_url:
                        return f'<a href="{html.escape(safe_url, quote=True)}" rel="noopener noreferrer">{html.escape(label or "缺失图片")}</a>'
                else:
                    state["missing"].append(f"{label or destination or '图片'}（本地资源未保存在应用中）")
                return html.escape(label or "缺失图片")
            if _is_resource_reference(destination, image=False):
                kind = "远程资源" if _resource_url(destination) else "本地资源"
                parsed = _url_parts(destination)
                resource_name = PurePosixPath(parsed.path).name if parsed is not None else ""
                state["missing"].append(f"{label or resource_name or '附件'}（{kind}未保存在应用中：{destination}）")
                safe_url = _safe_http_url(destination)
                if safe_url:
                    return f'<a href="{html.escape(safe_url, quote=True)}" rel="noopener noreferrer">{_render_inline(label or "缺失附件", state, depth + 1)}</a>'
                return html.escape(label or "缺失附件")
            if destination.startswith("#"):
                return f'<a href="{html.escape(destination, quote=True)}">{_render_inline(label, state, depth + 1)}</a>'
            parsed = _url_parts(destination)
            parsed_scheme = parsed.scheme.lower() if parsed is not None else ""
            if _safe_http_url(destination) or parsed_scheme == "mailto":
                return f'<a href="{html.escape(destination, quote=True)}" rel="noopener noreferrer">{_render_inline(label, state, depth + 1)}</a>'
            return html.escape(label or destination)
        if inline_code is not None:
            return f"<code>{html.escape(inline_code)}</code>"
        if strong_text is not None:
            return f"<strong>{_render_inline(strong_text, state, depth + 1)}</strong>"
        if emphasis_text is not None:
            return f"<em>{_render_inline(emphasis_text, state, depth + 1)}</em>"
        return html.escape(match.group(0))

    rendered: list[str] = []
    cursor = 0
    for match in _INLINE.finditer(text):
        rendered.append(html.escape(text[cursor:match.start()]))
        rendered.append(replace(match))
        cursor = match.end()
    rendered.append(html.escape(text[cursor:]))
    return "".join(rendered)


def _slug(value: str) -> str:
    value = re.sub(r"\s+", "-", value.strip().lower())
    value = re.sub(r"[^\w\-㐀-鿿]", "", value, flags=re.UNICODE)
    return value or "section"


def _render_markdown(body: str, document_index: int, state: dict) -> tuple[str, list[dict]]:
    lines = str(body or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    output: list[str] = []
    sections: list[dict] = []
    used_ids: set[str] = set()
    index = 0

    def inline(value: str) -> str:
        return _render_inline(value, state)

    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue
        fence = re.match(r"^\s*(`{3,}|~{3,})(.*)$", line)
        if fence:
            fence_token = fence.group(1)
            code_lines = []
            index += 1
            while index < len(lines) and not re.match(rf"^\s*{re.escape(fence_token[0])}{{{len(fence_token)},}}\s*$", lines[index]):
                code_lines.append(lines[index])
                index += 1
            index += index < len(lines)
            output.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
            continue

        heading = re.match(r"^\s{0,3}(#{1,6})\s+(.+?)\s*#*\s*$", line)
        if heading:
            level, title = len(heading.group(1)), heading.group(2)
            base_id = f"section-{document_index}-{len(sections) + 1}-{_slug(title)}"
            section_id = base_id
            suffix = 2
            while section_id in used_ids:
                section_id = f"{base_id}-{suffix}"
                suffix += 1
            used_ids.add(section_id)
            sections.append({"id": section_id, "level": level, "title": title})
            output.append(f'<h{level} id="{section_id}">{inline(title)}</h{level}>')
            index += 1
            continue

        if re.match(r"^\s{0,3}(?:[-*_]\s*){3,}$", line):
            output.append("<hr>")
            index += 1
            continue

        if line.lstrip().startswith(">"):
            quoted = []
            while index < len(lines) and lines[index].lstrip().startswith(">"):
                quoted.append(re.sub(r"^\s*>\s?", "", lines[index]))
                index += 1
            output.append(f"<blockquote><p>{'<br>'.join(inline(item) for item in quoted)}</p></blockquote>")
            continue

        list_match = re.match(r"^\s{0,3}([-+*]|\d+[.)])\s+(.+)$", line)
        if list_match:
            ordered = list_match.group(1)[0].isdigit()
            tag = "ol" if ordered else "ul"
            items = []
            while index < len(lines):
                item = re.match(r"^\s{0,3}([-+*]|\d+[.)])\s+(.+)$", lines[index])
                if not item or item.group(1)[0].isdigit() != ordered:
                    break
                items.append(f"<li>{inline(item.group(2))}</li>")
                index += 1
            output.append(f"<{tag}>{''.join(items)}</{tag}>")
            continue

        if "|" in line and index + 1 < len(lines) and re.match(r"^\s*\|?\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?\s*$", lines[index + 1]):
            headers = [cell.strip() for cell in line.strip().strip("|").split("|")]
            index += 2
            rows = []
            while index < len(lines) and "|" in lines[index] and lines[index].strip():
                cells = [cell.strip() for cell in lines[index].strip().strip("|").split("|")]
                rows.append(cells)
                index += 1
            head = "".join(f"<th>{inline(cell)}</th>" for cell in headers)
            body_rows = "".join("<tr>" + "".join(f"<td>{inline(cell)}</td>" for cell in row) + "</tr>" for row in rows)
            output.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body_rows}</tbody></table>")
            continue

        paragraph = [line.strip()]
        index += 1
        while index < len(lines) and lines[index].strip():
            if re.match(r"^\s{0,3}(#{1,6}\s|>|[-+*]\s|\d+[.)]\s|```|~~~)", lines[index]):
                break
            paragraph.append(lines[index].strip())
            index += 1
        output.append(f"<p>{'<br>'.join(inline(part) for part in paragraph)}</p>")

    return "\n".join(output), sections


def build_offline_reading_pack(documents: list[dict]) -> bytes:
    """Create a ZIP archive containing an offline reader and saved document data.

    The caller is responsible for selecting documents the current user may read.
    This function only packages content passed by the caller and never accesses
    a filesystem path from a document or makes network requests.
    """
    state = {"files": {}, "attachments": [], "missing": [], "resource_index": 0}
    prepared_documents = []
    for document_index, document in enumerate(documents):
        if not isinstance(document, dict):
            continue
        title = str(document.get("title") or "未命名资料")
        body_html, sections = _render_markdown(str(document.get("body") or ""), document_index, state)
        source_url = _safe_http_url(document.get("source_url")) or _explicit_source_url(str(document.get("body") or ""))
        prepared_documents.append({
            "id": str(document.get("id", document_index)),
            "title": title,
            "body_html": body_html,
            "sections": sections,
            "source_url": source_url,
            "imported_at": str(document.get("imported_at") or "未记录"),
            "attachments": list(state["attachments"]),
            "missing_resources": list(dict.fromkeys(state["missing"])),
        })
        state["attachments"].clear()
        state["missing"].clear()

    assets = files("knowledge_navigator_agent").joinpath("offline_reading_pack", "assets")
    template = assets.joinpath("reader.html").read_text(encoding="utf-8")
    archive = BytesIO()
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as package:
        package.writestr("index.html", template.replace(
            "__OFFLINE_PACK_DATA__",
            json.dumps({"documents": prepared_documents}, ensure_ascii=False)
            .replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
            .replace("\u2028", "\\u2028").replace("\u2029", "\\u2029"),
        ))
        package.writestr("assets/reader.css", assets.joinpath("reader.css").read_bytes())
        package.writestr("assets/reader.js", assets.joinpath("reader.js").read_bytes())
        for path, payload in state["files"].items():
            package.writestr(path, payload)
    return archive.getvalue()
