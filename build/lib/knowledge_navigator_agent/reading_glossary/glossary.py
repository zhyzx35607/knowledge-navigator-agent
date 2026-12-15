"""SQLite-backed personal glossary entries anchored to passages in saved sources."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator

from knowledge_navigator_agent.reading_notes.notes import ReadingNotes, SourceChangedError
from navigator.model import ModelFailure


class GlossaryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: str = Field(min_length=1, max_length=120)
    explanation: str = Field(min_length=1, max_length=8000)
    document_id: str = Field(min_length=1, max_length=64)
    quote: str = Field(min_length=1, max_length=20000)
    source_version: int = Field(ge=1)
    source_digest: str = Field(min_length=1, max_length=128)
    paragraph_id: str | None = Field(default=None, max_length=32)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)


class GlossaryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: str = Field(min_length=1, max_length=120)
    document_id: str = Field(min_length=1, max_length=64)
    quote: str = Field(min_length=1, max_length=20000)
    source_version: int = Field(ge=1)
    source_digest: str = Field(min_length=1, max_length=128)
    paragraph_id: str | None = Field(default=None, max_length=32)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)


class GlossaryEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    term: str | None = Field(default=None, min_length=1, max_length=120)
    explanation: str | None = Field(default=None, min_length=1, max_length=8000)

    @model_validator(mode="after")
    def require_an_update(self):
        if self.term is None and self.explanation is None:
            raise ValueError("请填写术语名称或解释")
        return self


class ReadingGlossary:
    """Persist editable explanations and their verifiable source locations."""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS reading_glossary (
                id TEXT PRIMARY KEY,
                term TEXT NOT NULL,
                explanation TEXT NOT NULL,
                document_id TEXT NOT NULL,
                source_title TEXT NOT NULL,
                quote TEXT NOT NULL,
                paragraph_id TEXT,
                start INTEGER,
                end INTEGER,
                source_version INTEGER NOT NULL,
                source_digest TEXT NOT NULL,
                context_before TEXT NOT NULL DEFAULT '',
                context_after TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS reading_glossary_source "
                         "ON reading_glossary(document_id,updated_at)")

    def list(self, query: str | None = None, document_id: str | None = None) -> list[dict]:
        clauses, values = [], []
        if document_id:
            clauses.append("g.document_id=?")
            values.append(document_id)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        with self.store.connection() as conn:
            rows = conn.execute(f"""SELECT g.*,COALESCE(d.title,g.source_title) AS document_title,
                    d.body AS current_body,d.version AS current_version,d.digest AS current_digest
                FROM reading_glossary g LEFT JOIN documents d ON d.id=g.document_id{where}
                ORDER BY g.updated_at DESC,g.created_at DESC,g.id""", values).fetchall()
        items = [self._item(dict(row)) for row in rows]
        needle = (query or "").strip().casefold()
        if needle:
            items = [item for item in items if needle in "\n".join(
                (item["term"], item["explanation"], item["quote"], item["document_title"])
            ).casefold()]
        return items

    def get(self, entry_id: str) -> dict | None:
        with self.store.connection() as conn:
            row = conn.execute("""SELECT g.*,COALESCE(d.title,g.source_title) AS document_title,
                    d.body AS current_body,d.version AS current_version,d.digest AS current_digest
                FROM reading_glossary g LEFT JOIN documents d ON d.id=g.document_id WHERE g.id=?""",
                               (entry_id,)).fetchone()
        return self._item(dict(row)) if row else None

    def create(self, value: GlossaryCreate | dict) -> dict:
        data = value.model_dump() if isinstance(value, GlossaryCreate) else GlossaryCreate.model_validate(value).model_dump()
        term, explanation = data["term"].strip(), data["explanation"].strip()
        if not term or not explanation:
            raise ValueError("请填写术语名称和解释")

        entry_id, now = uuid.uuid4().hex, self._now()
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM documents WHERE id=?", (data["document_id"],)).fetchone()
            if row is None:
                raise LookupError("来源资料不存在")
            source = dict(row)
            self._verify_source(data, source)
            paragraph_id, start, end = ReadingNotes._anchor(
                source["body"], data["quote"], data["paragraph_id"], data["start"], data["end"]
            )
            before = source["body"][max(0, start - 100):start] if start is not None else ""
            after = source["body"][end:end + 100] if end is not None else ""
            conn.execute("""INSERT INTO reading_glossary
                (id,term,explanation,document_id,source_title,quote,paragraph_id,start,end,
                 source_version,source_digest,context_before,context_after,created_at,updated_at)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
                entry_id, term, explanation, source["id"], source["title"], data["quote"],
                paragraph_id, start, end, source["version"], source["digest"], before, after, now, now,
            ))
        return self.get(entry_id)

    def update(self, entry_id: str, term: str | None = None,
               explanation: str | None = None) -> dict | None:
        if term is None and explanation is None:
            raise ValueError("请填写术语名称或解释")
        fields, values = [], []
        if term is not None:
            term = term.strip()
            if not term:
                raise ValueError("术语名称不能为空")
            fields.append("term=?")
            values.append(term)
        if explanation is not None:
            explanation = explanation.strip()
            if not explanation:
                raise ValueError("术语解释不能为空")
            fields.append("explanation=?")
            values.append(explanation)
        fields.append("updated_at=?")
        values.extend((self._now(), entry_id))
        with self.store.connection() as conn:
            changed = conn.execute(f"UPDATE reading_glossary SET {','.join(fields)} WHERE id=?", values).rowcount
        return self.get(entry_id) if changed else None

    def delete(self, entry_id: str) -> bool:
        with self.store.connection() as conn:
            return conn.execute("DELETE FROM reading_glossary WHERE id=?", (entry_id,)).rowcount > 0

    def draft(self, value: GlossaryDraft | dict) -> tuple[dict, dict, str]:
        data = value.model_dump() if isinstance(value, GlossaryDraft) else GlossaryDraft.model_validate(value).model_dump()
        source, paragraph_id, _, _ = self._selection(data)
        spans = ReadingNotes._paragraph_spans(source["body"])
        paragraph = next((item for item in spans if item["id"] == paragraph_id), None)
        context = source["body"][paragraph["start"]:paragraph["end"]] if paragraph else data["quote"]
        return source, data, context

    def _selection(self, data: dict) -> tuple[dict, str | None, int | None, int | None]:
        with self.store.connection() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id=?", (data["document_id"],)).fetchone()
        if row is None:
            raise LookupError("来源资料不存在")
        source = dict(row)
        self._verify_source(data, source)
        paragraph_id, start, end = ReadingNotes._anchor(
            source["body"], data["quote"], data.get("paragraph_id"), data.get("start"), data.get("end")
        )
        return source, paragraph_id, start, end

    @staticmethod
    def _verify_source(data: dict, source: dict):
        if data["source_version"] != source["version"] or data["source_digest"] != source["digest"]:
            raise SourceChangedError("原文已更新，请重新打开资料后再选择术语")

    def _item(self, row: dict) -> dict:
        location = ReadingNotes._resolve_location(row)
        params = {"document_id": row["document_id"], "read": "1"}
        if location["location_valid"]:
            version = row["current_version"] if location["location_updated"] else row["source_version"]
            params["version"] = str(version)
            if location["paragraph_id"]:
                params["paragraph_id"] = location["paragraph_id"]
            if location["start"] is not None:
                params["start"] = str(location["start"])
                params["end"] = str(location["end"])
        else:
            params["location_valid"] = "0"
        return {
            "id": row["id"],
            "term": row["term"],
            "explanation": row["explanation"],
            "document_id": row["document_id"],
            "document_title": row["document_title"],
            "quote": row["quote"],
            "paragraph_id": location["paragraph_id"],
            "start": location["start"],
            "end": location["end"],
            "source_version": row["source_version"],
            "source_digest": row["source_digest"],
            "location_valid": location["location_valid"],
            "location_updated": location["location_updated"],
            "reader_url": "/?" + urlencode(params),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()


def create_router(glossary: ReadingGlossary, model) -> APIRouter:
    router = APIRouter(prefix="/api/reading-glossary", tags=["reading glossary"])

    @router.get("")
    def list_entries(query: str | None = Query(default=None, max_length=200),
                     document_id: str | None = Query(default=None, max_length=64)):
        return glossary.list(query=query, document_id=document_id)

    @router.post("", status_code=201)
    def create_entry(value: GlossaryCreate):
        try:
            return glossary.create(value)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except SourceChangedError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc

    @router.post("/draft")
    async def draft_entry(value: GlossaryDraft):
        if model is None or not model.config.configured:
            raise HTTPException(503, "尚未配置模型服务")
        try:
            source, data, context = glossary.draft(value)
            result = await model.next_action([
                {"role": "system", "content": (
                    "你是专业资料阅读助手。只依据给出的资料段落，解释用户选中的术语；"
                    "不确定的信息要说明，不要补造资料没有支持的结论。用简体中文写一段简洁解释，"
                    "保留用户给出的术语名称。仅返回 JSON：{\"explanation\":\"...\"}。"
                )},
                {"role": "user", "content": (
                    f"术语：{data['term']}\n原文选区：{data['quote']}\n"
                    f"所在段落：{context}"
                )},
            ])
            explanation = result.get("explanation") if isinstance(result, dict) else None
            if not isinstance(explanation, str) or not explanation.strip() or len(explanation) > 8000:
                raise HTTPException(502, "模型未返回有效解释草稿，请重试或手动填写")
            return {"term": data["term"].strip(), "explanation": explanation.strip()}
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except SourceChangedError as exc:
            raise HTTPException(409, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except ModelFailure as exc:
            raise HTTPException(502, str(exc)) from exc

    @router.patch("/{entry_id}")
    def update_entry(entry_id: str, value: GlossaryEdit):
        try:
            item = glossary.update(entry_id, term=value.term, explanation=value.explanation)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if item is None:
            raise HTTPException(404, "术语卡不存在")
        return item

    @router.delete("/{entry_id}", status_code=204)
    def delete_entry(entry_id: str):
        if not glossary.delete(entry_id):
            raise HTTPException(404, "术语卡不存在")
        return Response(status_code=204)

    return router
