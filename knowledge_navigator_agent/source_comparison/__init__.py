"""多来源对照表：按比较维度整理摘要和可回溯的高亮摘录。"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field


def _now():
    return datetime.now(UTC).isoformat()


class SourceComparisonCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(default="", max_length=120)
    document_ids: list[str] = Field(min_length=2, max_length=20)
    dimensions: list[str] = Field(
        default_factory=lambda: ["结论", "数据", "风险"], min_length=1, max_length=16
    )


class ComparisonTitleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)


class DimensionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)


class DimensionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str | None = Field(default=None, min_length=1, max_length=80)
    position: int | None = Field(default=None, ge=0)


class DimensionOrder(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dimension_ids: list[str] = Field(min_length=1, max_length=16)


class CellExcerpt(BaseModel):
    """A selected highlight, or an exact source excerpt when no notebook is wired."""

    model_config = ConfigDict(extra="ignore")
    notebook_id: str | None = Field(default=None, max_length=64)
    excerpt_id: str | None = Field(default=None, max_length=64)
    document_id: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=500)
    version: int | None = Field(default=None, ge=1)
    digest: str | None = Field(default=None, max_length=128)
    quote: str | None = Field(default=None, min_length=1, max_length=80000)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=1)


class CellUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str | None = Field(default=None, max_length=8000)
    excerpt: CellExcerpt | None = None


class SourceComparisons:
    """Persist comparison tables in the same SQLite database as source documents."""

    DEFAULT_DIMENSIONS = ("结论", "数据", "风险")

    def __init__(self, store, highlights=None):
        self.store = store
        self.highlights = highlights

    def initialize(self):
        with self.store.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS source_comparisons (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS source_comparison_sources (
                    comparison_id TEXT NOT NULL REFERENCES source_comparisons(id) ON DELETE CASCADE,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    PRIMARY KEY(comparison_id, document_id)
                );
                CREATE TABLE IF NOT EXISTS source_comparison_dimensions (
                    id TEXT PRIMARY KEY,
                    comparison_id TEXT NOT NULL REFERENCES source_comparisons(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(comparison_id, name)
                );
                CREATE INDEX IF NOT EXISTS source_comparison_dimensions_order
                    ON source_comparison_dimensions(comparison_id, position);
                CREATE TABLE IF NOT EXISTS source_comparison_cells (
                    id TEXT PRIMARY KEY,
                    comparison_id TEXT NOT NULL REFERENCES source_comparisons(id) ON DELETE CASCADE,
                    dimension_id TEXT NOT NULL REFERENCES source_comparison_dimensions(id) ON DELETE CASCADE,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    text TEXT NOT NULL DEFAULT '',
                    notebook_id TEXT,
                    excerpt_id TEXT,
                    excerpt_title TEXT,
                    excerpt_version INTEGER,
                    excerpt_digest TEXT,
                    excerpt_quote TEXT,
                    excerpt_start INTEGER,
                    excerpt_end INTEGER,
                    updated_at TEXT NOT NULL,
                    UNIQUE(dimension_id, document_id)
                );
                CREATE INDEX IF NOT EXISTS source_comparison_cells_table
                    ON source_comparison_cells(comparison_id, dimension_id, document_id);
                """
            )

    def create(self, title, document_ids, dimensions=None):
        ids = [str(item).strip() for item in document_ids]
        if len(ids) < 2:
            raise ValueError("请选择至少两份不同的资料")
        if len(ids) != len(set(ids)):
            raise ValueError("同一份资料不能重复加入对照表")
        if dimensions is None:
            dimensions = self.DEFAULT_DIMENSIONS
        names = self._clean_dimensions(dimensions)
        sources = [self.store.get(document_id) for document_id in ids]
        if any(source is None for source in sources):
            raise LookupError("来源资料不存在")
        clean_title = str(title or "").strip()
        if not clean_title:
            clean_title = f"{sources[0]['title'][:36]} 等 {len(sources)} 份资料对照"
        comparison_id, now = uuid.uuid4().hex, _now()
        with self.store.connection() as conn:
            conn.execute(
                "INSERT INTO source_comparisons VALUES (?,?,?,?)",
                (comparison_id, clean_title, now, now),
            )
            conn.executemany(
                "INSERT INTO source_comparison_sources VALUES (?,?,?,?)",
                ((comparison_id, document_id, source["title"], position)
                 for position, (document_id, source) in enumerate(zip(ids, sources))),
            )
            conn.executemany(
                "INSERT INTO source_comparison_dimensions VALUES (?,?,?,?,?)",
                ((uuid.uuid4().hex, comparison_id, name, position, now)
                 for position, name in enumerate(names)),
            )
            return self._read(conn, comparison_id)

    def list(self):
        with self.store.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM source_comparisons ORDER BY updated_at DESC, created_at DESC"
            )
            return [self._summary(conn, row) for row in rows]

    def get(self, comparison_id):
        with self.store.connection() as conn:
            return self._read(conn, comparison_id)

    def update_title(self, comparison_id, title):
        clean_title = str(title or "").strip()
        if not clean_title:
            raise ValueError("对照表名称不可为空白")
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM source_comparisons WHERE id=?", (comparison_id,)).fetchone():
                return None
            conn.execute("UPDATE source_comparisons SET title=?,updated_at=? WHERE id=?",
                         (clean_title, _now(), comparison_id))
            return self._read(conn, comparison_id)

    def add_dimension(self, comparison_id, name):
        clean_name = self._clean_name(name)
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM source_comparisons WHERE id=?", (comparison_id,)).fetchone():
                raise LookupError("对照表不存在")
            position = conn.execute(
                "SELECT COUNT(*) FROM source_comparison_dimensions WHERE comparison_id=?", (comparison_id,)
            ).fetchone()[0]
            if position >= 16:
                raise ValueError("比较维度最多为 16 个")
            dimension_id, now = uuid.uuid4().hex, _now()
            try:
                conn.execute("INSERT INTO source_comparison_dimensions VALUES (?,?,?,?,?)",
                             (dimension_id, comparison_id, clean_name, position, now))
            except Exception as exc:
                if "UNIQUE constraint failed" in str(exc):
                    raise ValueError("比较维度名称已存在") from exc
                raise
            conn.execute("UPDATE source_comparisons SET updated_at=? WHERE id=?", (now, comparison_id))
            return self._read(conn, comparison_id)

    def update_dimension(self, comparison_id, dimension_id, name=None, position=None):
        if name is None and position is None:
            raise ValueError("请提供维度名称或排序位置")
        clean_name = self._clean_name(name) if name is not None else None
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            dimension = conn.execute(
                "SELECT * FROM source_comparison_dimensions WHERE comparison_id=? AND id=?",
                (comparison_id, dimension_id),
            ).fetchone()
            if dimension is None:
                return None
            if clean_name is not None:
                try:
                    conn.execute("UPDATE source_comparison_dimensions SET name=? WHERE id=?",
                                 (clean_name, dimension_id))
                except Exception as exc:
                    if "UNIQUE constraint failed" in str(exc):
                        raise ValueError("比较维度名称已存在") from exc
                    raise
            if position is not None:
                rows = conn.execute(
                    "SELECT id FROM source_comparison_dimensions WHERE comparison_id=? ORDER BY position,id",
                    (comparison_id,),
                ).fetchall()
                ordered = [row["id"] for row in rows]
                ordered.remove(dimension_id)
                ordered.insert(min(int(position), len(ordered)), dimension_id)
                self._set_dimension_order(conn, comparison_id, ordered)
            conn.execute("UPDATE source_comparisons SET updated_at=? WHERE id=?", (_now(), comparison_id))
            return self._read(conn, comparison_id)

    def reorder_dimensions(self, comparison_id, dimension_ids):
        ids = list(dimension_ids)
        if len(ids) != len(set(ids)):
            raise ValueError("排序列表中不能重复维度")
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM source_comparisons WHERE id=?", (comparison_id,)).fetchone():
                return None
            rows = conn.execute(
                "SELECT id FROM source_comparison_dimensions WHERE comparison_id=?", (comparison_id,)
            ).fetchall()
            if set(ids) != {row["id"] for row in rows}:
                raise ValueError("排序列表必须包含此对照表的全部维度")
            self._set_dimension_order(conn, comparison_id, ids)
            conn.execute("UPDATE source_comparisons SET updated_at=? WHERE id=?", (_now(), comparison_id))
            return self._read(conn, comparison_id)

    def delete_dimension(self, comparison_id, dimension_id):
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            deleted = conn.execute(
                "DELETE FROM source_comparison_dimensions WHERE comparison_id=? AND id=?",
                (comparison_id, dimension_id),
            ).rowcount
            if not deleted:
                return False
            rows = conn.execute(
                "SELECT id FROM source_comparison_dimensions WHERE comparison_id=? ORDER BY position,id",
                (comparison_id,),
            ).fetchall()
            self._set_dimension_order(conn, comparison_id, [row["id"] for row in rows])
            conn.execute("UPDATE source_comparisons SET updated_at=? WHERE id=?", (_now(), comparison_id))
            return True

    def update_cell(self, comparison_id, dimension_id, document_id, fields):
        if not fields or set(fields) - {"text", "excerpt"}:
            raise ValueError("请提供单元格摘要或摘录")
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            valid = conn.execute(
                """SELECT 1 FROM source_comparison_dimensions d
                   JOIN source_comparison_sources s ON s.comparison_id=d.comparison_id
                   WHERE d.comparison_id=? AND d.id=? AND s.document_id=?""",
                (comparison_id, dimension_id, document_id),
            ).fetchone()
            if not valid:
                return None
            current = conn.execute(
                "SELECT * FROM source_comparison_cells WHERE dimension_id=? AND document_id=?",
                (dimension_id, document_id),
            ).fetchone()
            text = str(fields.get("text", current["text"] if current else "") or "").strip()
            excerpt = current and self._cell_excerpt(current)
            if "excerpt" in fields:
                excerpt = self._resolve_excerpt(document_id, fields["excerpt"])
            now = _now()
            cell_id = current["id"] if current else uuid.uuid4().hex
            data = self._excerpt_columns(excerpt)
            conn.execute(
                """INSERT INTO source_comparison_cells
                   (id,comparison_id,dimension_id,document_id,text,notebook_id,excerpt_id,excerpt_title,
                    excerpt_version,excerpt_digest,excerpt_quote,excerpt_start,excerpt_end,updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(dimension_id,document_id) DO UPDATE SET
                    text=excluded.text,notebook_id=excluded.notebook_id,excerpt_id=excluded.excerpt_id,
                    excerpt_title=excluded.excerpt_title,excerpt_version=excluded.excerpt_version,
                    excerpt_digest=excluded.excerpt_digest,excerpt_quote=excluded.excerpt_quote,
                    excerpt_start=excluded.excerpt_start,excerpt_end=excluded.excerpt_end,
                    updated_at=excluded.updated_at""",
                (cell_id, comparison_id, dimension_id, document_id, text, *data, now),
            )
            conn.execute("UPDATE source_comparisons SET updated_at=? WHERE id=?", (now, comparison_id))
            row = conn.execute(
                "SELECT * FROM source_comparison_cells WHERE dimension_id=? AND document_id=?",
                (dimension_id, document_id),
            ).fetchone()
            return self._format_cell(row)

    def highlights_for(self, document_id=None):
        if self.highlights is None:
            return []
        output = []
        for notebook in self.highlights.list():
            collection = self.highlights.get(notebook["id"], source_document_id=document_id)
            if collection is None:
                continue
            for excerpt in collection["excerpts"]:
                output.append({**excerpt, "notebook_id": notebook["id"],
                               "notebook_name": notebook["name"]})
        return output

    def _resolve_excerpt(self, document_id, excerpt):
        if excerpt is None:
            return None
        fields = dict(excerpt)
        if fields.get("document_id") and fields["document_id"] != document_id:
            raise ValueError("摘录来源必须与单元格资料一致")
        notebook_id, excerpt_id = fields.get("notebook_id"), fields.get("excerpt_id")
        if notebook_id and excerpt_id:
            if self.highlights is None:
                raise ValueError("高亮摘录服务未配置")
            collection = self.highlights.get(notebook_id, source_document_id=document_id)
            if collection is None:
                raise LookupError("高亮摘录不存在")
            selected = next((item for item in collection["excerpts"] if item["id"] == excerpt_id), None)
            if selected is None:
                raise LookupError("高亮摘录不存在")
            return {"notebook_id": notebook_id, "excerpt_id": excerpt_id,
                    "title": selected["title"], "version": selected["version"],
                    "digest": selected["digest"], "quote": selected["quote"],
                    "start": selected["start"], "end": selected["end"]}
        required = ("version", "quote", "start", "end")
        if any(fields.get(key) is None for key in required):
            raise ValueError("摘录需关联现有高亮，或提供原文版本和字符位置")
        source = self.store.get_version(document_id, int(fields["version"]))
        if source is None:
            raise LookupError("所选资料版本不存在")
        start, end, quote = int(fields["start"]), int(fields["end"]), str(fields["quote"])
        if end <= start or end > len(source["body"]):
            raise ValueError("摘录位置超出原文范围")
        if source["body"][start:end] != quote:
            raise ValueError("摘录内容与所选资料版本不一致")
        return {"notebook_id": None, "excerpt_id": None,
                "title": fields.get("title") or source["title"],
                "version": int(fields["version"]), "digest": fields.get("digest") or source["digest"],
                "quote": quote, "start": start, "end": end}

    @staticmethod
    def _excerpt_columns(excerpt):
        if excerpt is None:
            return (None,) * 8
        return tuple(excerpt.get(key) for key in (
            "notebook_id", "excerpt_id", "title", "version", "digest", "quote", "start", "end"
        ))

    def _read(self, conn, comparison_id):
        row = conn.execute("SELECT * FROM source_comparisons WHERE id=?", (comparison_id,)).fetchone()
        if row is None:
            return None
        result = self._summary(conn, row)
        result["sources"] = [self._format_source(source) for source in conn.execute(
            "SELECT * FROM source_comparison_sources WHERE comparison_id=? ORDER BY position,document_id",
            (comparison_id,),
        )]
        cells = {(cell["dimension_id"], cell["document_id"]): cell for cell in conn.execute(
            "SELECT * FROM source_comparison_cells WHERE comparison_id=?", (comparison_id,)
        )}
        dimensions = []
        for dimension in conn.execute(
            "SELECT * FROM source_comparison_dimensions WHERE comparison_id=? ORDER BY position,id",
            (comparison_id,),
        ):
            dimensions.append({
                "id": dimension["id"], "name": dimension["name"], "position": dimension["position"],
                "cells": {
                    source["document_id"]: self._format_cell(
                        cells.get((dimension["id"], source["document_id"])),
                        dimension["id"], source["document_id"],
                    ) for source in result["sources"]
                },
            })
        result["dimensions"] = dimensions
        return result

    def _summary(self, conn, row):
        item = dict(row)
        item["source_count"] = conn.execute(
            "SELECT COUNT(*) FROM source_comparison_sources WHERE comparison_id=?", (item["id"],)
        ).fetchone()[0]
        item["dimension_count"] = conn.execute(
            "SELECT COUNT(*) FROM source_comparison_dimensions WHERE comparison_id=?", (item["id"],)
        ).fetchone()[0]
        return item

    @staticmethod
    def _format_source(row):
        item = dict(row)
        item["source_url"] = "/?" + urlencode({"document_id": item["document_id"], "read": "1"})
        return item

    @staticmethod
    def _format_cell(row, dimension_id=None, document_id=None):
        if row is None:
            return {"dimension_id": dimension_id, "document_id": document_id,
                    "text": "", "excerpt": None, "updated_at": None}
        item = dict(row)
        return {"dimension_id": item["dimension_id"], "document_id": item["document_id"],
                "text": item["text"], "excerpt": SourceComparisons._cell_excerpt(item),
                "updated_at": item["updated_at"]}

    @staticmethod
    def _cell_excerpt(row):
        if row["excerpt_quote"] is None:
            return None
        return {
            "notebook_id": row["notebook_id"], "excerpt_id": row["excerpt_id"],
            "document_id": row["document_id"], "title": row["excerpt_title"],
            "version": row["excerpt_version"], "digest": row["excerpt_digest"],
            "quote": row["excerpt_quote"], "start": row["excerpt_start"],
            "end": row["excerpt_end"],
            "source_url": "/?" + urlencode({
                "document_id": row["document_id"], "read": "1",
                "version": row["excerpt_version"], "start": row["excerpt_start"],
                "end": row["excerpt_end"],
            }),
        }

    @staticmethod
    def _set_dimension_order(conn, comparison_id, dimension_ids):
        conn.execute("UPDATE source_comparison_dimensions SET position=position+1000 WHERE comparison_id=?",
                     (comparison_id,))
        conn.executemany("UPDATE source_comparison_dimensions SET position=? WHERE id=?",
                         ((position, item_id) for position, item_id in enumerate(dimension_ids)))

    @classmethod
    def _clean_dimensions(cls, names):
        cleaned = [cls._clean_name(name) for name in names]
        if not cleaned:
            raise ValueError("至少需要一个比较维度")
        if len(cleaned) != len(set(cleaned)):
            raise ValueError("比较维度名称不能重复")
        if len(cleaned) > 16:
            raise ValueError("比较维度最多为 16 个")
        return cleaned

    @staticmethod
    def _clean_name(name):
        clean_name = str(name or "").strip()
        if not clean_name:
            raise ValueError("比较维度名称不可为空白")
        if len(clean_name) > 80:
            raise ValueError("比较维度名称不能超过 80 个字符")
        return clean_name


def create_router(store, comparisons):
    router = APIRouter()

    @router.get("/api/source-comparisons")
    def list_source_comparisons():
        return comparisons.list()

    @router.post("/api/source-comparisons", status_code=201)
    def create_source_comparison(value: SourceComparisonCreate):
        try:
            return comparisons.create(value.title, value.document_ids, value.dimensions)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/api/source-comparisons/highlights")
    def list_comparison_highlights(document_id: str | None = Query(default=None, max_length=64)):
        if document_id and store.get(document_id) is None:
            raise HTTPException(404, "来源资料不存在")
        return comparisons.highlights_for(document_id)

    @router.get("/api/source-comparisons/{comparison_id}")
    def get_source_comparison(comparison_id: str):
        result = comparisons.get(comparison_id)
        if result is None:
            raise HTTPException(404, "对照表不存在")
        return result

    @router.patch("/api/source-comparisons/{comparison_id}")
    def rename_source_comparison(comparison_id: str, value: ComparisonTitleUpdate):
        try:
            result = comparisons.update_title(comparison_id, value.title)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "对照表不存在")
        return result

    @router.post("/api/source-comparisons/{comparison_id}/dimensions", status_code=201)
    def add_comparison_dimension(comparison_id: str, value: DimensionCreate):
        try:
            return comparisons.add_dimension(comparison_id, value.name)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.put("/api/source-comparisons/{comparison_id}/dimensions/order")
    def reorder_comparison_dimensions(comparison_id: str, value: DimensionOrder):
        try:
            result = comparisons.reorder_dimensions(comparison_id, value.dimension_ids)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "对照表不存在")
        return result

    @router.patch("/api/source-comparisons/{comparison_id}/dimensions/{dimension_id}")
    def update_comparison_dimension(comparison_id: str, dimension_id: str, value: DimensionUpdate):
        try:
            result = comparisons.update_dimension(comparison_id, dimension_id, value.name, value.position)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "比较维度不存在")
        return result

    @router.delete("/api/source-comparisons/{comparison_id}/dimensions/{dimension_id}", status_code=204)
    def delete_comparison_dimension(comparison_id: str, dimension_id: str):
        if not comparisons.delete_dimension(comparison_id, dimension_id):
            raise HTTPException(404, "比较维度不存在")

    @router.patch("/api/source-comparisons/{comparison_id}/cells/{dimension_id}/{document_id}")
    def update_comparison_cell(comparison_id: str, dimension_id: str, document_id: str, value: CellUpdate):
        try:
            result = comparisons.update_cell(comparison_id, dimension_id, document_id,
                                             value.model_dump(exclude_unset=True))
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "对照表、维度或来源资料不存在")
        return result

    return router


__all__ = ["SourceComparisons", "create_router"]
