"""Source-linked side-by-side comparison notes."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field


def _now():
    return datetime.now(UTC).isoformat()


class ComparisonCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=120)
    left_document_id: str = Field(min_length=1, max_length=64)
    right_document_id: str = Field(min_length=1, max_length=64)


class ComparisonExcerptInput(BaseModel):
    model_config = ConfigDict(extra="ignore")
    document_id: str | None = Field(default=None, max_length=64)
    version: int = Field(ge=1)
    start: int = Field(ge=0)
    end: int = Field(ge=1)
    quote: str = Field(min_length=1, max_length=80000)


class ComparisonRowInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, max_length=64)
    topic: str = Field(min_length=1, max_length=200)
    difference: str = Field(default="", max_length=8000)
    left_excerpt: ComparisonExcerptInput | None = None
    right_excerpt: ComparisonExcerptInput | None = None
    left_quote: str | None = Field(default=None, max_length=80000)
    left_start: int | None = Field(default=None, ge=0)
    left_end: int | None = Field(default=None, ge=1)
    left_version: int | None = Field(default=None, ge=1)
    right_quote: str | None = Field(default=None, max_length=80000)
    right_start: int | None = Field(default=None, ge=0)
    right_end: int | None = Field(default=None, ge=1)
    right_version: int | None = Field(default=None, ge=1)


class ComparisonUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str | None = Field(default=None, min_length=1, max_length=120)
    rows: list[ComparisonRowInput] | None = None


class ComparisonReading:
    """Persist comparison topics and exact excerpts from each saved source version."""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS comparisons (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    left_document_id TEXT NOT NULL,
                    left_title TEXT NOT NULL,
                    right_document_id TEXT NOT NULL,
                    right_title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS comparison_rows (
                    id TEXT PRIMARY KEY,
                    comparison_id TEXT NOT NULL REFERENCES comparisons(id) ON DELETE CASCADE,
                    topic TEXT NOT NULL,
                    left_title TEXT,
                    left_version INTEGER,
                    left_digest TEXT,
                    left_quote TEXT,
                    left_start INTEGER,
                    left_end INTEGER,
                    right_title TEXT,
                    right_version INTEGER,
                    right_digest TEXT,
                    right_quote TEXT,
                    right_start INTEGER,
                    right_end INTEGER,
                    difference TEXT NOT NULL DEFAULT '',
                    position INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS comparison_rows_order
                    ON comparison_rows(comparison_id, position, created_at);
            """)

    def create(self, title, left_document_id, right_document_id):
        if left_document_id == right_document_id:
            raise ValueError("请选择两份不同的资料")
        left = self.store.get(left_document_id)
        right = self.store.get(right_document_id)
        if left is None or right is None:
            raise LookupError("来源资料不存在")
        title = str(title or "").strip()
        if not title:
            title = f"{left['title'][:48]} 与 {right['title'][:48]} 比较"
        comparison_id, now = uuid.uuid4().hex, _now()
        with self.store.connection() as conn:
            conn.execute("""INSERT INTO comparisons
                VALUES (?,?,?,?,?,?,?,?)""", (comparison_id, title, left_document_id,
                left["title"], right_document_id, right["title"], now, now))
            return self._read(conn, comparison_id)

    def list(self):
        with self.store.connection() as conn:
            return [self._summary(row, conn) for row in conn.execute(
                "SELECT * FROM comparisons ORDER BY updated_at DESC,created_at DESC")]

    def get(self, comparison_id):
        with self.store.connection() as conn:
            return self._read(conn, comparison_id)

    def update(self, comparison_id, title=None, rows=None):
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            parent = conn.execute("SELECT * FROM comparisons WHERE id=?", (comparison_id,)).fetchone()
            if parent is None:
                return None
            if title is not None:
                clean_title = str(title).strip()
                if not clean_title:
                    raise ValueError("比较名称不可为空白")
                conn.execute("UPDATE comparisons SET title=? WHERE id=?", (clean_title, comparison_id))
            if rows is not None:
                existing = {row["id"]: dict(row) for row in conn.execute(
                    "SELECT * FROM comparison_rows WHERE comparison_id=?", (comparison_id,))}
                replacement = []
                for position, item in enumerate(rows):
                    values = self._row_values(parent, item, existing.get(item.get("id")), position)
                    replacement.append(values)
                conn.execute("DELETE FROM comparison_rows WHERE comparison_id=?", (comparison_id,))
                conn.executemany("""INSERT INTO comparison_rows
                    (id,comparison_id,topic,left_title,left_version,left_digest,left_quote,left_start,left_end,
                     right_title,right_version,right_digest,right_quote,right_start,right_end,difference,position,created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", replacement)
            conn.execute("UPDATE comparisons SET updated_at=? WHERE id=?", (_now(), comparison_id))
            return self._read(conn, comparison_id)

    def add_row(self, comparison_id, item):
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            parent = conn.execute("SELECT * FROM comparisons WHERE id=?", (comparison_id,)).fetchone()
            if parent is None:
                raise LookupError("比较记录不存在")
            position = conn.execute("SELECT COUNT(*) FROM comparison_rows WHERE comparison_id=?",
                                    (comparison_id,)).fetchone()[0]
            values = self._row_values(parent, item, None, position)
            conn.execute("""INSERT INTO comparison_rows
                (id,comparison_id,topic,left_title,left_version,left_digest,left_quote,left_start,left_end,
                 right_title,right_version,right_digest,right_quote,right_start,right_end,difference,position,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", values)
            conn.execute("UPDATE comparisons SET updated_at=? WHERE id=?", (_now(), comparison_id))
            return self._read(conn, comparison_id)

    def update_row(self, comparison_id, row_id, item):
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            parent = conn.execute("SELECT * FROM comparisons WHERE id=?", (comparison_id,)).fetchone()
            row = conn.execute("SELECT * FROM comparison_rows WHERE comparison_id=? AND id=?",
                               (comparison_id, row_id)).fetchone()
            if parent is None or row is None:
                return None
            values = self._row_values(parent, item, dict(row), row["position"], row_id)
            conn.execute("""UPDATE comparison_rows SET topic=?,left_title=?,left_version=?,left_digest=?,
                left_quote=?,left_start=?,left_end=?,right_title=?,right_version=?,right_digest=?,
                right_quote=?,right_start=?,right_end=?,difference=? WHERE id=?""",
                (*values[2:15], values[15], row_id))
            conn.execute("UPDATE comparisons SET updated_at=? WHERE id=?", (_now(), comparison_id))
            return self._read(conn, comparison_id)

    def delete_row(self, comparison_id, row_id):
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            deleted = conn.execute("DELETE FROM comparison_rows WHERE comparison_id=? AND id=?",
                                   (comparison_id, row_id)).rowcount
            if deleted:
                conn.execute("UPDATE comparisons SET updated_at=? WHERE id=?", (_now(), comparison_id))
                rows = conn.execute("SELECT id FROM comparison_rows WHERE comparison_id=? ORDER BY position,created_at,id",
                                    (comparison_id,)).fetchall()
                conn.executemany("UPDATE comparison_rows SET position=? WHERE id=?",
                                 ((position, row["id"]) for position, row in enumerate(rows)))
            return deleted > 0

    def export_markdown(self, comparison_id):
        comparison = self.get(comparison_id)
        if comparison is None:
            return None
        lines = [f"# {self._heading(comparison['title'])}", "",
                 f"左侧资料：[ {self._inline(comparison['left_title'])} ]({comparison['left_source_url']})",
                 f"右侧资料：[ {self._inline(comparison['right_title'])} ]({comparison['right_source_url']})", ""]
        for number, row in enumerate(comparison["rows"], 1):
            lines.extend([f"## {number}. {self._heading(row['topic'])}", ""])
            for side, label in (("left_excerpt", "左侧原文"), ("right_excerpt", "右侧原文")):
                excerpt = row[side]
                if excerpt is None:
                    continue
                lines.extend([f"### {label}", "", *self._blockquote(excerpt["quote"]), "",
                              f"来源：[{self._inline(excerpt['title'])}]({excerpt['source_url']}) · 版本 {excerpt['version']} · 字符 {excerpt['start']}–{excerpt['end']}", ""])
            lines.extend(["### 差异说明", "", *self._blockquote(row["difference"] or "（尚未填写）"), ""])
        lines.extend(["## 来源索引", "",
                      f"- [{self._inline(comparison['left_title'])}]({comparison['left_source_url']})",
                      f"- [{self._inline(comparison['right_title'])}]({comparison['right_source_url']})", ""])
        return "\n".join(lines)

    def _row_values(self, parent, item, existing, position, row_id=None):
        row_id = row_id or (item.get("id") if existing else None) or uuid.uuid4().hex
        sides = []
        for side in ("left", "right"):
            nested = item.get(f"{side}_excerpt")
            if nested is not None:
                quote = nested.get("quote")
                start, end = nested.get("start"), nested.get("end")
                version = nested.get("version")
                expected_id = parent[f"{side}_document_id"]
                if nested.get("document_id", expected_id) != expected_id:
                    raise ValueError("摘录来源与比较栏位不一致")
            else:
                quote = item.get(f"{side}_quote")
                start, end = item.get(f"{side}_start"), item.get(f"{side}_end")
                version = item.get(f"{side}_version")
            if quote is None and start is None and end is None and version is None:
                if existing:
                    sides.extend(existing[f"{side}_{field}"] for field in ("title", "version", "digest", "quote", "start", "end"))
                else:
                    sides.extend([None] * 6)
                continue
            if not isinstance(quote, str) or not quote or start is None or end is None or version is None:
                raise ValueError("摘录须包含原文、版本和字符起止位置")
            source = self.store.get_version(parent[f"{side}_document_id"], int(version))
            if source is None:
                raise LookupError("所选资料版本不存在")
            characters = list(source["body"])
            if start < 0 or end <= start or end > len(characters):
                raise ValueError("摘录位置超出原文范围")
            if "".join(characters[start:end]) != quote:
                raise ValueError("所选文字与指定版本原文不一致，请重新选择")
            sides.extend([source["title"], source["version"], source["digest"], quote, start, end])
        topic = str(item.get("topic", existing["topic"] if existing else "")).strip()
        if not topic:
            raise ValueError("比较主题不可为空白")
        difference = str(item.get("difference", existing["difference"] if existing else "") or "").strip()
        return (row_id, parent["id"], topic, *sides, difference, position,
                existing["created_at"] if existing else _now())

    def _read(self, conn, comparison_id):
        row = conn.execute("SELECT * FROM comparisons WHERE id=?", (comparison_id,)).fetchone()
        if row is None:
            return None
        item = self._summary(row, conn)
        item["rows"] = [self._format_row(row, item) for row in conn.execute(
            "SELECT * FROM comparison_rows WHERE comparison_id=? ORDER BY position,created_at,id",
            (comparison_id,))]
        return item

    def _summary(self, row, conn):
        item = dict(row)
        item["left_source_url"] = "/?" + urlencode({"document_id": item["left_document_id"]})
        item["right_source_url"] = "/?" + urlencode({"document_id": item["right_document_id"]})
        item["row_count"] = conn.execute(
            "SELECT COUNT(*) FROM comparison_rows WHERE comparison_id=?", (item["id"],)).fetchone()[0]
        return item

    @staticmethod
    def _format_row(row, parent):
        item = dict(row)
        result = {key: item[key] for key in ("id", "topic", "difference", "position")}
        for side in ("left", "right"):
            quote = item[f"{side}_quote"]
            excerpt = None
            if quote is not None:
                document_id = parent[f"{side}_document_id"]
                title = item[f"{side}_title"] or parent[f"{side}_title"]
                version, start, end = item[f"{side}_version"], item[f"{side}_start"], item[f"{side}_end"]
                source_url = "/?" + urlencode({"document_id": document_id, "read": "1",
                                              "version": version, "start": start, "end": end})
                excerpt = {"document_id": document_id, "title": title, "version": version,
                           "digest": item[f"{side}_digest"], "start": start, "end": end,
                           "quote": quote, "source_url": source_url}
            result[f"{side}_excerpt"] = excerpt
            result[f"{side}_quote"] = excerpt["quote"] if excerpt else None
            result[f"{side}_start"] = excerpt["start"] if excerpt else None
            result[f"{side}_end"] = excerpt["end"] if excerpt else None
            result[f"{side}_version"] = excerpt["version"] if excerpt else None
        return result

    @staticmethod
    def _heading(value):
        return " ".join(str(value).replace("\n", " ").split()).replace("#", "\\#")

    @staticmethod
    def _inline(value):
        return " ".join(str(value).split()).replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")

    @staticmethod
    def _blockquote(value):
        return ["> " + line for line in str(value).splitlines() or [""]]


def create_router(store, comparisons):
    router = APIRouter()

    @router.get("/api/comparisons")
    def list_comparisons():
        return comparisons.list()

    @router.post("/api/comparisons", status_code=201)
    def create_comparison(value: ComparisonCreate):
        try:
            return comparisons.create(value.title, value.left_document_id, value.right_document_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/api/comparisons/{comparison_id}")
    def get_comparison(comparison_id: str):
        result = comparisons.get(comparison_id)
        if result is None:
            raise HTTPException(404, "比较记录不存在")
        return result

    @router.put("/api/comparisons/{comparison_id}")
    @router.patch("/api/comparisons/{comparison_id}")
    def update_comparison(comparison_id: str, value: ComparisonUpdate):
        try:
            result = comparisons.update(comparison_id, value.title,
                                        [item.model_dump(exclude_unset=True) for item in value.rows]
                                        if value.rows is not None else None)
        except (ValueError, LookupError) as exc:
            raise HTTPException(422, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "比较记录不存在")
        return result

    @router.post("/api/comparisons/{comparison_id}/rows", status_code=201)
    def add_comparison_row(comparison_id: str, value: ComparisonRowInput):
        try:
            result = comparisons.add_row(comparison_id, value.model_dump(exclude_unset=True))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return result

    @router.patch("/api/comparisons/{comparison_id}/rows/{row_id}")
    @router.put("/api/comparisons/{comparison_id}/rows/{row_id}")
    def update_comparison_row(comparison_id: str, row_id: str, value: ComparisonRowInput):
        try:
            result = comparisons.update_row(comparison_id, row_id, value.model_dump(exclude_unset=True))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "比较主题不存在")
        return result

    @router.delete("/api/comparisons/{comparison_id}/rows/{row_id}", status_code=204)
    def delete_comparison_row(comparison_id: str, row_id: str):
        if not comparisons.delete_row(comparison_id, row_id):
            raise HTTPException(404, "比较主题不存在")

    @router.get("/api/comparisons/{comparison_id}/export.md")
    def export_comparison(comparison_id: str):
        content = comparisons.export_markdown(comparison_id)
        if content is None:
            raise HTTPException(404, "比较记录不存在")
        return Response(content, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="comparison-{comparison_id}.md"'})

    return router


__all__ = ["ComparisonReading", "create_router"]
