"""SQLite-backed, resumable reading trails."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from urllib.parse import quote


class ReadingTrails:
    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS reading_trails (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, steps TEXT NOT NULL,
                created_at TEXT NOT NULL, updated_at TEXT NOT NULL)""")

    def list(self):
        with self.store.connection() as conn:
            return [self._trail(row) for row in conn.execute(
                "SELECT * FROM reading_trails ORDER BY updated_at DESC,id")]

    def get(self, trail_id):
        with self.store.connection() as conn:
            row = conn.execute("SELECT * FROM reading_trails WHERE id=?", (trail_id,)).fetchone()
            return self._trail(row) if row else None

    def create(self, title, steps):
        now = self._now()
        trail_id = uuid.uuid4().hex
        normalized = self._steps(steps)
        for step in normalized:
            step["id"] = uuid.uuid4().hex
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._refresh_titles(conn, normalized)
            conn.execute("INSERT INTO reading_trails VALUES (?,?,?,?,?)", (
                trail_id, title, json.dumps(normalized, ensure_ascii=False), now, now))
            return self._trail(conn.execute(
                "SELECT * FROM reading_trails WHERE id=?", (trail_id,)).fetchone())

    def update(self, trail_id, title, steps):
        normalized = self._steps(steps)
        now = self._now()
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM reading_trails WHERE id=?", (trail_id,)).fetchone()
            if not row:
                return None
            previous = {step["id"]: step for step in json.loads(row["steps"])}
            seen = set()
            for step in normalized:
                step_id = step.get("id")
                if step_id:
                    if step_id in seen or step_id not in previous:
                        raise ValueError("阅读步骤 ID 无效或重复")
                    seen.add(step_id)
                    step["id"] = step_id
                    step["completed"] = previous[step_id]["completed"]
                else:
                    step["id"] = uuid.uuid4().hex
                    step["completed"] = False
            self._refresh_titles(conn, normalized)
            conn.execute("UPDATE reading_trails SET title=?,steps=?,updated_at=? WHERE id=?", (
                title, json.dumps(normalized, ensure_ascii=False), now, trail_id))
            return self._trail(conn.execute(
                "SELECT * FROM reading_trails WHERE id=?", (trail_id,)).fetchone())

    def complete_step(self, trail_id, step_id, completed):
        now = self._now()
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM reading_trails WHERE id=?", (trail_id,)).fetchone()
            if not row:
                return None
            trail = self._trail(row)
            step = next((item for item in trail["steps"] if item["id"] == step_id), None)
            if step is None:
                raise LookupError("阅读步骤不存在")
            step["completed"] = completed
            conn.execute("UPDATE reading_trails SET steps=?,updated_at=? WHERE id=?", (
                json.dumps(trail["steps"], ensure_ascii=False), now, trail_id))
            trail["updated_at"] = now
            return trail

    def delete(self, trail_id):
        with self.store.connection() as conn:
            return conn.execute("DELETE FROM reading_trails WHERE id=?", (trail_id,)).rowcount > 0

    def export_markdown(self, trail_id):
        trail = self.get(trail_id)
        if trail is None:
            return None
        lines = [f"# {self._markdown_text(trail['title'])}", ""]
        for position, step in enumerate(trail["steps"], 1):
            checkbox = "x" if step["completed"] else " "
            document_url = f"/?document_id={quote(step['document_id'], safe='')}"
            title = self._markdown_text(step["document_title"])
            lines.extend([
                f"## {position}. [{title}]({document_url})",
                "",
                f"- [{checkbox}] Complete",
                "",
                "**Question**",
                "",
                step["question"] or "_No question added._",
                "",
                "**Reading notes**",
                "",
                step.get("notes", "") or "_No notes added._",
                "",
            ])
        return "\n".join(lines)

    @staticmethod
    def _steps(steps):
        return [{"id": step.id, "document_id": step.document_id,
                 "document_title": "", "question": step.question.strip(),
                 "notes": step.notes.strip(), "completed": False} for step in steps]

    @staticmethod
    def _refresh_titles(conn, steps):
        for step in steps:
            row = conn.execute("SELECT title FROM documents WHERE id=?", (step["document_id"],)).fetchone()
            if row is None:
                raise LookupError(f"文档不存在：{step['document_id']}")
            step["document_title"] = row["title"]

    @staticmethod
    def _trail(row):
        steps = json.loads(row["steps"])
        for step in steps:
            step.setdefault("notes", "")
        return {"id": row["id"], "title": row["title"], "steps": steps,
                "created_at": row["created_at"], "updated_at": row["updated_at"],
                "completed_count": sum(step["completed"] for step in steps),
                "next_step_id": next((step["id"] for step in steps if not step["completed"]), None)}

    @staticmethod
    def _markdown_text(value):
        return value.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat()
