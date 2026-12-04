"""SQLite-backed queue items linked to saved source documents."""
from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from navigator.bilingual_reader import split_paragraphs

QueueStatus = Literal["queued", "in_progress", "snoozed", "completed"]


def _now():
    return datetime.now(UTC).isoformat()


class QueueCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(min_length=1, max_length=64)
    priority: int = Field(default=3, ge=1, le=5)
    topic: str = Field(default="", max_length=120)
    due_date: date | None = None
    status: QueueStatus = "queued"
    estimated_minutes: int = Field(default=20, ge=1, le=480)
    notes: str = Field(default="", max_length=4000)

    @field_validator("due_date", mode="before")
    @classmethod
    def empty_due_date(cls, value):
        return None if value == "" else value


class QueueUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    priority: int | None = Field(default=None, ge=1, le=5)
    topic: str | None = Field(default=None, max_length=120)
    due_date: date | None = None
    status: QueueStatus | None = None
    estimated_minutes: int | None = Field(default=None, ge=1, le=480)
    notes: str | None = Field(default=None, max_length=4000)
    paragraph_id: str | None = Field(default=None, max_length=32)

    @field_validator("due_date", mode="before")
    @classmethod
    def empty_due_date(cls, value):
        return None if value == "" else value


class DailyQueueInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    limit: int = Field(default=5, ge=1, le=20)


class ReadingQueue:
    """Queue metadata and reader position stored alongside the document store."""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS reading_queue (
                document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
                priority INTEGER NOT NULL DEFAULT 3,
                topic TEXT NOT NULL DEFAULT '',
                due_date TEXT,
                status TEXT NOT NULL DEFAULT 'queued',
                estimated_minutes INTEGER NOT NULL DEFAULT 20,
                notes TEXT NOT NULL DEFAULT '',
                paragraph_id TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                CHECK(priority BETWEEN 1 AND 5),
                CHECK(status IN ('queued','in_progress','snoozed','completed')),
                CHECK(estimated_minutes BETWEEN 1 AND 480)
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS reading_queue_status_due ON reading_queue(status,due_date)")

    def list(self, status=None, topic=None, sort="priority"):
        sort_sql = {
            "priority": "q.priority ASC,q.due_date IS NULL,q.due_date ASC,q.updated_at ASC",
            "due_date": "q.due_date IS NULL,q.due_date ASC,q.priority ASC,q.updated_at ASC",
            "updated_at": "q.updated_at DESC,q.priority ASC",
            "title": "d.title COLLATE NOCASE ASC,q.priority ASC",
        }[sort]
        clauses, values = [], []
        if status:
            clauses.append("q.status=?")
            values.append(status)
        if topic:
            clauses.append("q.topic LIKE ?")
            values.append(f"%{topic.strip()}%")
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.store.connection() as conn:
            rows = conn.execute(f"""SELECT q.*,d.title FROM reading_queue q
                JOIN documents d ON d.id=q.document_id{where} ORDER BY {sort_sql}""", values).fetchall()
            return [self._item(row) for row in rows]

    def get(self, document_id):
        with self.store.connection() as conn:
            row = conn.execute("""SELECT q.*,d.title FROM reading_queue q
                JOIN documents d ON d.id=q.document_id WHERE q.document_id=?""", (document_id,)).fetchone()
            return self._item(row) if row else None

    def enqueue(self, payload):
        now = _now()
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            source = conn.execute("SELECT id FROM documents WHERE id=?", (payload.document_id,)).fetchone()
            if source is None:
                raise LookupError("文档不存在")
            if conn.execute("SELECT 1 FROM reading_queue WHERE document_id=?", (payload.document_id,)).fetchone():
                raise ValueError("该资料已在阅读队列中")
            conn.execute("""INSERT INTO reading_queue
                (document_id,priority,topic,due_date,status,estimated_minutes,notes,paragraph_id,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,NULL,?,?)""", (
                payload.document_id, payload.priority, payload.topic.strip(),
                payload.due_date.isoformat() if payload.due_date else None,
                payload.status, payload.estimated_minutes, payload.notes.strip(), now, now))
        return self.get(payload.document_id)

    def update(self, document_id, changes):
        if not changes:
            return self.get(document_id)
        allowed = {"priority", "topic", "due_date", "status", "estimated_minutes", "notes", "paragraph_id"}
        values = {}
        for key, value in changes.items():
            if key not in allowed:
                continue
            if key == "topic" and value is not None or key == "notes" and value is not None:
                value = value.strip()
            elif key == "due_date":
                value = value.isoformat() if value else None
            elif key == "paragraph_id" and value == "":
                value = None
            if value is not None or key in {"due_date", "paragraph_id"}:
                values[key] = value
        if not values:
            return self.get(document_id)
        assignments = ",".join(f"{key}=?" for key in values)
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            updated = conn.execute(f"UPDATE reading_queue SET {assignments},updated_at=? WHERE document_id=?",
                                   [*values.values(), _now(), document_id]).rowcount
            if not updated:
                return None
        return self.get(document_id)

    def reader(self, document_id):
        item = self.get(document_id)
        if item is None:
            return None
        source = self.store.get(document_id)
        paragraphs = split_paragraphs(source["body"])
        paragraph_ids = {paragraph["id"] for paragraph in paragraphs}
        position = item["paragraph_id"] if item["paragraph_id"] in paragraph_ids else None
        if position != item["paragraph_id"]:
            item = self.update(document_id, {"paragraph_id": position})
        return {
            "document_id": document_id,
            "title": source["title"],
            "body": source["body"],
            "source_url": f"/?document_id={quote(document_id, safe='')}",
            "source_version": source["version"],
            "paragraphs": paragraphs,
            "queue": item,
        }

    def daily(self, limit=5):
        today = date.today().isoformat()
        with self.store.connection() as conn:
            rows = conn.execute("""SELECT q.*,d.title FROM reading_queue q
                JOIN documents d ON d.id=q.document_id
                WHERE q.status!='completed' AND (q.due_date IS NULL OR q.due_date<=?)
                AND (q.status!='snoozed' OR q.due_date<=?)
                ORDER BY CASE WHEN q.due_date IS NOT NULL AND q.due_date<? THEN 0 ELSE 1 END,
                    q.priority ASC,q.due_date IS NULL,q.due_date ASC,q.updated_at ASC
                LIMIT ?""", (today, today, today, limit)).fetchall()
            return [self._item(row) for row in rows]

    def export_markdown(self):
        completed = self.list(status="completed", sort="title")
        lines = ["# Completed reading", ""]
        if not completed:
            lines.append("_No completed sources yet._")
        for item in completed:
            source_url = item["source_url"]
            lines.extend([
                f"## [{self._markdown(item['title'])}]({source_url})",
                "",
                f"- Topic: {item['topic'] or '—'}",
                f"- Estimated reading time: {item['estimated_minutes']} minutes",
                "",
                "### Notes",
                "",
                item["notes"] or "_No notes added._",
                "",
            ])
        return "\n".join(lines).rstrip() + "\n"

    @staticmethod
    def _item(row):
        result = dict(row)
        result["source_url"] = f"/?document_id={quote(row['document_id'], safe='')}"
        return result

    @staticmethod
    def _markdown(value):
        return value.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def create_router(queue: ReadingQueue, store) -> APIRouter:
    router = APIRouter(prefix="/api/reading-queue", tags=["reading queue"])

    @router.get("")
    def list_queue(status: QueueStatus | None = None,
                   topic: str | None = Query(default=None, max_length=120),
                   sort: Literal["priority", "due_date", "updated_at", "title"] = "priority"):
        return queue.list(status, topic, sort)

    @router.post("", status_code=201)
    def enqueue(value: QueueCreate):
        try:
            return queue.enqueue(value)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.post("/daily")
    def daily_reading(value: DailyQueueInput):
        return queue.daily(value.limit)

    @router.get("/export.md")
    def export_completed():
        return Response(queue.export_markdown(), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="reading-queue-completed.md"'})

    @router.get("/{document_id}/reader")
    def read_source(document_id: str):
        result = queue.reader(document_id)
        if result is None:
            raise HTTPException(404, "阅读队列资料不存在")
        return result

    @router.patch("/{document_id}")
    def update_queue(document_id: str, value: QueueUpdate):
        try:
            result = queue.update(document_id, value.model_dump(exclude_unset=True))
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "阅读队列资料不存在")
        return result

    return router
