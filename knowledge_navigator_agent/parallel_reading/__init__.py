"""SQLite-backed notes that compare anchored passages from two saved sources."""
from __future__ import annotations

import hashlib
import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from knowledge_navigator_agent.reading_notes.notes import ReadingNotes, SourceChangedError


class SourceExcerpt(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=64)
    quote: str = Field(min_length=1, max_length=20000)
    paragraph_id: str | None = Field(default=None, max_length=32)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    source_version: int | None = Field(default=None, ge=1)
    source_digest: str | None = Field(default=None, max_length=128)


class ParallelNoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left: SourceExcerpt
    right: SourceExcerpt
    similarities: str = Field(default="", max_length=8000)
    differences: str = Field(default="", max_length=8000)
    judgment: str = Field(default="", max_length=8000)


class ParallelNoteUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    similarities: str | None = Field(default=None, max_length=8000)
    differences: str | None = Field(default=None, max_length=8000)
    judgment: str | None = Field(default=None, max_length=8000)
    left_quote: str | None = Field(default=None, min_length=1, max_length=20000)
    right_quote: str | None = Field(default=None, min_length=1, max_length=20000)


class ReadingPositionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    left_document_id: str = Field(min_length=1, max_length=64)
    right_document_id: str = Field(min_length=1, max_length=64)
    side: str = Field(pattern="^(left|right)$")
    paragraph_id: str | None = Field(default=None, max_length=32)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)


class ParallelReading:
    """Persist a two-source comparison and independently anchored reader positions."""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS parallel_reading_notes (
                id TEXT PRIMARY KEY,
                left_document_id TEXT NOT NULL,
                left_source_title TEXT NOT NULL,
                left_quote TEXT NOT NULL,
                left_paragraph_id TEXT,
                left_start INTEGER,
                left_end INTEGER,
                left_source_version INTEGER NOT NULL,
                left_source_digest TEXT NOT NULL,
                left_context_before TEXT NOT NULL DEFAULT '',
                left_context_after TEXT NOT NULL DEFAULT '',
                right_document_id TEXT NOT NULL,
                right_source_title TEXT NOT NULL,
                right_quote TEXT NOT NULL,
                right_paragraph_id TEXT,
                right_start INTEGER,
                right_end INTEGER,
                right_source_version INTEGER NOT NULL,
                right_source_digest TEXT NOT NULL,
                right_context_before TEXT NOT NULL DEFAULT '',
                right_context_after TEXT NOT NULL DEFAULT '',
                similarities TEXT NOT NULL DEFAULT '',
                differences TEXT NOT NULL DEFAULT '',
                judgment TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            conn.execute("""CREATE INDEX IF NOT EXISTS parallel_reading_notes_updated
                ON parallel_reading_notes(updated_at DESC, created_at DESC)""")
            conn.execute("""CREATE TABLE IF NOT EXISTS parallel_reading_positions (
                pair_key TEXT NOT NULL,
                side TEXT NOT NULL CHECK(side IN ('left','right')),
                document_id TEXT NOT NULL,
                paragraph_id TEXT,
                start INTEGER,
                end INTEGER,
                source_digest TEXT NOT NULL,
                source_version INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(pair_key, side)
            )""")

    def create(self, value: ParallelNoteCreate | dict) -> dict:
        data = (value if isinstance(value, ParallelNoteCreate)
                else ParallelNoteCreate.model_validate(value)).model_dump()
        if data["left"]["document_id"] == data["right"]["document_id"]:
            raise ValueError("请选择两份不同的资料")

        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            sources = {}
            for side in ("left", "right"):
                excerpt = data[side]
                row = conn.execute("SELECT * FROM documents WHERE id=?", (excerpt["document_id"],)).fetchone()
                if row is None:
                    raise LookupError("来源资料不存在")
                source = self.store._document(row)
                self._check_version(excerpt, source)
                paragraph_id, start, end = ReadingNotes._anchor(
                    source["body"], excerpt["quote"], excerpt["paragraph_id"], excerpt["start"], excerpt["end"]
                )
                sources[side] = {
                    **source,
                    "quote": excerpt["quote"],
                    "paragraph_id": paragraph_id,
                    "start": start,
                    "end": end,
                    "context_before": source["body"][max(0, start - 100):start] if start is not None else "",
                    "context_after": source["body"][end:end + 100] if end is not None else "",
                }

            note_id = uuid.uuid4().hex
            now = self._now()
            left, right = sources["left"], sources["right"]
            conn.execute("""INSERT INTO parallel_reading_notes (
                id,left_document_id,left_source_title,left_quote,left_paragraph_id,left_start,left_end,
                left_source_version,left_source_digest,left_context_before,left_context_after,
                right_document_id,right_source_title,right_quote,right_paragraph_id,right_start,right_end,
                right_source_version,right_source_digest,right_context_before,right_context_after,
                similarities,differences,judgment,created_at,updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                note_id,
                left["id"], left["title"], left["quote"], left["paragraph_id"], left["start"], left["end"],
                left["version"], left["digest"], left["context_before"], left["context_after"],
                right["id"], right["title"], right["quote"], right["paragraph_id"], right["start"], right["end"],
                right["version"], right["digest"], right["context_before"], right["context_after"],
                data["similarities"].strip(), data["differences"].strip(), data["judgment"].strip(), now, now,
            ))
        return self.get(note_id)

    def list(self, query: str | None = None) -> list[dict]:
        with self.store.connection() as conn:
            rows = conn.execute(self._select() + " ORDER BY n.updated_at DESC,n.created_at DESC,n.id").fetchall()
        items = [self._item(dict(row)) for row in rows]
        needle = (query or "").strip().casefold()
        if needle:
            items = [item for item in items if needle in "\n".join((
                item["left"]["title"], item["left"]["quote"],
                item["right"]["title"], item["right"]["quote"],
                item["similarities"], item["differences"], item["judgment"],
            )).casefold()]
        return items

    def get(self, note_id: str) -> dict | None:
        with self.store.connection() as conn:
            row = conn.execute(self._select() + " WHERE n.id=?", (note_id,)).fetchone()
        return self._item(dict(row)) if row else None

    def update(self, note_id: str, *, similarities: str | None = None,
               differences: str | None = None, judgment: str | None = None,
               left_quote: str | None = None, right_quote: str | None = None) -> dict | None:
        values = {"similarities": similarities, "differences": differences, "judgment": judgment}
        values = {key: value.strip() for key, value in values.items() if value is not None}
        for key, value in (("left_quote", left_quote), ("right_quote", right_quote)):
            if value is not None:
                excerpt = value.strip()
                if not excerpt or len(excerpt) > 20000:
                    raise ValueError("摘录不能为空且不能超过 20000 个字符")
                values[key] = excerpt
        if not values:
            raise ValueError("请填写要更新的对照内容")
        if any(len(value) > 8000 for key, value in values.items()
               if key in {"similarities", "differences", "judgment"}):
            raise ValueError("对照内容不能超过 8000 个字符")

        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM parallel_reading_notes WHERE id=?", (note_id,)).fetchone()
            if row is None:
                return None
            row = dict(row)
            for side in ("left", "right"):
                quote = values.get(f"{side}_quote")
                if quote is None:
                    continue
                source = conn.execute("SELECT * FROM documents WHERE id=?", (row[f"{side}_document_id"],)).fetchone()
                if source is None:
                    raise LookupError("来源资料不存在")
                source = self.store._document(source)
                paragraph_id, start, end = ReadingNotes._anchor(source["body"], quote, None, None, None)
                values.update({
                    f"{side}_quote": quote,
                    f"{side}_paragraph_id": paragraph_id,
                    f"{side}_start": start,
                    f"{side}_end": end,
                    f"{side}_source_title": source["title"],
                    f"{side}_source_version": source["version"],
                    f"{side}_source_digest": source["digest"],
                    f"{side}_context_before": source["body"][max(0, start - 100):start] if start is not None else "",
                    f"{side}_context_after": source["body"][end:end + 100] if end is not None else "",
                })
            values["updated_at"] = self._now()
            fields = ",".join(f"{field}=?" for field in values)
            conn.execute(f"UPDATE parallel_reading_notes SET {fields} WHERE id=?",
                         (*values.values(), note_id))
        return self.get(note_id)

    def delete(self, note_id: str) -> bool:
        with self.store.connection() as conn:
            return conn.execute("DELETE FROM parallel_reading_notes WHERE id=?", (note_id,)).rowcount > 0

    def save_position(self, left_document_id: str, right_document_id: str, side: str,
                      paragraph_id: str | None = None, start: int | None = None,
                      end: int | None = None) -> dict:
        if side not in {"left", "right"}:
            raise ValueError("阅读栏必须是 left 或 right")
        if end is not None and start is None:
            raise ValueError("结束位置需要与起始位置同时提供")
        if start is not None and (end is None or start < 0 or end < start):
            raise ValueError("阅读位置无效")
        document_id = left_document_id if side == "left" else right_document_id
        source = self.store.get(document_id)
        if source is None:
            raise LookupError("来源资料不存在")
        if start is not None and end > len(source["body"]):
            raise ValueError("阅读位置超出原文范围")
        pair_key = self._pair_key(left_document_id, right_document_id)
        now = self._now()
        with self.store.connection() as conn:
            conn.execute("""INSERT INTO parallel_reading_positions
                (pair_key,side,document_id,paragraph_id,start,end,source_digest,source_version,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                ON CONFLICT(pair_key,side) DO UPDATE SET document_id=excluded.document_id,
                    paragraph_id=excluded.paragraph_id,start=excluded.start,end=excluded.end,
                    source_digest=excluded.source_digest,source_version=excluded.source_version,
                    updated_at=excluded.updated_at""", (
                pair_key, side, document_id, paragraph_id, start, end, source["digest"], source["version"], now,
            ))
        return {"side": side, "document_id": document_id, "paragraph_id": paragraph_id,
                "start": start, "end": end, "source_digest": source["digest"],
                "source_version": source["version"], "updated_at": now, "valid": True}

    def get_positions(self, left_document_id: str, right_document_id: str) -> dict:
        pair_key = self._pair_key(left_document_id, right_document_id)
        with self.store.connection() as conn:
            rows = conn.execute("SELECT * FROM parallel_reading_positions WHERE pair_key=?", (pair_key,)).fetchall()
        positions = {"left": None, "right": None}
        for row in rows:
            item = dict(row)
            source = self.store.get(item["document_id"])
            valid = bool(source and source["digest"] == item["source_digest"])
            positions[item["side"]] = {
                "side": item["side"], "document_id": item["document_id"],
                "paragraph_id": item["paragraph_id"], "start": item["start"], "end": item["end"],
                "source_digest": item["source_digest"], "source_version": item["source_version"],
                "updated_at": item["updated_at"], "valid": valid,
            }
        return positions

    @staticmethod
    def _check_version(excerpt: dict, source: dict):
        if ((excerpt["source_version"] is not None and excerpt["source_version"] != source["version"])
                or (excerpt["source_digest"] and excerpt["source_digest"] != source["digest"])):
            raise SourceChangedError("原文已更新，请重新打开资料后再选择段落")

    def _item(self, row: dict) -> dict:
        result = {"id": row["id"], "similarities": row["similarities"],
                  "differences": row["differences"], "judgment": row["judgment"],
                  "created_at": row["created_at"], "updated_at": row["updated_at"]}
        for side in ("left", "right"):
            prefix = f"{side}_"
            location_row = {
                "quote": row[prefix + "quote"],
                "paragraph_id": row[prefix + "paragraph_id"],
                "start": row[prefix + "start"], "end": row[prefix + "end"],
                "source_digest": row[prefix + "source_digest"],
                "source_version": row[prefix + "source_version"],
                "context_before": row[prefix + "context_before"],
                "context_after": row[prefix + "context_after"],
                "current_body": row[side + "_current_body"],
                "current_digest": row[side + "_current_digest"],
            }
            location = ReadingNotes._resolve_location(location_row)
            document_id = row[prefix + "document_id"]
            title = row[side + "_current_title"] or row[prefix + "source_title"]
            params = {"document_id": document_id, "read": "1"}
            if location["location_valid"]:
                params["version"] = str(row[side + "_current_version"] if location["location_updated"]
                                         else row[prefix + "source_version"])
                if location["paragraph_id"]:
                    params["paragraph_id"] = location["paragraph_id"]
                if location["start"] is not None:
                    params["start"] = str(location["start"])
                    params["end"] = str(location["end"])
            else:
                params["location_valid"] = "0"
            result[side] = {
                "document_id": document_id, "title": title, "quote": row[prefix + "quote"],
                "paragraph_id": location["paragraph_id"], "start": location["start"], "end": location["end"],
                "source_version": row[prefix + "source_version"],
                "source_digest": row[prefix + "source_digest"],
                "source_url": "/?" + urlencode({"document_id": document_id}),
                "reader_url": "/?" + urlencode(params),
                "location_valid": location["location_valid"],
                "location_updated": location["location_updated"],
            }
        return result

    @staticmethod
    def _select() -> str:
        return """SELECT n.*,
            l.title AS left_current_title,l.body AS left_current_body,
            l.version AS left_current_version,l.digest AS left_current_digest,
            r.title AS right_current_title,r.body AS right_current_body,
            r.version AS right_current_version,r.digest AS right_current_digest
            FROM parallel_reading_notes n
            LEFT JOIN documents l ON l.id=n.left_document_id
            LEFT JOIN documents r ON r.id=n.right_document_id"""

    @staticmethod
    def _pair_key(left_document_id: str, right_document_id: str) -> str:
        pair = f"{left_document_id}\0{right_document_id}".encode("utf-8")
        return hashlib.sha256(pair).hexdigest()

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()


def create_router(store, service: ParallelReading | None = None) -> APIRouter:
    """Expose comparison notes and per-side reader positions to the application."""
    reading = service or ParallelReading(store)
    router = APIRouter()

    @router.get("/api/parallel-reading")
    def list_notes(q: str | None = Query(default=None, max_length=200)):
        return reading.list(q)

    @router.post("/api/parallel-reading", status_code=201)
    def create_note(value: ParallelNoteCreate):
        try:
            return reading.create(value)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except SourceChangedError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/api/parallel-reading/positions")
    def get_positions(left_document_id: str = Query(min_length=1, max_length=64),
                      right_document_id: str = Query(min_length=1, max_length=64)):
        return reading.get_positions(left_document_id, right_document_id)

    @router.put("/api/parallel-reading/positions")
    def save_position(value: ReadingPositionUpdate):
        try:
            return reading.save_position(
                value.left_document_id, value.right_document_id, value.side,
                value.paragraph_id, value.start, value.end,
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.get("/api/parallel-reading/{note_id}")
    def get_note(note_id: str):
        item = reading.get(note_id)
        if item is None:
            raise HTTPException(404, "对照笔记不存在")
        return item

    @router.patch("/api/parallel-reading/{note_id}")
    def update_note(note_id: str, value: ParallelNoteUpdate):
        try:
            item = reading.update(note_id, **value.model_dump(exclude_unset=True))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except SourceChangedError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if item is None:
            raise HTTPException(404, "对照笔记不存在")
        return item

    @router.delete("/api/parallel-reading/{note_id}", status_code=204)
    def delete_note(note_id: str):
        if not reading.delete(note_id):
            raise HTTPException(404, "对照笔记不存在")
        return Response(status_code=204)

    return router


__all__ = ["ParallelNoteCreate", "ParallelNoteUpdate", "ParallelReading", "SourceExcerpt", "create_router"]
