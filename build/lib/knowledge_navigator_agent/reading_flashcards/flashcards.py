"""使用 SQLite 保存来源关联的阅读卡片和个人复习状态。"""
from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode


class Flashcards:
    DEFAULT_SET_ID = "default"

    _SELECT = """SELECT f.*,COALESCE(NULLIF(f.source_title_snapshot,''),d.title) AS source_title,
        t.title AS trail_title,s.title AS set_title
        FROM flashcards f LEFT JOIN documents d ON d.id=f.source_document_id
        LEFT JOIN reading_trails t ON t.id=f.trail_id
        LEFT JOIN flashcard_sets s ON s.id=f.set_id"""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS flashcard_sets (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS flashcards (
                    id TEXT PRIMARY KEY,
                    prompt TEXT NOT NULL,
                    answer TEXT NOT NULL,
                    passage TEXT NOT NULL,
                    source_document_id TEXT NOT NULL,
                    source_title_snapshot TEXT NOT NULL DEFAULT '',
                    source_version INTEGER,
                    source_locator TEXT,
                    paragraph_id TEXT,
                    start INTEGER,
                    end INTEGER,
                    tags TEXT NOT NULL DEFAULT '[]',
                    trail_id TEXT,
                    trail_step_id TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    interval_days REAL NOT NULL DEFAULT 0,
                    repetitions INTEGER NOT NULL DEFAULT 0,
                    ease_factor REAL NOT NULL DEFAULT 2.5,
                    last_reviewed_at TEXT,
                    last_confidence TEXT,
                    set_id TEXT,
                    mastered INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS flashcards_due ON flashcards(due_at, created_at);
                CREATE INDEX IF NOT EXISTS flashcards_source ON flashcards(source_document_id);
            """)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(flashcards)")}
            for name, declaration in (
                ("source_title_snapshot", "TEXT NOT NULL DEFAULT ''"),
                ("source_version", "INTEGER"),
                ("source_locator", "TEXT"),
                ("paragraph_id", "TEXT"), ("start", "INTEGER"), ("end", "INTEGER"),
                ("tags", "TEXT NOT NULL DEFAULT '[]'"),
                ("set_id", "TEXT"), ("mastered", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if name not in columns:
                    conn.execute(f"ALTER TABLE flashcards ADD COLUMN {name} {declaration}")
            now = self._now()
            conn.execute("""INSERT OR IGNORE INTO flashcard_sets (id,title,created_at)
                VALUES (?,?,?)""", (self.DEFAULT_SET_ID, "默认卡片集", now))
            conn.execute("UPDATE flashcards SET set_id=? WHERE set_id IS NULL OR set_id=''",
                         (self.DEFAULT_SET_ID,))
            conn.execute("""UPDATE flashcards SET mastered=1
                WHERE last_confidence IN ('good','easy','known') AND mastered=0""")
            conn.execute("CREATE INDEX IF NOT EXISTS flashcards_set_mastery ON flashcards(set_id,mastered)")

    def sets(self):
        """列出卡片集及其中的卡片数。"""
        with self.store.connection() as conn:
            return [dict(row) for row in conn.execute("""
                SELECT s.id,s.title,s.created_at,COUNT(f.id) AS card_count
                FROM flashcard_sets s LEFT JOIN flashcards f ON f.set_id=s.id
                GROUP BY s.id ORDER BY s.created_at,s.title
            """)]

    def create_set(self, title):
        """创建一个个人卡片集。"""
        title = str(title or "").strip()
        if not title:
            raise ValueError("卡片集名称不能为空")
        if len(title) > 120:
            raise ValueError("卡片集名称不能超过 120 个字符")
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            existing = conn.execute("SELECT id FROM flashcard_sets WHERE title=?", (title,)).fetchone()
            if existing:
                raise ValueError("同名卡片集已存在")
            set_id = uuid.uuid4().hex
            conn.execute("INSERT INTO flashcard_sets (id,title,created_at) VALUES (?,?,?)",
                         (set_id, title, self._now()))
            return self._read_set(conn, set_id)

    def create(self, card):
        """保存可编辑的问答、来源及可选阅读路径。"""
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
                "prompt", "answer", "passage", "source_document_id", "source_title",
                "source_version", "source_locator", "paragraph_id", "start", "end", "tags", "trail_id", "trail_step_id",
                "set_id")}
            values.update(fields)
            values = self._validated_card(conn, values)
            now = self._now()
            conn.execute("""UPDATE flashcards SET prompt=?,answer=?,passage=?,source_document_id=?,
                source_title_snapshot=?,paragraph_id=?,start=?,end=?,tags=?,trail_id=?,trail_step_id=?,
                source_version=?,source_locator=?,set_id=?,
                updated_at=? WHERE id=?""", (
                values["prompt"], values["answer"], values["passage"],
                values["source_document_id"], values["source_title"], values["paragraph_id"],
                values["start"], values["end"], json.dumps(values["tags"], ensure_ascii=False),
                values["trail_id"], values["trail_step_id"], values["source_version"],
                json.dumps(values["source_locator"], ensure_ascii=False) if values["source_locator"] else None,
                values["set_id"], now, card_id))
            return self._read(conn, card_id)

    def list(self, set_id=None):
        with self.store.connection() as conn:
            query = self._SELECT
            params = []
            if set_id:
                query += " WHERE f.set_id=?"
                params.append(set_id)
            return [self._card(row) for row in conn.execute(
                f"{query} ORDER BY f.created_at DESC,f.id", params)]

    def unmastered(self, set_id=None):
        """列出尚未掌握的卡片，包括从未自评的卡片。"""
        with self.store.connection() as conn:
            query = f"{self._SELECT} WHERE f.mastered=0"
            params = []
            if set_id:
                query += " AND f.set_id=?"
                params.append(set_id)
            return [self._card(row) for row in conn.execute(
                f"{query} ORDER BY f.created_at,f.id", params)]

    def get(self, card_id):
        with self.store.connection() as conn:
            return self._read(conn, card_id)

    def due(self, limit=None, now=None, set_id=None):
        moment = self._timestamp(now)
        with self.store.connection() as conn:
            query = f"""{self._SELECT} WHERE f.due_at<=?
                """
            params = [moment]
            if set_id:
                query += " AND f.set_id=?"
                params.append(set_id)
            query += " ORDER BY f.due_at,f.created_at,f.id"
            if limit is not None:
                query += " LIMIT ?"
                params.append(limit)
            rows = conn.execute(query, params)
            return [self._card(row) for row in rows]

    def statistics(self, today=None):
        """Return review counts and a UTC-date breakdown of upcoming cards."""
        moment = self._datetime(today)
        day_start = moment.replace(hour=0, minute=0, second=0, microsecond=0)
        tomorrow = day_start + timedelta(days=1)
        with self.store.connection() as conn:
            rows = conn.execute("SELECT due_at,last_reviewed_at FROM flashcards").fetchall()
        due_by_date = {}
        due_count = 0
        reviewed_today = 0
        for row in rows:
            due_at = self._datetime(row["due_at"])
            date_key = due_at.date().isoformat()
            due_by_date[date_key] = due_by_date.get(date_key, 0) + 1
            due_count += due_at <= moment
            reviewed = row["last_reviewed_at"]
            if reviewed and day_start <= self._datetime(reviewed) < tomorrow:
                reviewed_today += 1
        return {"total_count": len(rows), "due_count": due_count,
                "reviewed_today": reviewed_today,
                "due_by_date": dict(sorted(due_by_date.items()))}

    def stats(self, today=None):
        """Compatibility name used by the review API."""
        return self.statistics(today)

    def review(self, card_id, confidence, now=None):
        confidence = {"unknown": "again", "fuzzy": "hard", "known": "good"}.get(
            confidence, confidence)
        if confidence not in {"again", "hard", "good", "easy"}:
            raise ValueError("自评值必须为 again、hard、good 或 easy")
        moment = self._datetime(now)
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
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
            mastered = int(confidence in {"good", "easy"})
            conn.execute("""UPDATE flashcards SET due_at=?,interval_days=?,repetitions=?,
                ease_factor=?,last_reviewed_at=?,last_confidence=?,mastered=?,updated_at=? WHERE id=?""", (
                self._timestamp(due), interval, repetitions, ease, self._timestamp(moment),
                confidence, mastered, self._timestamp(moment), card_id))
            return self._read(conn, card_id)

    def export_markdown(self):
        cards = self.list()
        lines = ["# 复习卡片", ""]
        for card in cards:
            lines.extend([
                f"## {self._markdown(card['prompt'])}", "",
                self._markdown(card["answer"]), "",
                f"> 原文摘录：{self._markdown(card['passage'])}", "",
                f"来源：[{self._markdown(card['source_title'])}]({card['source_url']})",
            ])
            if card["trail_url"]:
                lines.append(f"阅读路径：[{self._markdown(card['trail_title'])}]({card['trail_url']})")
            lines.append("")
        return "\n".join(lines)

    def export_csv(self):
        output = io.StringIO(newline="")
        writer = csv.writer(output)
        writer.writerow(["prompt", "answer", "passage", "set_title", "source_title", "source_url",
                         "trail_title", "trail_url"])
        for card in self.list():
            writer.writerow([card["prompt"], card["answer"], card["passage"],
                             card["set_title"], card["source_title"], card["source_url"],
                             card["trail_title"], card["trail_url"]])
        return output.getvalue()

    @staticmethod
    def _source_locator(raw, source_id, source_version, paragraph_id, start, end):
        if raw is None:
            return None
        if not isinstance(raw, dict):
            raise ValueError("来源定位必须为对象")
        allowed = {"document_id", "selected_text", "source_version", "start", "end",
                   "paragraph_id", "page_number", "page"}
        if set(raw) - allowed:
            raise ValueError("来源定位包含不支持的字段")

        locator_document_id = str(raw.get("document_id") or source_id).strip()
        if locator_document_id != source_id:
            raise ValueError("来源定位必须关联来源资料")
        selected_text = raw.get("selected_text")
        if not isinstance(selected_text, str) or not selected_text.strip():
            raise ValueError("来源定位必须包含选中文字")
        if len(selected_text) > 4000:
            raise ValueError("选中文字不能超过 4000 个字符")

        page_number = raw.get("page_number")
        page_alias = raw.get("page")
        if page_number is not None and page_alias is not None and page_number != page_alias:
            raise ValueError("来源页码不能冲突")
        page_number = page_number if page_number is not None else page_alias

        locator_values = {
            "source_version": raw.get("source_version", source_version),
            "paragraph_id": raw.get("paragraph_id", paragraph_id),
            "start": raw.get("start", start),
            "end": raw.get("end", end),
        }
        flat_values = {"source_version": source_version, "paragraph_id": paragraph_id,
                       "start": start, "end": end}
        for name, value in locator_values.items():
            flat_value = flat_values[name]
            if name in raw and flat_value is not None and value != flat_value:
                raise ValueError("来源定位与来源位置字段不一致")

        locator_start, locator_end = locator_values["start"], locator_values["end"]
        if (locator_start is None) != (locator_end is None):
            raise ValueError("来源定位请同时提供原文起止位置")
        if locator_start is not None and (
            isinstance(locator_start, bool) or isinstance(locator_end, bool)
            or not isinstance(locator_start, int) or not isinstance(locator_end, int)
            or locator_start < 0 or locator_end < locator_start
        ):
            raise ValueError("来源定位字符偏移必须为有效的非负整数")

        locator_paragraph = locator_values["paragraph_id"]
        if locator_paragraph is not None and (
            not isinstance(locator_paragraph, str) or not locator_paragraph.strip()
            or len(locator_paragraph) > 32
        ):
            raise ValueError("来源定位段落标识无效")
        locator_version = locator_values["source_version"]
        if locator_version is not None and (
            isinstance(locator_version, bool) or not isinstance(locator_version, int)
            or locator_version < 1
        ):
            raise ValueError("来源定位版本必须为正整数")
        if page_number is not None and (
            isinstance(page_number, bool) or not isinstance(page_number, int) or page_number < 1
        ):
            raise ValueError("来源定位页码必须为正整数")

        return {
            "document_id": source_id,
            "selected_text": selected_text,
            "source_version": locator_version,
            "start": locator_start,
            "end": locator_end,
            "paragraph_id": locator_paragraph,
            "page_number": page_number,
        }

    def _validated_card(self, conn, card):
        values = {name: (card.get(name) or "").strip() for name in ("prompt", "answer", "passage")}
        if any(not value for value in values.values()):
            raise ValueError("请填写问题、答案和原文摘录")
        source_id = str(card.get("source_document_id") or card.get("document_id") or "").strip()
        trail_id = str(card.get("trail_id") or "").strip() or None
        step_id = str(card.get("trail_step_id") or "").strip() or None
        if not source_id:
            raise ValueError("请指定来源资料")
        if not conn.execute("SELECT 1 FROM documents WHERE id=?", (source_id,)).fetchone():
            raise LookupError("来源资料不存在")
        set_id = str(card.get("set_id") or self.DEFAULT_SET_ID).strip()
        if not conn.execute("SELECT 1 FROM flashcard_sets WHERE id=?", (set_id,)).fetchone():
            raise LookupError("卡片集不存在")
        source_title = str(card.get("source_title") or "").strip()
        if not source_title:
            source = conn.execute("SELECT title FROM documents WHERE id=?", (source_id,)).fetchone()
            source_title = source["title"] if source else ""
        paragraph_id = str(card.get("paragraph_id") or "").strip() or None
        if paragraph_id and len(paragraph_id) > 32:
            raise ValueError("段落标识过长")
        start, end = card.get("start"), card.get("end")
        if (start is None) != (end is None):
            raise ValueError("请同时提供原文起止位置")
        if start is not None:
            if (isinstance(start, bool) or isinstance(end, bool)
                    or not isinstance(start, int) or not isinstance(end, int)
                    or start < 0 or end < start):
                raise ValueError("原文起止位置必须为有效的非负字符偏移")
        raw_tags = card.get("tags") or []
        if isinstance(raw_tags, str):
            raw_tags = raw_tags.split(",")
        if not isinstance(raw_tags, (list, tuple)):
            raise ValueError("标签必须为列表")
        tags = list(dict.fromkeys(str(tag).strip() for tag in raw_tags if str(tag).strip()))
        if (trail_id is None) != (step_id is None):
            raise ValueError("请同时提供阅读路径和步骤标识")
        if trail_id:
            row = conn.execute("SELECT steps FROM reading_trails WHERE id=?", (trail_id,)).fetchone()
            if row is None:
                raise LookupError("阅读路径不存在")
            step = next((item for item in json.loads(row["steps"]) if item["id"] == step_id), None)
            if step is None:
                raise LookupError("阅读路径步骤不存在")
            if step["document_id"] != source_id:
                raise ValueError("阅读路径步骤必须关联来源资料")
        source_version = card.get("source_version")
        if source_version is not None:
            if isinstance(source_version, bool) or not isinstance(source_version, int) or source_version < 1:
                raise ValueError("来源版本必须为正整数")
        source_locator = self._source_locator(
            card.get("source_locator"), source_id, source_version, paragraph_id, start, end)
        if source_locator:
            source_version = source_locator["source_version"]
            paragraph_id = source_locator["paragraph_id"]
            start = source_locator["start"]
            end = source_locator["end"]
        return {**values, "source_document_id": source_id, "source_title": source_title,
                "source_version": source_version, "paragraph_id": paragraph_id, "start": start, "end": end, "tags": tags,
                "source_locator": source_locator, "trail_id": trail_id, "trail_step_id": step_id, "set_id": set_id}

    def _insert(self, conn, values, now):
        card_id = uuid.uuid4().hex
        conn.execute("""INSERT INTO flashcards
            (id,prompt,answer,passage,source_document_id,source_title_snapshot,source_version,
             source_locator,paragraph_id,start,end,tags,trail_id,trail_step_id,created_at,updated_at,due_at,set_id)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
            card_id, values["prompt"], values["answer"], values["passage"],
            values["source_document_id"], values["source_title"], values["source_version"],
            json.dumps(values["source_locator"], ensure_ascii=False) if values["source_locator"] else None,
            values["paragraph_id"],
            values["start"], values["end"], json.dumps(values["tags"], ensure_ascii=False),
            values["trail_id"], values["trail_step_id"],
            now, now, now, values["set_id"]))
        return self._read(conn, card_id)

    def _read(self, conn, card_id):
        row = conn.execute(f"{self._SELECT} WHERE f.id=?", (card_id,)).fetchone()
        return self._card(row) if row else None

    @staticmethod
    def _card(row):
        card = dict(row)
        # SQLite returns the optional locator as JSON text.  Decode it before
        # consulting page metadata so cards created with a locator can be
        # serialized through the HTTP API as well as through direct callers.
        card["source_locator"] = (json.loads(card["source_locator"])
                                  if card.get("source_locator") else None)
        # Source links open the reader in its source context.  ``read=1`` is
        # intentionally present even when no character range was captured so
        # cards made from a plain document id still land on the reading view.
        source_params = {"read": 1, "document_id": card["source_document_id"]}
        if card.get("source_version") is not None:
            source_params["version"] = card["source_version"]
        if card.get("paragraph_id"):
            source_params["paragraph_id"] = card["paragraph_id"]
        if card.get("start") is not None:
            source_params.update({"start": card["start"], "end": card["end"]})
        if card.get("source_locator") and card["source_locator"].get("page_number") is not None:
            source_params["page_number"] = card["source_locator"]["page_number"]
        source_query = urlencode(source_params)
        card["source_url"] = f"/?{source_query}"
        card["source_title"] = card["source_title"] or "来源资料暂不可用"
        card["tags"] = json.loads(card.get("tags") or "[]")
        card["mastered"] = bool(card.get("mastered"))
        card["needs_review"] = not card["mastered"]
        card["source_position"] = ({"paragraph_id": card["paragraph_id"],
                                    "start": card["start"], "end": card["end"]}
                                   if card["paragraph_id"] or card["start"] is not None else None)
        card["document_id"] = card["source_document_id"]
        card["card_id"] = card["id"]
        card["trail_item_url"] = (f"/?{urlencode({'trail_id': card['trail_id'], 'step_id': card['trail_step_id']})}"
                                   if card["trail_id"] else None)
        card["trail_url"] = card["trail_item_url"]
        card["trail_title"] = card["trail_title"] or ""
        card["set_title"] = card["set_title"] or "默认卡片集"
        return card

    @staticmethod
    def _read_set(conn, set_id):
        row = conn.execute("""SELECT s.id,s.title,s.created_at,COUNT(f.id) AS card_count
            FROM flashcard_sets s LEFT JOIN flashcards f ON f.set_id=s.id
            WHERE s.id=? GROUP BY s.id""", (set_id,)).fetchone()
        return dict(row) if row else None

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
