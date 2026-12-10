"""Recently opened sources and their last reader position."""
from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response

from knowledge_navigator_agent.reading_progress import split_paragraphs


def _now():
    return datetime.now(UTC).isoformat()


class ReadingHistory:
    """Store recent source opens and the last paragraph read for each source."""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS recent_reading (
                document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
                opened_at TEXT NOT NULL,
                paragraph_id TEXT
            )""")
            conn.execute("""CREATE INDEX IF NOT EXISTS recent_reading_opened_at
                ON recent_reading(opened_at DESC,document_id)""")
            if not conn.execute(
                    "SELECT 1 FROM metadata WHERE key='reading_history_seeded'").fetchone():
                conn.execute("""INSERT OR IGNORE INTO recent_reading(document_id,opened_at,paragraph_id)
                    SELECT document_id,updated_at,current_paragraph_id FROM reading_progress""")
                conn.execute("INSERT INTO metadata(key,value) VALUES ('reading_history_seeded','1')")

    def record_open(self, document_id):
        """Record a reader opening while retaining any position already saved."""
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM documents WHERE id=?", (document_id,)).fetchone():
                return None
            progress = conn.execute("""SELECT current_paragraph_id FROM reading_progress
                WHERE document_id=?""", (document_id,)).fetchone()
            paragraph_id = progress["current_paragraph_id"] if progress else None
            conn.execute("""INSERT INTO recent_reading(document_id,opened_at,paragraph_id)
                VALUES (?,?,?) ON CONFLICT(document_id) DO UPDATE SET
                opened_at=excluded.opened_at,
                paragraph_id=COALESCE(recent_reading.paragraph_id,excluded.paragraph_id)""",
                (document_id, _now(), paragraph_id))
        return next((item for item in self.list() if item["document_id"] == document_id), None)

    def update_position(self, document_id, paragraph_id):
        """Save a validated paragraph position without changing the open time."""
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT body FROM documents WHERE id=?", (document_id,)).fetchone()
            if row is None:
                return None
            paragraph_ids = {item["id"] for item in split_paragraphs(row["body"])}
            if paragraph_id not in paragraph_ids:
                paragraph_id = None
            conn.execute("UPDATE recent_reading SET paragraph_id=? WHERE document_id=?",
                         (paragraph_id, document_id))
        return next((item for item in self.list() if item["document_id"] == document_id), None)

    def list(self, limit=20):
        with self.store.connection() as conn:
            rows = conn.execute("""SELECT r.document_id,r.opened_at,r.paragraph_id,d.title,d.body
                FROM recent_reading r JOIN documents d ON d.id=r.document_id
                ORDER BY r.opened_at DESC,r.document_id COLLATE NOCASE ASC LIMIT ?""",
                (limit,)).fetchall()
        result = []
        for row in rows:
            paragraphs = split_paragraphs(row["body"])
            paragraph_ids = [item["id"] for item in paragraphs]
            paragraph_id = row["paragraph_id"]
            position = paragraph_ids.index(paragraph_id) + 1 if paragraph_id in paragraph_ids else None
            result.append({
                "document_id": row["document_id"],
                "title": row["title"],
                "opened_at": row["opened_at"],
                "last_paragraph_id": paragraph_id if position is not None else None,
                "paragraph_number": position,
                "paragraph_count": len(paragraph_ids),
                "source_url": f"/?document_id={quote(row['document_id'], safe='')}&read=1",
            })
        return result

    def remove(self, document_id):
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            return conn.execute("DELETE FROM recent_reading WHERE document_id=?",
                                (document_id,)).rowcount > 0


def create_router(history: ReadingHistory):
    router = APIRouter(prefix="/api/reading-history", tags=["最近阅读"])

    @router.get("")
    def list_history(limit: int = Query(default=20, ge=1, le=100)):
        return history.list(limit)

    @router.delete("/{document_id}", status_code=204)
    def remove_history_item(document_id: str):
        if not history.remove(document_id):
            raise HTTPException(404, "最近阅读记录不存在")
        return Response(status_code=204)

    return router
