"""SQLite-backed source-linked flashcards and a small spaced review queue."""
from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode


class Flashcards:
    _SELECT = """SELECT f.*,d.title AS source_title,t.title AS trail_title
        FROM flashcards f LEFT JOIN documents d ON d.id=f.source_document_id
        LEFT JOIN reading_trails t ON t.id=f.trail_id"""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS flashcards (
                    id TEXT PRIMARY KEY,
                    prompt TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    passage TEXT NOT NULL,
                    source_document_id TEXT NOT NULL,
                    trail_id TEXT,
                    trail_step_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    interval_days REAL NOT NULL DEFAULT 0,
                    repetitions INTEGER NOT NULL DEFAULT 0,
                    ease_factor REAL NOT NULL DEFAULT 2.5,
                    last_reviewed_at TEXT,
                    last_confidence TEXT
                );
                CREATE INDEX IF NOT EXISTS flashcards_due ON flashcards(due_at, created_at);
                CREATE INDEX IF NOT EXISTS flashcards_source ON flashcards(source_document_id);
            """)

    def create(self, card):
        """Save one editable prompt/answer pair with its source and optional trail item."""
        now = self._now()
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            values = self._validated_card(conn, card)
            return self._insert(conn, values, now)

    def create_many(self, cards):
        now = self._now()
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            values = [self._validated_card(conn, card) for card in cards]
            return [self._insert(conn, value, now) for value in values]

    def update(self, card_id, fields):
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            card = self._read(conn, card_id)
            if card is None:
                return None
            values = {name: card[name] for name in (
                "prompt", "answer", "passage", "source_document_id", "trail_id", "trail_step_id")}
            values.update(fields)
            values = self._validated_card(conn, values)
            now = self._now()
            conn.execute("""UPDATE flashcards SET prompt=?,answer=?,passage=?,source_document_id=?,
                trail_id=?,trail_step_id=?,updated_at=? WHERE id=?""", (
                values["prompt"], values["answer"], values["passage"],
                values["source_document_id"], values["trail_id"], values["trail_step_id"], now, card_id))
            return self._read(conn, card_id)

    def list(self):
        with self.store.connection() as conn:
            return [self._card(row) for row in conn.execute(
                f"{self._SELECT} ORDER BY f.created_at DESC,f.id")]

    def get(self, card_id):
        with self.store.connection() as conn:
            return self._read(conn, card_id)

    def due(self, limit=50, now=None):
        moment = self._timestamp(now)
        with self.store.connection() as conn:
            rows = conn.execute(f"""{self._SELECT} WHERE f.due_at<=?
                ORDER BY f.due_at,f.created_at,f.id LIMIT ?""", (moment, limit))
            return [self._card(row) for row in rows]

    def review(self, card_id, confidence, now=None):
        if confidence not in {"again", "hard", "good", "easy"}:
            raise ValueError("confidence must be again, hard, good, or easy")
        moment = self._datetime(now)
        with self.store.connection() as conn:
            row = conn.execute("SELECT * FROM flashcards WHERE id=?", (card_id,)).fetchone()
            if row is None:
                return None
            interval = row["interval_days"]
            repetitions = row["repetitions"]
            ease = row["ease_factor"]
            if confidence == "again":
                interval = 0
                repetitions = 0
                ease = max(1.3, ease - 0.2)
                due = moment + timedelta(minutes=10)
            elif confidence == "hard":
                interval = max(0.5, interval * 1.2 if interval else 0.5)
                repetitions += 1
                ease = max(1.3, ease - 0.15)
                due = moment + timedelta(days=interval)
            elif confidence == "good":
                interval = 1 if not interval else interval * ease
                repetitions += 1
                due = moment + timedelta(days=interval)
            else:
                interval = 4 if not interval else interval * ease * 1.3
                repetitions += 1
                ease += 0.15
                due = moment + timedelta(days=interval)
            conn.execute("""UPDATE flashcards SET due_at=?,interval_days=?,repetitions=?,
                ease_factor=?,last_reviewed_at=?,last_confidence=?,updated_at=? WHERE id=?""", (
                self._timestamp(due), interval, repetitions, ease, self._timestamp(moment),
                confidence, self._timestamp(moment), card_id))
            return self._read(conn, card_id)

    def export_markdown(self):
        cards = self.list()
        lines = ["# Flashcards", ""]
        for card in cards:
            lines.extend([
                f"## {self._markdown(card['prompt'])}", "",
                self._markdown(card["answer"]), "",
                f"> Supporting passage: {self._markdown(card['passage'])}", "",
                f"Source: [{self._markdown(card['source_title'])}]({card['source_url']})",
            ])
            if card["trail_url"]:
                lines.append(f"Reading trail: [{self._markdown(card['trail_title'])}]({card['trail_url']})")
            lines.append("")
        return "\n".join(lines)

    def export_csv(self):
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["prompt", "answer", "passage", "source_title", "source_url",
                         "trail_title", "trail_url"])
        for card in self.list():
            writer.writerow([card["prompt"], card["answer"], card["passage"],
                             card["source_title"], card["source_url"],
                             card["trail_title"], card["trail_url"]])
        return output.getvalue()

    def _validated_card(self, conn, card):
        values = {name: (card.get(name) or "").strip() for name in ("prompt", "answer", "passage")}
        if any(not value for value in values.values()):
            raise ValueError("prompt, answer, and supporting passage are required")
        source_id = str(card.get("source_document_id") or card.get("document_id") or "").strip()
        trail_id = str(card.get("trail_id") or "").strip() or None
        step_id = str(card.get("trail_step_id") or "").strip() or None
        if not source_id:
            raise ValueError("source_document_id is required")
        if not conn.execute("SELECT 1 FROM documents WHERE id=?", (source_id,)).fetchone():
            raise LookupError("source document does not exist")
        if (trail_id is None) != (step_id is None):
            raise ValueError("trail_id and trail_step_id must be supplied together")
        if trail_id:
            row = conn.execute("SELECT steps FROM reading_trails WHERE id=?", (trail_id,)).fetchone()
            if row is None:
                raise LookupError("reading trail does not exist")
            step = next((item for item in json.loads(row["steps"]) if item["id"] == step_id), None)
            if step is None:
                raise LookupError("reading trail item does not exist")
            if step["document_id"] != source_id:
                raise ValueError("reading trail item must belong to the source document")
        return {**values, "source_document_id": source_id, "trail_id": trail_id,
                "trail_step_id": step_id}

    def _insert(self, conn, values, now):
        card_id = uuid.uuid4().hex
        conn.execute("""INSERT INTO flashcards
            (id,prompt,answer,passage,source_document_id,trail_id,trail_step_id,
             created_at,updated_at,due_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""", (
            card_id, values["prompt"], values["answer"], values["passage"],
            values["source_document_id"], values["trail_id"], values["trail_step_id"],
            now, now, now))
        return self._read(conn, card_id)

    def _read(self, conn, card_id):
        row = conn.execute(f"{self._SELECT} WHERE f.id=?", (card_id,)).fetchone()
        return self._card(row) if row else None

    @staticmethod
    def _card(row):
        card = dict(row)
        source_query = urlencode({"document_id": card["source_document_id"]})
        card["source_url"] = f"/?{source_query}"
        card["source_title"] = card["source_title"] or "Removed source"
        card["document_id"] = card["source_document_id"]
        card["card_id"] = card["id"]
        card["trail_item_url"] = (f"/?{urlencode({'trail_id': card['trail_id'], 'step_id': card['trail_step_id']})}"
                                   if card["trail_id"] else None)
        card["trail_url"] = card["trail_item_url"]
        card["trail_title"] = card["trail_title"] or ""
        return card

    @staticmethod
    def _markdown(value):
        return value.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")

    @staticmethod
    def _datetime(value=None):
        if value is None:
            return datetime.now(UTC)
        if isinstance(value, datetime):
            result = value
        else:
            result = datetime.fromisoformat(str(value))
        if result.tzinfo is None:
            result = result.replace(tzinfo=UTC)
        return result.astimezone(UTC)

    @classmethod
    def _timestamp(cls, value=None):
        return cls._datetime(value).isoformat()

    @classmethod
    def _now(cls):
        return cls._timestamp()
