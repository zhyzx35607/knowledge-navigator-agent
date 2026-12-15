"""可编辑的主题学习摘要，来源关联到已有阅读笔记。"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator


class SummaryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=160)
    note_ids: list[str] = Field(min_length=1, max_length=100)


class SummaryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, min_length=1, max_length=160)
    body: str | None = Field(default=None, max_length=30000)

    @model_validator(mode="after")
    def require_an_update(self):
        if self.title is None and self.body is None:
            raise ValueError("请修改摘要标题或正文")
        return self


class ReadingSummaries:
    def __init__(self, store, notes):
        self.store = store
        self.notes = notes

    def initialize(self):
        with self.store.connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS reading_summaries (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                body TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE TABLE IF NOT EXISTS reading_summary_notes (
                summary_id TEXT NOT NULL,
                position INTEGER NOT NULL,
                note_id TEXT NOT NULL,
                snapshot TEXT NOT NULL,
                PRIMARY KEY(summary_id, position)
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS reading_summary_notes_note ON reading_summary_notes(note_id)")

    def list(self) -> list[dict]:
        with self.store.connection() as conn:
            rows = conn.execute("""SELECT s.*,COUNT(n.note_id) AS source_count
                FROM reading_summaries s LEFT JOIN reading_summary_notes n ON n.summary_id=s.id
                GROUP BY s.id ORDER BY s.updated_at DESC,s.id""").fetchall()
        return [self._summary(dict(row)) for row in rows]

    def get(self, summary_id: str) -> dict | None:
        with self.store.connection() as conn:
            row = conn.execute("SELECT * FROM reading_summaries WHERE id=?", (summary_id,)).fetchone()
            if row is None:
                return None
            sources = conn.execute("""SELECT note_id,snapshot FROM reading_summary_notes
                WHERE summary_id=? ORDER BY position""", (summary_id,)).fetchall()
        result = self._summary(dict(row))
        result["sources"] = [self._source(source["note_id"], json.loads(source["snapshot"])) for source in sources]
        result["source_count"] = len(result["sources"])
        return result

    def create(self, value: SummaryCreate | dict) -> dict:
        data = value.model_dump() if isinstance(value, SummaryCreate) else SummaryCreate.model_validate(value).model_dump()
        title = " ".join(data["title"].split())
        if not title:
            raise ValueError("主题名称不可为空白")
        note_ids = list(dict.fromkeys(data["note_ids"]))
        if not note_ids:
            raise ValueError("请至少选择一条阅读笔记")
        notes = [self.notes.get(note_id) for note_id in note_ids]
        if any(note is None for note in notes):
            raise LookupError("所选阅读笔记已不存在，请刷新后重试")
        body = "\n\n".join(
            f"{(note['note'] or note['quote']).strip()} [{index}]"
            for index, note in enumerate(notes, 1)
        )
        now, summary_id = self._now(), uuid.uuid4().hex
        with self.store.connection() as conn:
            conn.execute("INSERT INTO reading_summaries(id,title,body,created_at,updated_at) VALUES(?,?,?,?,?)",
                         (summary_id, title, body, now, now))
            for index, (note_id, note) in enumerate(zip(note_ids, notes)):
                snapshot = {key: note[key] for key in (
                    "document_id", "document_title", "quote", "note", "source_version", "paragraph_id", "start", "end",
                )}
                conn.execute("""INSERT INTO reading_summary_notes(summary_id,position,note_id,snapshot)
                    VALUES(?,?,?,?)""", (summary_id, index, note_id, json.dumps(snapshot, ensure_ascii=False)))
        return self.get(summary_id)

    def update(self, summary_id: str, title: str | None = None, body: str | None = None) -> dict | None:
        fields, values = [], []
        if title is not None:
            title = " ".join(title.split())
            if not title:
                raise ValueError("主题名称不可为空白")
            fields.append("title=?")
            values.append(title)
        if body is not None:
            fields.append("body=?")
            values.append(body)
        fields.append("updated_at=?")
        values.append(self._now())
        values.append(summary_id)
        with self.store.connection() as conn:
            changed = conn.execute(f"UPDATE reading_summaries SET {','.join(fields)} WHERE id=?", values).rowcount
        return self.get(summary_id) if changed else None

    def delete(self, summary_id: str) -> bool:
        with self.store.connection() as conn:
            conn.execute("DELETE FROM reading_summary_notes WHERE summary_id=?", (summary_id,))
            return conn.execute("DELETE FROM reading_summaries WHERE id=?", (summary_id,)).rowcount > 0

    def export_markdown(self, summary_id: str) -> str | None:
        item = self.get(summary_id)
        if item is None:
            return None
        lines = [f"# {self._inline(item['title'])}", "", item["body"] or "（摘要正文为空）", "", "## 来源笔记", ""]
        for index, source in enumerate(item["sources"], 1):
            title = self._inline(source["document_title"])
            lines.extend([
                f"### [{index}] {title}", "", f"> {source['quote'].replace(chr(10), chr(10) + '> ')}", "",
            ])
            if source["note"]:
                lines.extend([source["note"], ""])
            lines.extend([f"出处：[打开《{title}》]({source['reader_url']})", ""])
        return "\n".join(lines)

    def _source(self, note_id: str, snapshot: dict) -> dict:
        current = self.notes.get(note_id)
        source_url = "/?" + urlencode({"document_id": snapshot["document_id"]})
        if current and current["quote"] == snapshot["quote"]:
            # Keep the cited passage and annotation stable with the summary,
            # while using a freshly verified reader location when it still
            # points to that same passage.
            return {
                "note_id": note_id,
                **snapshot,
                "title": snapshot["document_title"],
                "source_url": current["source_url"],
                "reader_url": current["reader_url"],
                "location_valid": current["location_valid"],
                "location_updated": current["location_updated"],
            }
        if current:
            # The note's excerpt changed after this summary was created. Keep
            # the original citation and return only to the source document;
            # its old offset can no longer be trusted.
            return {
                "note_id": note_id,
                **snapshot,
                "title": snapshot["document_title"],
                "source_url": current["source_url"],
                "reader_url": current["source_url"],
                "location_valid": False,
                "location_updated": False,
            }
        # If a note was removed, preserve the citation and return to its source
        # without reusing a passage offset that can no longer be verified.
        return {
            "note_id": note_id,
            **snapshot,
            "title": snapshot["document_title"],
            "reader_url": source_url,
            "source_url": source_url,
            "location_valid": False,
            "location_updated": False,
        }

    @staticmethod
    def _summary(row: dict) -> dict:
        return {key: row[key] for key in ("id", "title", "body", "created_at", "updated_at", "source_count") if key in row}

    @staticmethod
    def _inline(value: str) -> str:
        value = " ".join(str(value).split())
        return value.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()


def create_router(summaries: ReadingSummaries) -> APIRouter:
    router = APIRouter(prefix="/api/reading-summaries", tags=["reading summaries"])

    @router.get("")
    def list_summaries():
        return summaries.list()

    @router.post("", status_code=201)
    def create_summary(value: SummaryCreate):
        try:
            return summaries.create(value)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/{summary_id}/export.md")
    def export_summary(summary_id: str):
        markdown = summaries.export_markdown(summary_id)
        if markdown is None:
            raise HTTPException(404, "学习摘要不存在")
        return Response(markdown, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=learning-summary.md"})

    @router.get("/{summary_id}")
    def get_summary(summary_id: str):
        item = summaries.get(summary_id)
        if item is None:
            raise HTTPException(404, "学习摘要不存在")
        return item

    @router.patch("/{summary_id}")
    def update_summary(summary_id: str, value: SummaryUpdate):
        try:
            item = summaries.update(summary_id, title=value.title, body=value.body)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if item is None:
            raise HTTPException(404, "学习摘要不存在")
        return item

    @router.delete("/{summary_id}", status_code=204)
    def delete_summary(summary_id: str):
        if not summaries.delete(summary_id):
            raise HTTPException(404, "学习摘要不存在")
        return Response(status_code=204)

    return router
