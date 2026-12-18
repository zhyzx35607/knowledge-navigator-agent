"""Chapter selection and model-backed source quiz generation endpoints."""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .generator import generate_source_quiz


class GenerateSourceQuizInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=64)
    chapter_id: str = Field(min_length=1, max_length=128)
    question_count: int = Field(ge=3, le=5)
    source_version: int = Field(ge=1)
    source_digest: str = Field(min_length=1, max_length=128)


def source_chapters(body: str) -> list[dict]:
    """Split a Markdown source into selectable heading sections."""
    headings = list(re.finditer(r"(?m)^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$", body))
    if not headings:
        return [{"id": "chapter-0-" + str(len(body)), "title": "资料全文", "start": 0, "end": len(body)}]

    chapters = []
    if body[:headings[0].start()].strip():
        chapters.append({
            "id": f"chapter-0-{headings[0].start()}",
            "title": "正文开篇",
            "start": 0,
            "end": headings[0].start(),
        })
    for index, heading in enumerate(headings):
        start = heading.start()
        end = headings[index + 1].start() if index + 1 < len(headings) else len(body)
        chapters.append({
            "id": f"chapter-{start}-{end}",
            "title": heading.group(2).strip(),
            "start": start,
            "end": end,
        })
    return chapters


def create_router(store, model) -> APIRouter:
    router = APIRouter(tags=["source-quizzes"])

    @router.get("/api/source-quizzes/{document_id}/chapters")
    def list_chapters(document_id: str):
        source = store.get(document_id)
        if source is None:
            raise HTTPException(404, "来源资料不存在")
        return {
            "document_id": document_id,
            "title": source["title"],
            "source_version": source["version"],
            "source_digest": source["digest"],
            "chapters": source_chapters(source["body"]),
        }

    @router.post("/api/source-quizzes/generate")
    async def generate(value: GenerateSourceQuizInput):
        source = store.get(value.document_id)
        if source is None:
            raise HTTPException(404, "来源资料不存在")
        if source["version"] != value.source_version or source["digest"] != value.source_digest:
            raise HTTPException(409, "原文已更新，请重新选择章节")
        chapter = next(
            (item for item in source_chapters(source["body"]) if item["id"] == value.chapter_id),
            None,
        )
        if chapter is None:
            raise HTTPException(400, "所选章节不存在，请重新打开资料")
        try:
            questions = await generate_source_quiz(model, source, chapter, value.question_count)
        except ValueError as error:
            raise HTTPException(502, str(error)) from error
        except Exception as error:
            from navigator.model import ModelFailure

            if isinstance(error, ModelFailure):
                raise HTTPException(503, str(error)) from error
            raise
        return {
            "document_id": source["id"],
            "source_title": source["title"],
            "source_version": source["version"],
            "source_digest": source["digest"],
            "chapter": chapter,
            "questions": questions,
        }

    return router
