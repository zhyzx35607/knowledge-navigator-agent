"""Topic folders for exact, source-linked reading excerpts."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import unicodedata
import uuid
from datetime import datetime, timezone
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field


def _now():
    return datetime.now(timezone.utc).isoformat()


class ExcerptInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(min_length=1, max_length=64)
    version: int | None = Field(default=None, ge=1)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=1)
    quote: str | None = Field(default=None, min_length=1, max_length=80000)
    citation_id: str | None = Field(default=None, max_length=200)
    note: str = Field(default="", max_length=4000)


class ExcerptUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    note: str | None = Field(default=None, max_length=4000)
    position: int | None = Field(default=None, ge=0, le=500)


class EvidenceCollections:
    """Persist excerpts independently from search sessions, with source locators."""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS evidence_collections (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS collected_excerpts (
                    id TEXT PRIMARY KEY,
                    collection_id TEXT NOT NULL REFERENCES evidence_collections(id) ON DELETE CASCADE,
                    source_document_id TEXT NOT NULL,
                    source_title TEXT NOT NULL,
                    citation_id TEXT NOT NULL DEFAULT '',
                    version INTEGER NOT NULL,
                    digest TEXT NOT NULL,
                    quote TEXT NOT NULL,
                    context TEXT NOT NULL DEFAULT '',
                    start INTEGER NOT NULL,
                    end INTEGER NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    excerpt_key TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(collection_id, source_document_id, excerpt_key)
                );
                CREATE INDEX IF NOT EXISTS collected_excerpts_order
                    ON collected_excerpts(collection_id, position, created_at);
                CREATE INDEX IF NOT EXISTS collected_excerpts_source
                    ON collected_excerpts(collection_id, source_document_id);
            """)

    def create(self, name):
        name = str(name or "").strip()
        if not name:
            raise ValueError("资料夹名称不可为空白")
        now, collection_id = _now(), uuid.uuid4().hex
        try:
            with self.store.connection() as conn:
                conn.execute("INSERT INTO evidence_collections VALUES (?,?,?,?)",
                             (collection_id, name, now, now))
                return self._summary(conn, collection_id)
        except sqlite3.IntegrityError as exc:
            raise ValueError("已存在同名资料夹") from exc

    def list(self):
        with self.store.connection() as conn:
            rows = conn.execute("""SELECT c.*,COUNT(e.id) AS excerpt_count
                FROM evidence_collections c LEFT JOIN collected_excerpts e ON e.collection_id=c.id
                GROUP BY c.id ORDER BY c.created_at,c.id""")
            return [dict(row) for row in rows]

    def get(self, collection_id, source_document_id=None, query=None):
        with self.store.connection() as conn:
            row = conn.execute("SELECT * FROM evidence_collections WHERE id=?", (collection_id,)).fetchone()
            if row is None:
                return None
            collection = dict(row)
            sql = "SELECT * FROM collected_excerpts WHERE collection_id=?"
            args = [collection_id]
            if source_document_id:
                sql += " AND source_document_id=?"
                args.append(source_document_id)
            if query:
                sql += " AND (quote LIKE ? OR note LIKE ? OR source_title LIKE ?)"
                pattern = f"%{query}%"
                args.extend([pattern] * 3)
            sql += " ORDER BY position,created_at,id"
            collection["excerpts"] = [self._excerpt(item) for item in conn.execute(sql, args)]
            collection["excerpt_count"] = conn.execute(
                "SELECT COUNT(*) FROM collected_excerpts WHERE collection_id=?", (collection_id,)
            ).fetchone()[0]
            return collection

    def add(self, collection_id, source):
        quote = str(source["quote"])
        normalized = " ".join(unicodedata.normalize("NFKC", quote).split())
        # Location participates in the key so a repeated sentence elsewhere remains distinct.
        key = hashlib.sha256(f"{source['version']}:{source['start']}:{source['end']}:{normalized}".encode()).hexdigest()
        now, excerpt_id = _now(), uuid.uuid4().hex
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM evidence_collections WHERE id=?", (collection_id,)).fetchone():
                raise LookupError("资料夹不存在")
            duplicate = conn.execute("""SELECT id FROM collected_excerpts
                WHERE collection_id=? AND source_document_id=? AND excerpt_key=?""",
                (collection_id, source["document_id"], key)).fetchone()
            if duplicate:
                return {"excerpt": self._read(conn, duplicate["id"]), "duplicate": True}
            position = conn.execute("SELECT COUNT(*) FROM collected_excerpts WHERE collection_id=?",
                                    (collection_id,)).fetchone()[0]
            conn.execute("""INSERT INTO collected_excerpts
                (id,collection_id,source_document_id,source_title,citation_id,version,digest,
                 quote,context,start,end,note,excerpt_key,position,created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                excerpt_id, collection_id, source["document_id"], source["title"],
                source.get("citation_id", ""), source["version"], source["digest"], quote,
                source.get("context", ""), source["start"], source["end"],
                str(source.get("note", "") or "").strip(), key, position, now))
            conn.execute("UPDATE evidence_collections SET updated_at=? WHERE id=?", (now, collection_id))
            return {"excerpt": self._read(conn, excerpt_id), "duplicate": False}

    def update(self, collection_id, excerpt_id, fields):
        if set(fields) - {"note", "position"}:
            raise ValueError("只可修改个人笔记和摘录顺序")
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM collected_excerpts WHERE id=? AND collection_id=?",
                               (excerpt_id, collection_id)).fetchone()
            if row is None:
                return None
            if "note" in fields:
                conn.execute("UPDATE collected_excerpts SET note=? WHERE id=?",
                             (str(fields["note"] or "").strip(), excerpt_id))
            if "position" in fields:
                self._reorder(conn, collection_id, excerpt_id, fields["position"])
            conn.execute("UPDATE evidence_collections SET updated_at=? WHERE id=?", (_now(), collection_id))
            return self._read(conn, excerpt_id)

    def delete(self, collection_id, excerpt_id):
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT position FROM collected_excerpts WHERE id=? AND collection_id=?",
                               (excerpt_id, collection_id)).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM collected_excerpts WHERE id=?", (excerpt_id,))
            conn.execute("UPDATE collected_excerpts SET position=position-1 WHERE collection_id=? AND position>?",
                         (collection_id, row["position"]))
            conn.execute("UPDATE evidence_collections SET updated_at=? WHERE id=?", (_now(), collection_id))
            return True

    def export_markdown(self, collection_id):
        collection = self.get(collection_id)
        if collection is None:
            return None
        lines = [f"# {self._heading(collection['name'])}", "", "## 摘录", ""]
        sources = {}
        for index, item in enumerate(collection["excerpts"], 1):
            sources.setdefault(item["source_document_id"], item)
            lines.extend([f"### {index}. {self._heading(item['source_title'])}", "", "**原文摘录**", ""])
            lines.extend(self._blockquote(item["quote"]))
            lines.append("")
            lines.extend(["**个人笔记**", ""])
            lines.extend(self._blockquote(item["note"] or "（暂无笔记）"))
            lines.extend(["", f"来源：[打开原文]({item['source_url']}) · 版本 {item['version']} · 字符 {item['start']}–{item['end']}", ""])
            if item["context"] and item["context"] != item["quote"]:
                lines.extend(["<details>", "<summary>保存时的上下文</summary>", ""])
                lines.extend(self._blockquote(item["context"]))
                lines.extend(["", "</details>", ""])
        lines.extend(["## 来源索引", ""])
        for item in sources.values():
            lines.append(f"- [{self._inline(item['source_title'])}]({item['source_url']})")
        lines.append("")
        return "\n".join(lines)

    @staticmethod
    def _summary(conn, collection_id):
        row = conn.execute("SELECT * FROM evidence_collections WHERE id=?", (collection_id,)).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["excerpt_count"] = conn.execute(
            "SELECT COUNT(*) FROM collected_excerpts WHERE collection_id=?", (collection_id,)
        ).fetchone()[0]
        return item

    def _read(self, conn, excerpt_id):
        row = conn.execute("SELECT * FROM collected_excerpts WHERE id=?", (excerpt_id,)).fetchone()
        return self._excerpt(row) if row else None

    @staticmethod
    def _excerpt(row):
        item = dict(row)
        item.update({"document_id": item["source_document_id"], "title": item["source_title"],
                     "annotation": item["note"], "parent_quote": item["context"],
                     "excerpt_id": item["id"]})
        item["source_url"] = "/?" + urlencode({
            "document_id": item["source_document_id"], "read": "1", "version": item["version"],
            "start": item["start"], "end": item["end"], "citation_id": item["citation_id"]})
        return item

    @staticmethod
    def _reorder(conn, collection_id, excerpt_id, position):
        rows = conn.execute("SELECT id FROM collected_excerpts WHERE collection_id=? ORDER BY position,created_at,id",
                            (collection_id,)).fetchall()
        ids = [row["id"] for row in rows]
        ids.remove(excerpt_id)
        ids.insert(max(0, min(int(position), len(ids))), excerpt_id)
        conn.execute("UPDATE collected_excerpts SET position=position+? WHERE collection_id=?",
                     (len(ids) + 1, collection_id))
        conn.executemany("UPDATE collected_excerpts SET position=? WHERE id=?",
                         ((index, item_id) for index, item_id in enumerate(ids)))

    @staticmethod
    def _heading(value):
        return " ".join(str(value).replace("\n", " ").split()).replace("#", "\\#")

    @staticmethod
    def _inline(value):
        value = " ".join(str(value).split())
        return value.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")

    @classmethod
    def _blockquote(cls, value):
        return ["> " + line for line in str(value).splitlines() or [""]]


def create_router(store, collections):
    router = APIRouter()

    @router.get("/api/evidence-collections")
    def list_evidence_collections():
        return collections.list()

    @router.post("/api/evidence-collections", status_code=201)
    def create_evidence_collection(value: "CollectionInput"):
        try:
            return collections.create(value.name)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @router.get("/api/evidence-collections/{collection_id}")
    def get_evidence_collection(collection_id: str,
                                source_document_id: str | None = Query(default=None, max_length=64),
                                q: str | None = Query(default=None, max_length=200)):
        result = collections.get(collection_id, source_document_id, q)
        if result is None:
            raise HTTPException(404, "资料夹不存在")
        return result

    @router.post("/api/evidence-collections/{collection_id}/excerpts", status_code=201)
    def add_evidence_excerpt(collection_id: str, value: ExcerptInput):
        try:
            if value.citation_id:
                matches = store.read_chunks([value.citation_id], [value.document_id])
                if not matches:
                    raise HTTPException(409, "原文片段已更新或不存在，请重新定位后保存")
                source = matches[0]
                if value.quote is not None and value.quote != source["quote"]:
                    raise HTTPException(409, "所选文字与当前原文不一致，请重新定位后保存")
                if value.start is not None and value.start != source["start"]:
                    raise HTTPException(409, "摘录位置与当前原文不一致，请重新定位后保存")
                if value.end is not None and value.end != source["end"]:
                    raise HTTPException(409, "摘录位置与当前原文不一致，请重新定位后保存")
                source = {"document_id": source["document_id"], "title": source["title"],
                          "citation_id": source["citation_id"], "version": source["version"],
                          "digest": source["digest"], "quote": source["quote"],
                          "start": source["start"], "end": source["end"],
                          "context": source["parent_quote"], "note": value.note}
            else:
                if value.start is None or value.end is None or value.quote is None:
                    raise HTTPException(422, "请提供原文位置和所选文字，或使用检索结果中的 citation_id")
                source = store.get_version(value.document_id, value.version) if value.version else store.get(value.document_id)
                if source is None:
                    raise HTTPException(404, "来源资料或指定版本不存在")
                version = source["version"]
                codepoints = list(source["body"])
                if value.end <= value.start or value.end > len(codepoints):
                    raise HTTPException(422, "所选文字的位置超出原文范围")
                exact = "".join(codepoints[value.start:value.end])
                if exact != value.quote:
                    raise HTTPException(409, "所选文字与指定版本的原文不一致，请刷新原文后重试")
                parent_start = source["body"].rfind("\n\n", 0, value.start)
                parent_start = 0 if parent_start < 0 else parent_start + 2
                parent_end = source["body"].find("\n\n", value.end)
                parent_end = len(source["body"]) if parent_end < 0 else parent_end
                context = source["body"][parent_start:parent_end]
                source = {"document_id": value.document_id, "title": source["title"],
                          "citation_id": "", "version": version, "digest": source["digest"],
                          "quote": exact, "start": value.start, "end": value.end,
                          "context": context, "note": value.note}
            result = collections.add(collection_id, source)
            return Response(
                content=json.dumps(result, ensure_ascii=False),
                media_type="application/json",
                status_code=200 if result["duplicate"] else 201,
            )
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @router.patch("/api/evidence-collections/{collection_id}/excerpts/{excerpt_id}")
    def update_evidence_excerpt(collection_id: str, excerpt_id: str, value: ExcerptUpdate):
        fields = value.model_dump(exclude_unset=True)
        if not fields:
            raise HTTPException(422, "请提供要修改的个人笔记或顺序")
        try:
            result = collections.update(collection_id, excerpt_id, fields)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, "摘录顺序无效") from exc
        if result is None:
            raise HTTPException(404, "资料夹中的摘录不存在")
        return result

    @router.delete("/api/evidence-collections/{collection_id}/excerpts/{excerpt_id}", status_code=204)
    def delete_evidence_excerpt(collection_id: str, excerpt_id: str):
        if not collections.delete(collection_id, excerpt_id):
            raise HTTPException(404, "资料夹中的摘录不存在")

    @router.get("/api/evidence-collections/{collection_id}/export.md")
    def export_evidence_collection(collection_id: str):
        content = collections.export_markdown(collection_id)
        if content is None:
            raise HTTPException(404, "资料夹不存在")
        return Response(content, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="evidence-collection-{collection_id}.md"'})

    return router


class CollectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)


__all__ = ["EvidenceCollections", "create_router"]
