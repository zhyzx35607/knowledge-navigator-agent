"""SQLite-backed reading notes linked to exact passages in saved sources."""
from __future__ import annotations

import html
import re
import uuid
from datetime import datetime, UTC
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Response
from fastapi.responses import Response as RawResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator



class SourceChangedError(ValueError):
    """The reader submitted a selection from an older source version."""


class NoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=64)
    quote: str = Field(min_length=1, max_length=20000)
    note: str = Field(default="", max_length=8000)
    source_version: int | None = Field(default=None, ge=1)
    source_digest: str | None = Field(default=None, max_length=128)
    paragraph_id: str | None = Field(default=None, max_length=32)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)


class NoteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(default=None, max_length=8000)
    quote: str | None = Field(default=None, min_length=1, max_length=20000)

    @model_validator(mode="after")
    def require_an_update(self):
        if self.note is None and self.quote is None:
            raise ValueError("请填写旁注或摘录")
        return self


class ReadingNotes:
    """Persist excerpts and personal notes without guessing stale locations."""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS reading_notes (
                id TEXT PRIMARY KEY,
                document_id TEXT NOT NULL,
                source_title TEXT NOT NULL,
                quote TEXT NOT NULL,
                note TEXT NOT NULL DEFAULT '',
                paragraph_id TEXT,
                start INTEGER,
                end INTEGER,
                source_version INTEGER NOT NULL,
                source_digest TEXT NOT NULL,
                context_before TEXT NOT NULL DEFAULT '',
                context_after TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS reading_notes_source ON reading_notes(document_id,created_at)")

    def list(self, document_id: str | None = None, query: str | None = None) -> list[dict]:
        clauses, values = [], []
        if document_id:
            clauses.append("n.document_id=?")
            values.append(document_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.store.connection() as conn:
            rows = conn.execute(f"""SELECT n.*,COALESCE(d.title,n.source_title) AS document_title,d.body AS current_body,
                    d.version AS current_version,d.digest AS current_digest
                FROM reading_notes n LEFT JOIN documents d ON d.id=n.document_id{where}
                ORDER BY n.updated_at DESC,n.created_at DESC,n.id""", values).fetchall()
        needle = (query or "").strip().casefold()
        items = [self._item(dict(row)) for row in rows]
        if needle:
            items = [item for item in items if needle in "\n".join(
                (item["document_title"], item["quote"], item["note"])
            ).casefold()]
        return items

    def get(self, note_id: str) -> dict | None:
        with self.store.connection() as conn:
            row = conn.execute("""SELECT n.*,COALESCE(d.title,n.source_title) AS document_title,d.body AS current_body,
                    d.version AS current_version,d.digest AS current_digest
                FROM reading_notes n LEFT JOIN documents d ON d.id=n.document_id WHERE n.id=?""",
                               (note_id,)).fetchone()
        return self._item(dict(row)) if row else None

    def create(self, value: NoteCreate | dict) -> dict:
        data = value.model_dump() if isinstance(value, NoteCreate) else NoteCreate.model_validate(value).model_dump()
        source = self.store.get(data["document_id"])
        if source is None:
            raise LookupError("来源资料不存在")
        if ((data["source_version"] is not None and data["source_version"] != source["version"])
                or (data["source_digest"] and data["source_digest"] != source["digest"])):
            raise SourceChangedError("原文已更新，请重新打开资料后再摘录")

        body = source["body"]
        excerpt = data["quote"]
        paragraph_id, start, end = self._anchor(
            body, excerpt, data["paragraph_id"], data["start"], data["end"]
        )
        before = body[max(0, start - 100):start] if start is not None else ""
        after = body[end:end + 100] if end is not None else ""
        now, note_id = self._now(), uuid.uuid4().hex
        with self.store.connection() as conn:
            conn.execute("""INSERT INTO reading_notes
                (id,document_id,source_title,quote,note,paragraph_id,start,end,source_version,source_digest,
                 context_before,context_after,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                note_id, data["document_id"], source["title"], excerpt, data["note"].strip(), paragraph_id,
                start, end, source["version"], source["digest"], before, after, now, now,
            ))
        return self.get(note_id)

    def update(self, note_id: str, note: str | None = None, quote: str | None = None) -> dict | None:
        now = self._now()
        if quote is None:
            with self.store.connection() as conn:
                updated = conn.execute("UPDATE reading_notes SET note=?,updated_at=? WHERE id=?",
                                       (str(note).strip(), now, note_id)).rowcount
            return self.get(note_id) if updated else None

        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("""SELECT n.*,d.body AS current_body,d.title AS current_title,
                    d.version AS current_version,d.digest AS current_digest
                FROM reading_notes n LEFT JOIN documents d ON d.id=n.document_id WHERE n.id=?""",
                               (note_id,)).fetchone()
            if row is None:
                return None
            row = dict(row)
            if row["current_body"] is None:
                raise LookupError("来源资料不存在")

            body = row["current_body"]
            if quote == row["quote"]:
                location = self._resolve_location(row)
                if not location["location_valid"]:
                    raise SourceChangedError("原文位置已失效，请修改摘录并核对当前原文后保存")
                paragraph_id = location["paragraph_id"]
                start, end = location["start"], location["end"]
            else:
                paragraph_id, start, end = self._anchor(body, quote, None, None, None)

            before = body[max(0, start - 100):start] if start is not None else ""
            after = body[end:end + 100] if end is not None else ""
            fields = ["quote=?", "paragraph_id=?", "start=?", "end=?", "source_title=?",
                      "source_version=?", "source_digest=?", "context_before=?", "context_after=?",
                      "updated_at=?"]
            values = [quote, paragraph_id, start, end, row["current_title"], row["current_version"],
                      row["current_digest"], before, after, now]
            if note is not None:
                fields.append("note=?")
                values.append(str(note).strip())
            values.append(note_id)
            conn.execute(f"UPDATE reading_notes SET {','.join(fields)} WHERE id=?", values)
        return self.get(note_id)

    def delete(self, note_id: str) -> bool:
        with self.store.connection() as conn:
            return conn.execute("DELETE FROM reading_notes WHERE id=?", (note_id,)).rowcount > 0

    def export_markdown(self, document_id: str | None = None, query: str | None = None) -> str:
        items = self.list(document_id, query)
        lines = ["# 项目读书笔记", ""]
        if not items:
            lines.extend(["暂无读书笔记。", ""])
            return "\n".join(lines)
        for item in items:
            title = self._inline(item["document_title"])
            lines.extend([f"## {title}", "", "### 原文摘录", ""])
            lines.extend(self._blockquote(item["quote"]))
            lines.extend(["", "### 我的旁注", "", item["note"] or "（未添加旁注）", ""])
            location = (f"第 {item['paragraph_id'][1:]} 段" if item["paragraph_id"] else "位置未记录")
            if item["start"] is not None:
                location += f"，原文字符 {item['start']}–{item['end']}"
            if not item["location_valid"]:
                location = "原文位置已变化，摘录仍保留"
            lines.extend([
                (f"出处：[打开《{title}》]({item['reader_url']}) · {location} · "
                 f"原文版本 {item['source_version']}"),
                "",
            ])
        return "\n".join(lines)

    def _item(self, row: dict) -> dict:
        location = self._resolve_location(row)
        document_id = row["document_id"]
        source_url = "/?" + urlencode({"document_id": document_id})
        params = {"document_id": document_id, "read": "1"}
        if location["location_valid"]:
            # When a unique excerpt has been found in an updated source, link to
            # that current version. Otherwise retain the exact saved version.
            version = row["current_version"] if location["location_updated"] else row["source_version"]
            params["version"] = str(version)
            if location["paragraph_id"]:
                params["paragraph_id"] = location["paragraph_id"]
            if location["start"] is not None:
                params["start"] = str(location["start"])
                params["end"] = str(location["end"])
        else:
            # Open the reader with an explicit invalid-location state. Never
            # include the old offsets, which could now point at unrelated text.
            params["location_valid"] = "0"
        reader_url = "/?" + urlencode(params)
        return {
            "id": row["id"],
            "document_id": document_id,
            "document_title": row["document_title"],
            "title": row["document_title"],
            "quote": row["quote"],
            "note": row["note"],
            "paragraph_id": location["paragraph_id"],
            "start": location["start"],
            "end": location["end"],
            "source_version": row["source_version"],
            "source_digest": row["source_digest"],
            "source_url": source_url,
            "reader_url": reader_url,
            "location_valid": location["location_valid"],
            "location_updated": location["location_updated"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @classmethod
    def _resolve_location(cls, row: dict) -> dict:
        body = row["current_body"] or ""
        if row["current_digest"] == row["source_digest"]:
            return {
                "location_valid": True,
                "location_updated": False,
                "paragraph_id": row["paragraph_id"],
                "start": row["start"],
                "end": row["end"],
            }

        # Rendered Markdown selections can be verified against a paragraph but
        # have no source-character offset. Without saved surrounding text there
        # is no safe way to tell whether a later occurrence is the same passage.
        if row["start"] is None and not row["context_before"] and not row["context_after"]:
            return {"location_valid": False, "location_updated": False,
                    "paragraph_id": None, "start": None, "end": None}

        # The stored offset is only trusted if it still points to the exact excerpt.
        if (row["start"] is not None and row["end"] is not None
                and body[row["start"]:row["end"]] == row["quote"]
                and cls._context_matches(body, row["start"], row)):
            paragraph_id = cls._paragraph_at(body, row["start"])
            return {"location_valid": True, "location_updated": True,
                    "paragraph_id": paragraph_id, "start": row["start"], "end": row["end"]}

        matches = cls._occurrences(body, row["quote"])
        if len(matches) == 1:
            start = matches[0]
            if cls._context_matches(body, start, row):
                end = start + len(row["quote"])
                return {"location_valid": True, "location_updated": True,
                        "paragraph_id": cls._paragraph_at(body, start), "start": start, "end": end}
        if len(matches) > 1:
            contextual = [start for start in matches if cls._context_matches(body, start, row)]
            if len(contextual) == 1:
                start = contextual[0]
                end = start + len(row["quote"])
                return {"location_valid": True, "location_updated": True,
                        "paragraph_id": cls._paragraph_at(body, start), "start": start, "end": end}
        return {"location_valid": False, "location_updated": False,
                "paragraph_id": None, "start": None, "end": None}

    @staticmethod
    def _anchor(body: str, excerpt: str, paragraph_id: str | None,
                start: int | None, end: int | None) -> tuple[str | None, int | None, int | None]:
        paragraphs = ReadingNotes._paragraph_spans(body)
        by_id = {item["id"]: item for item in paragraphs}
        if paragraph_id and paragraph_id not in by_id:
            raise SourceChangedError("所选段落已变化，请重新打开资料后再摘录")
        if start is not None or end is not None:
            if start is None or end is None or end < start or end > len(body):
                raise ValueError("摘录位置无效")
            if body[start:end] == excerpt:
                actual_paragraph = ReadingNotes._paragraph_at(body, start)
                if paragraph_id and paragraph_id != actual_paragraph:
                    raise SourceChangedError("所选段落与原文位置不一致，请重新选择原文")
                return actual_paragraph, start, end
            if paragraph_id:
                paragraph = by_id[paragraph_id]
                paragraph_text = body[paragraph["start"]:paragraph["end"]]
                visible_excerpt = ReadingNotes._visible_text(excerpt)
                if (excerpt in paragraph_text or
                        (visible_excerpt and visible_excerpt in ReadingNotes._visible_text(paragraph_text))):
                    # Rendered Markdown may omit formatting characters. Preserve only the
                    # verified paragraph anchor when the rendered excerpt has no source offset.
                    return paragraph_id, None, None
            raise ValueError("无法核对摘录原文位置，请在段落中重新选择")
        if paragraph_id:
            paragraph = by_id[paragraph_id]
            paragraph_text = body[paragraph["start"]:paragraph["end"]]
            found = body.find(excerpt, paragraph["start"], paragraph["end"])
            if found >= 0:
                next_found = body.find(excerpt, found + 1, paragraph["end"])
                if next_found < 0:
                    return paragraph_id, found, found + len(excerpt)
            visible_excerpt = ReadingNotes._visible_text(excerpt)
            if visible_excerpt and visible_excerpt in ReadingNotes._visible_text(paragraph_text):
                return paragraph_id, None, None
            raise ValueError("无法核对摘录原文位置，请在段落中重新选择")
        matches = ReadingNotes._occurrences(body, excerpt)
        if len(matches) == 1:
            found = matches[0]
            return ReadingNotes._paragraph_at(body, found), found, found + len(excerpt)
        raise ValueError("请选择一段有明确位置的原文后再保存")

    @staticmethod
    def _visible_text(value: str) -> str:
        text = html.unescape(value)
        text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
        text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
        text = re.sub(r"<(https?://[^>]+|mailto:[^>]+)>", r"\1", text)
        text = re.sub(r"<[^>]+>", "", text)
        text = re.sub(r"(?m)^\s{0,3}(?:#{1,6}\s+|>\s?|[-+*]\s+|\d+[.)]\s+)", "", text)
        text = re.sub(r"(?<!\\)(\*\*|__|~~|`+)(?=\S)(.+?)(?<=\S)\1", r"\2", text)
        text = re.sub(r"(?<!\\)(?<!\*)\*(?!\*)(?=\S)(.+?)(?<=\S)\*(?!\*)", r"\1", text)
        text = re.sub(r"(?<!\\)(?<!\w)_(?!\s)(.+?)(?<!\s)_(?!\w)", r"\1", text)
        text = re.sub(r"\\([\\`*_{}\[\]()#+.!>~-])", r"\1", text)
        return " ".join(text.split())

    @staticmethod
    def _paragraph_spans(body: str) -> list[dict]:
        import re

        result, cursor = [], 0
        parts = re.split(r"(\r?\n(?:[ \t]*\r?\n)+)", body)
        for index in range(0, len(parts), 2):
            part = parts[index]
            start = cursor
            end = start + len(part)
            cursor = end
            if part.strip():
                result.append({"id": f"p{len(result) + 1:04d}", "start": start, "end": end})
            if index + 1 < len(parts):
                cursor += len(parts[index + 1])
        return result

    @classmethod
    def _paragraph_at(cls, body: str, offset: int) -> str | None:
        return next((item["id"] for item in cls._paragraph_spans(body)
                     if item["start"] <= offset <= item["end"]), None)

    @staticmethod
    def _occurrences(body: str, excerpt: str) -> list[int]:
        if not excerpt:
            return []
        positions, cursor = [], 0
        while True:
            found = body.find(excerpt, cursor)
            if found < 0:
                return positions
            positions.append(found)
            cursor = found + 1

    @staticmethod
    def _context_matches(body: str, start: int, row: dict) -> bool:
        before = row["context_before"]
        after = row["context_after"]
        quote_end = start + len(row["quote"])
        return ((not before or body[max(0, start - len(before)):start] == before)
                and (not after or body[quote_end:quote_end + len(after)] == after))

    @staticmethod
    def _blockquote(value: str) -> list[str]:
        return ["> " + line for line in value.splitlines() or [""]]

    @staticmethod
    def _inline(value: str) -> str:
        return str(value).replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()


def create_router(notes: ReadingNotes) -> APIRouter:
    router = APIRouter(prefix="/api/reading-notes", tags=["reading notes"])

    @router.get("")
    def list_notes(document_id: str | None = Query(default=None, max_length=64),
                   q: str | None = Query(default=None, max_length=200)):
        return notes.list(document_id, q)

    @router.post("", status_code=201)
    def create_note(value: NoteCreate):
        try:
            return notes.create(value)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except SourceChangedError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/export.md")
    def export_notes(document_id: str | None = Query(default=None, max_length=64),
                     q: str | None = Query(default=None, max_length=200)):
        markdown = notes.export_markdown(document_id, q)
        return RawResponse(markdown, media_type="text/markdown; charset=utf-8",
                           headers={"Content-Disposition": "attachment; filename=reading-notes.md"})

    @router.get("/{note_id}")
    def get_note(note_id: str):
        item = notes.get(note_id)
        if item is None:
            raise HTTPException(404, "读书笔记不存在")
        return item

    @router.patch("/{note_id}")
    def update_note(note_id: str, value: NoteUpdate):
        try:
            item = notes.update(note_id, note=value.note, quote=value.quote)
        except (LookupError, SourceChangedError, ValueError) as exc:
            raise HTTPException(400, str(exc)) from exc
        if item is None:
            raise HTTPException(404, "读书笔记不存在")
        return item

    @router.delete("/{note_id}", status_code=204)
    def delete_note(note_id: str):
        if not notes.delete(note_id):
            raise HTTPException(404, "读书笔记不存在")
        return Response(status_code=204)

    return router
