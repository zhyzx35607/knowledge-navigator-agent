"""Bounded UTF-8 file import. Uploaded filenames are labels, never disk paths."""
import base64
import binascii
import csv
import json
import re
from html.parser import HTMLParser
from io import BytesIO, StringIO
from zipfile import BadZipFile, ZipFile
from pathlib import PurePath

from pydantic import BaseModel, ConfigDict, Field

MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
MAX_REQUEST_BYTES = 3 * 1024 * 1024
MAX_SOURCE_PATH_LENGTH = 1024


def validate_source_path(source_path):
    if source_path is None:
        return None
    if (not isinstance(source_path, str) or not source_path or
            len(source_path) > MAX_SOURCE_PATH_LENGTH or
            any(part in {"", ".", ".."} for part in source_path.split("/")) or
            any(char in source_path for char in "\\:") or
            any(ord(char) < 32 or ord(char) == 127 for char in source_path)):
        raise ValueError("来源路径须为安全的知识库相对路径；整批未导入")
    return source_path


class ImportFile(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    filename: str = Field(min_length=1, max_length=120)
    content_base64: str = Field(max_length=350000)
    source_path: str | None = Field(default=None, max_length=MAX_SOURCE_PATH_LENGTH)


class ImportBatch(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    files: list[ImportFile] = Field(min_length=1, max_length=20)
    collection_id: str | None = Field(default=None, max_length=64)
    entry_ids: list[str] = Field(default_factory=list, max_length=20)


def decode_files(files):
    result, total = [], 0
    def consume(filename, data, source_path):
        nonlocal total
        total += len(data)
        if len(result) >= 20 or len(data) > MAX_FILE_BYTES or total > MAX_TOTAL_BYTES:
            raise ValueError("文件数或大小超出限制；整批未导入")
        body = parse_document(filename, data).strip()
        if not body or len(body) > 80000 or "\0" in body:
            raise ValueError("须为非空文本、最多 80000 字符且不含 NUL；整批未导入")
        result.append({"filename": filename, "body": body, "source_path": source_path})

    for item in files:
        if any(char in item.filename for char in '/\\:') or any(ord(char) < 32 for char in item.filename):
            raise ValueError("文件名包含路径或控制字符；整批未导入")
        source_path = validate_source_path(item.source_path if item.source_path is not None else item.filename)
        if source_path.rsplit("/", 1)[-1] != item.filename:
            raise ValueError("来源路径与文件名不一致；整批未导入")
        try:
            data = base64.b64decode(item.content_base64, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ValueError("文件编码无效；整批未导入") from exc
        if len(data) > MAX_FILE_BYTES:
            raise ValueError("单文件超出大小限制；整批未导入")
        if PurePath(item.filename).suffix.lower() != ".zip":
            consume(item.filename, data, source_path)
            continue
        try:
            with ZipFile(BytesIO(data)) as archive:
                members = [member for member in archive.infolist() if not member.is_dir()]
                if not members or len(members) + len(result) > 20:
                    raise ValueError("ZIP 文件数超出限制或为空")
                for member in members:
                    member_name = member.orig_filename
                    parts = member_name.split("/")
                    if (any(part in {"", ".", ".."} for part in parts) or
                            any(char in member_name for char in "\\:") or
                            any(ord(char) < 32 for char in member_name) or len(parts[-1]) > 120):
                        raise ValueError("ZIP 文件名不受支持")
                    member_path = validate_source_path(member_name)
                    if "/" in source_path:
                        member_path = validate_source_path(source_path.rsplit("/", 1)[0] + "/" + member_path)
                    if member.file_size > MAX_FILE_BYTES or total + member.file_size > MAX_TOTAL_BYTES:
                        raise ValueError("ZIP 展开大小超出限制")
                    with archive.open(member) as source:
                        consume(parts[-1], source.read(MAX_FILE_BYTES + 1), member_path)
        except (BadZipFile, RuntimeError, NotImplementedError, OSError) as exc:
            raise ValueError("ZIP 无法解析；整批未导入") from exc
    return result


class BodyHTML(HTMLParser):
    blocks = {"article", "main", "section", "div", "p", "li", "tr", "pre", "blockquote"}
    hidden = {"script", "style", "head", "nav", "footer", "template"}

    def __init__(self):
        super().__init__()
        self.parts = []
        self.ignored = []

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.ignored.append(tag)
        if not self.ignored:
            if tag in self.blocks:
                self.parts.append("\n\n")
            if tag in {"br", "td", "th"}:
                self.parts.append(" ")
            if re.fullmatch(r"h[1-6]", tag):
                self.parts.append("\n\n" + "#" * int(tag[1]) + " ")

    def handle_endtag(self, tag):
        if self.ignored:
            if self.ignored[-1] == tag:
                self.ignored.pop()
        elif tag in self.blocks or re.fullmatch(r"h[1-6]", tag):
            self.parts.append("\n\n")

    def handle_data(self, data):
        if not self.ignored:
            self.parts.append(data)


def parse_document(filename, data):
    suffix = PurePath(filename).suffix.lower()
    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise ValueError("PDF 导入需要安装 pypdf 可选依赖") from exc
        try:
            reader = PdfReader(BytesIO(data))
            if len(reader.pages) > 100:
                raise ValueError("PDF 页数超出限制")
            return "\n\n".join(f"## 第 {i} 页\n\n{text}" for i, page in enumerate(reader.pages, 1)
                               if (text := page.extract_text().strip()))
        except Exception as exc:
            raise ValueError("PDF 无法解析或超出页数限制") from exc
    if suffix not in {".txt", ".md", ".html", ".json", ".csv"}:
        raise ValueError(f"不支持的文件格式 {suffix}")
    try:
        body = data.decode("utf-8-sig")
        if suffix == ".html":
            parser = BodyHTML()
            parser.feed(body)
            parser.close()
            return "".join(parser.parts)
        if suffix == ".json":
            value = json.loads(body)
            rows = value if isinstance(value, list) else [value]
            return "\n\n".join("\n".join(f"{key}: {json.dumps(cell, ensure_ascii=False)}"
                                            for key, cell in row.items()) if isinstance(row, dict)
                                else json.dumps(row, ensure_ascii=False) for row in rows)
        if suffix == ".csv":
            rows = csv.reader(StringIO(body, newline=""), strict=True)
            headers = next(rows, [])
            result = []
            for row in rows:
                if len(row) != len(headers):
                    raise ValueError("CSV 行列数不一致")
                result.append("\n".join(f"{key}: {cell}" for key, cell in zip(headers, row)))
            return "\n\n".join(result)
        return body
    except (UnicodeError, csv.Error, RecursionError, json.JSONDecodeError) as exc:
        raise ValueError("文档无法解析；整批未导入") from exc
