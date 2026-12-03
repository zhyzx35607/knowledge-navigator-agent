"""SQLite-backed quote boards and Markdown study-pack export."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone
from urllib.parse import urlencode


class QuoteBoards:
    """Save exact, source-linked evidence in ordered, topic-sized boards."""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS quote_boards (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS saved_quotes (
                    id TEXT PRIMARY KEY,
                    board_id TEXT NOT NULL REFERENCES quote_boards(id) ON DELETE CASCADE,
                    source_document_id TEXT NOT NULL,
                    source_title TEXT NOT NULL,
                    citation_id TEXT NOT NULL DEFAULT '',
                    version INTEGER,
                    digest TEXT NOT NULL DEFAULT '',
                    quote TEXT NOT NULL,
                    context TEXT NOT NULL DEFAULT '',
                    start INTEGER,
                    end INTEGER,
                    annotation TEXT NOT NULL DEFAULT '',
                    tags TEXT NOT NULL DEFAULT '[]',
                    quote_key TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(board_id, source_document_id, quote_key)
                );
                CREATE INDEX IF NOT EXISTS saved_quotes_order
                    ON saved_quotes(board_id, position, created_at);
            """)

    def create(self, title):
        title = str(title or "").strip()
        if not title:
            raise ValueError("board title is required")
        now = self._now()
        board_id = uuid.uuid4().hex
        try:
            with self.store.connection() as conn:
                conn.execute("INSERT INTO quote_boards VALUES (?,?,?,?)",
                             (board_id, title, now, now))
                return self._board(conn, board_id)
        except sqlite3.IntegrityError as exc:
            raise ValueError("a quote board with this title already exists") from exc

    def list(self):
        with self.store.connection() as conn:
            rows = conn.execute("""SELECT b.*,COUNT(q.id) AS quote_count
                FROM quote_boards b LEFT JOIN saved_quotes q ON q.board_id=b.id
                GROUP BY b.id ORDER BY b.created_at,b.id""")
            return [dict(row) for row in rows]

    def get(self, board_id):
        with self.store.connection() as conn:
            return self._board(conn, board_id)

    def add_quote(self, board_id, citation, annotation="", tags=None):
        values = self._citation(citation)
        annotation = str(annotation or "").strip()
        clean_tags = self._tags(tags or [])
        key = hashlib.sha256(self._normalized(values["quote"]).encode("utf-8")).hexdigest()
        quote_id = uuid.uuid4().hex
        now = self._now()
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM quote_boards WHERE id=?", (board_id,)).fetchone():
                raise LookupError("quote board does not exist")
            existing = conn.execute("""SELECT id FROM saved_quotes
                WHERE board_id=? AND source_document_id=? AND quote_key=?""",
                (board_id, values["source_document_id"], key)).fetchone()
            if existing:
                return {"quote": self._read(conn, existing["id"]), "duplicate": True}
            position = conn.execute("SELECT COUNT(*) FROM saved_quotes WHERE board_id=?",
                                    (board_id,)).fetchone()[0]
            conn.execute("""INSERT INTO saved_quotes
                (id,board_id,source_document_id,source_title,citation_id,version,digest,quote,
                 context,start,end,annotation,tags,quote_key,position,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                quote_id, board_id, values["source_document_id"], values["source_title"],
                values["citation_id"], values["version"], values["digest"], values["quote"],
                values["context"], values["start"], values["end"], annotation,
                json.dumps(clean_tags, ensure_ascii=False), key, position, now))
            conn.execute("UPDATE quote_boards SET updated_at=? WHERE id=?", (now, board_id))
            return {"quote": self._read(conn, quote_id), "duplicate": False}

    def update_quote(self, board_id, quote_id, fields):
        allowed = {"annotation", "tags", "position"}
        if set(fields) - allowed:
            raise ValueError("only annotation, tags, and position can be updated")
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM saved_quotes WHERE id=? AND board_id=?",
                               (quote_id, board_id)).fetchone()
            if row is None:
                return None
            if "annotation" in fields:
                annotation = str(fields["annotation"] or "").strip()
                conn.execute("UPDATE saved_quotes SET annotation=? WHERE id=?", (annotation, quote_id))
            if "tags" in fields:
                conn.execute("UPDATE saved_quotes SET tags=? WHERE id=?",
                             (json.dumps(self._tags(fields["tags"] or []), ensure_ascii=False), quote_id))
            if "position" in fields:
                self._reorder(conn, board_id, quote_id, fields["position"])
            conn.execute("UPDATE quote_boards SET updated_at=? WHERE id=?", (self._now(), board_id))
            return self._read(conn, quote_id)

    def delete_quote(self, board_id, quote_id):
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT position FROM saved_quotes WHERE id=? AND board_id=?",
                               (quote_id, board_id)).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM saved_quotes WHERE id=?", (quote_id,))
            conn.execute("UPDATE saved_quotes SET position=position-1 WHERE board_id=? AND position>?",
                         (board_id, row["position"]))
            conn.execute("UPDATE quote_boards SET updated_at=? WHERE id=?", (self._now(), board_id))
            return True

    def export_markdown(self, board_id):
        board = self.get(board_id)
        if board is None:
            return None
        lines = [f"# {self._single_line(board['title'])}", "", "## Saved quotes", ""]
        sources = {}
        for number, item in enumerate(board["quotes"], 1):
            source_id = item["source_document_id"]
            sources.setdefault(source_id, item)
            lines.extend([f"### {number}. {self._single_line(item['source_title'])}", ""])
            lines.extend(self._blockquote(item["quote"]))
            lines.append("")
            if item["annotation"]:
                lines.extend(["**Note**", "", *self._blockquote(item["annotation"]), ""])
            if item["tags"]:
                lines.extend(["**Tags:** " + ", ".join(self._inline(tag) for tag in item["tags"]), ""])
            location = (f"characters {item['start']}–{item['end']}" if item["start"] is not None
                        and item["end"] is not None else "location not recorded")
            lines.extend([f"Source: [{self._inline(item['source_title'])}]({item['source_url']}) · {location}", ""])
            if item["context"] and item["context"] != item["quote"]:
                lines.extend(["**Surrounding context**", "", *self._blockquote(item["context"]), ""])
        lines.extend(["## Source index", ""])
        for source_id, item in sources.items():
            versions = sorted({quote["version"] for quote in board["quotes"]
                               if quote["source_document_id"] == source_id and quote["version"] is not None})
            suffix = f" · version {', '.join(str(version) for version in versions)}" if versions else ""
            lines.append(f"- [{self._inline(item['source_title'])}]({item['source_url']}){suffix}")
        lines.append("")
        return "\n".join(lines)

    def _board(self, conn, board_id):
        row = conn.execute("SELECT * FROM quote_boards WHERE id=?", (board_id,)).fetchone()
        if row is None:
            return None
        board = dict(row)
        board["quotes"] = [self._quote(item) for item in conn.execute(
            "SELECT * FROM saved_quotes WHERE board_id=? ORDER BY position,created_at,id", (board_id,))]
        return board

    def _read(self, conn, quote_id):
        row = conn.execute("SELECT * FROM saved_quotes WHERE id=?", (quote_id,)).fetchone()
        return self._quote(row) if row else None

    @staticmethod
    def _quote(row):
        item = dict(row)
        item["quote_id"] = item["id"]
        item["document_id"] = item["source_document_id"]
        item["title"] = item["source_title"]
        item["parent_quote"] = item["context"]
        item["tags"] = json.loads(item["tags"])
        item["source_url"] = "/?" + urlencode({"document_id": item["source_document_id"]})
        return item

    @staticmethod
    def _citation(citation):
        source_id = str(citation.get("document_id") or citation.get("source_document_id") or "").strip()
        quote = str(citation.get("quote") or "")
        title = str(citation.get("title") or citation.get("source_title") or "Untitled source").strip()
        if not source_id or not quote.strip():
            raise ValueError("document_id and exact quote are required")
        start, end = citation.get("start"), citation.get("end")
        if start is not None:
            start = int(start)
        if end is not None:
            end = int(end)
        if start is not None and end is not None and end < start:
            raise ValueError("quote end must not precede quote start")
        version = citation.get("version")
        context = str(citation.get("parent_quote") or citation.get("context") or "")
        parent_start = citation.get("parent_start")
        if context and start is not None and end is not None and parent_start is not None:
            relative_start = max(0, start - int(parent_start))
            relative_end = max(relative_start, end - int(parent_start))
            left, right = max(0, relative_start - 240), min(len(context), relative_end + 240)
            context = ("…" if left else "") + context[left:right] + ("…" if right < len(context) else "")
        return {"source_document_id": source_id, "source_title": title or "Untitled source",
                "citation_id": str(citation.get("citation_id") or ""),
                "version": int(version) if version is not None else None,
                "digest": str(citation.get("digest") or ""), "quote": quote,
                "context": context,
                "start": start, "end": end}

    @staticmethod
    def _tags(tags):
        if not isinstance(tags, (list, tuple)):
            raise ValueError("tags must be a list of strings")
        result = []
        seen = set()
        for value in tags:
            tag = str(value).strip()
            key = tag.casefold()
            if tag and key not in seen:
                result.append(tag)
                seen.add(key)
        return result

    @staticmethod
    def _reorder(conn, board_id, quote_id, position):
        try:
            position = int(position)
        except (TypeError, ValueError) as exc:
            raise ValueError("position must be an integer") from exc
        rows = conn.execute("SELECT id FROM saved_quotes WHERE board_id=? ORDER BY position,created_at,id",
                            (board_id,)).fetchall()
        ids = [row["id"] for row in rows]
        ids.remove(quote_id)
        ids.insert(max(0, min(position, len(ids))), quote_id)
        # Use a disjoint range while rewriting to avoid transient UNIQUE/order collisions.
        conn.execute("UPDATE saved_quotes SET position=position+? WHERE board_id=?",
                     (len(ids) + 1, board_id))
        conn.executemany("UPDATE saved_quotes SET position=? WHERE id=?",
                         ((index, item_id) for index, item_id in enumerate(ids)))

    @staticmethod
    def _normalized(value):
        return " ".join(unicodedata.normalize("NFKC", value).split())

    @staticmethod
    def _now():
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _single_line(value):
        return " ".join(str(value).split())

    @staticmethod
    def _inline(value):
        value = " ".join(str(value).split())
        return value.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")

    @classmethod
    def _blockquote(cls, value):
        return ["> " + line for line in str(value).splitlines() or [""]]
