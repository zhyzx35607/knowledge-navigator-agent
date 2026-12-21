from __future__ import annotations

import json
import os
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from knowledge_navigator_agent.bilingual_reader import (
    BilingualReader,
    TranslationFailure,
)
from knowledge_navigator_agent.reading_progress import split_paragraphs
from knowledge_navigator_agent.reading_quiz import QuizService
from knowledge_navigator_agent.reading_quiz import create_router as create_reading_quiz_router
from knowledge_navigator_agent.reading_history import ReadingHistory
from knowledge_navigator_agent.reading_history import create_router as create_reading_history_router
from knowledge_navigator_agent.comparison_reading import ComparisonReading
from knowledge_navigator_agent.comparison_reading import create_router as create_comparison_reading_router
from knowledge_navigator_agent.cross_source_lookup import lookup_sources
from knowledge_navigator_agent.concept_map import ConceptMaps, create_router
from knowledge_navigator_agent.evidence_collections import EvidenceCollections
from knowledge_navigator_agent.evidence_collections import (
    create_router as create_evidence_collection_router,
)
from knowledge_navigator_agent.highlight_notebook import (
    create_router as create_highlight_notebook_router,
)
from knowledge_navigator_agent.reading_queue import ReadingQueue
from knowledge_navigator_agent.reading_queue import (
    create_router as create_reading_queue_router,
)
from knowledge_navigator_agent.reading_notes import ReadingNotes, create_router as create_reading_notes_router
from knowledge_navigator_agent.reading_glossary import ReadingGlossary, create_router as create_reading_glossary_router
from knowledge_navigator_agent.reading_export import ReadingExport, create_router as create_reading_export_router
from knowledge_navigator_agent.reading_summary import (
    ReadingSummaries,
    create_router as create_reading_summary_router,
)
from knowledge_navigator_agent.source_glossary import Glossaries
from knowledge_navigator_agent.source_glossary import (
    create_router as create_source_glossary_router,
)
from knowledge_navigator_agent.source_mindmap import SourceMindmaps
from knowledge_navigator_agent.source_mindmap import (
    create_router as create_source_mindmap_router,
)
from knowledge_navigator_agent.source_comparison import (
    SourceComparisons,
    create_router as create_source_comparison_router,
)
from knowledge_navigator_agent.parallel_reading import (
    ParallelReading,
    create_router as create_parallel_reading_router,
)

from .agent import AgentFailure, run_agent
from .exporting import answer_markdown, tree_export
from .flashcards import Flashcards
from .importing import MAX_REQUEST_BYTES, MAX_SOURCE_PATH_LENGTH, ImportBatch, decode_files, validate_source_path
from .model import ModelClient, ModelConfig, ModelFailure
from .note_links import find_heading, parse_note_links
from .offline_reading_pack import build_offline_reading_pack
from .protocol import InvalidResult, Proposal, validate_result
from .query_planner import EntityConstraint, QueryIntent
from .quote_board import QuoteBoards
from .reading_trails import ReadingTrails
from .retrieval import RetrievalFailure, Retriever
from .store import UNCHANGED, Store
from .verification import conflicts


class Search(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=400)
    document_ids: list[str] | None = Field(default=None, max_length=200)
    entry_ids: list[str] | None = Field(default=None, max_length=20)
    collection_ids: list[str] | None = Field(default=None, max_length=100)
    retrieval_method: Literal["bm25", "hybrid", "fusion", "graph", "dense"] = "bm25"
    parent_research_id: str | None = Field(default=None, max_length=64)
    mode: Literal["local", "model"] = "local"


class OfflineReadingPackInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_ids: list[str] = Field(min_length=1, max_length=200)

    @field_validator("document_ids")
    @classmethod
    def unique_document_ids(cls, document_ids: list[str]) -> list[str]:
        if any(not document_id.strip() for document_id in document_ids):
            raise ValueError("文档 ID 不可为空")
        if len(set(document_ids)) != len(document_ids):
            raise ValueError("文档 ID 不可重复")
        return document_ids


class CrossSourceLookupInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    query: str = Field(min_length=1, max_length=200)
    current_document_id: str = Field(min_length=1, max_length=64)
    scope: Literal["all", "project", "collection"] = "all"
    entry_ids: list[str] | None = Field(default=None, max_length=20)
    collection_id: str | None = Field(default=None, max_length=64)
    include_keyword: bool = False
    limit: int = Field(default=20, ge=1, le=50)


class DocumentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=80000)
    entry_ids: list[str] = Field(default_factory=list, max_length=20)
    expected_version: int | None = Field(default=None, ge=0)
    collection_id: str | None = Field(default=None, max_length=64)
    source_path: str | None = Field(default=None, max_length=MAX_SOURCE_PATH_LENGTH)

    @field_validator("source_path")
    @classmethod
    def valid_source_path(cls, source_path: str | None) -> str | None:
        return validate_source_path(source_path)


class ReadingProgressInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    current_paragraph_id: str | None = Field(default=None, max_length=32)
    read_paragraph_ids: list[str] = Field(default_factory=list, max_length=40000)


class SourceFavoriteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    document_id: str = Field(min_length=1, max_length=64)


class CollectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=80)


class GraphEntity(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=120)
    entity_type: str | None = Field(default=None, max_length=80)


class GraphQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entities: list[GraphEntity] = Field(min_length=1, max_length=20)
    allowed_relations: list[str] = Field(default_factory=lambda: ["co_occurs"], max_length=20)
    document_ids: list[str] = Field(min_length=1, max_length=200)
    max_hops: int = Field(default=2, ge=0, le=8)
    limit: int = Field(default=20, ge=1, le=100)
    require_evidence: bool = True


class ReadingTrailStepInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str | None = Field(default=None, max_length=64)
    document_id: str = Field(min_length=1, max_length=64)
    question: str = Field(default="", max_length=1000)
    notes: str = Field(default="", max_length=4000)


class ReadingTrailInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)
    steps: list[ReadingTrailStepInput] = Field(min_length=1, max_length=50)


class ReadingTrailCompletionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    completed: bool


class FlashcardInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str = Field(min_length=1, max_length=500)
    answer: str = Field(min_length=1, max_length=4000)
    passage: str = Field(min_length=1, max_length=4000)
    source_title: str | None = Field(default=None, max_length=500)
    source_version: int | None = Field(default=None, ge=1)
    source_locator: dict[str, Any] | None = None
    tags: list[str] = Field(default_factory=list, max_length=20)
    start: int | None = Field(default=None, ge=0, le=80000)
    end: int | None = Field(default=None, ge=0, le=80000)
    paragraph_id: str | None = Field(default=None, max_length=32)
    source_document_id: str | None = Field(default=None, max_length=64)
    document_id: str | None = Field(default=None, max_length=64)
    trail_id: str | None = Field(default=None, max_length=64)
    trail_step_id: str | None = Field(default=None, max_length=64)
    set_id: str | None = Field(default=None, max_length=64)


class FlashcardSetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)


class FlashcardUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str | None = Field(default=None, min_length=1, max_length=500)
    answer: str | None = Field(default=None, min_length=1, max_length=4000)
    passage: str | None = Field(default=None, min_length=1, max_length=4000)
    tags: list[str] | None = Field(default=None, max_length=20)
    set_id: str | None = Field(default=None, max_length=64)


class FlashcardReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confidence: Literal["again", "hard", "good", "easy", "known", "fuzzy", "unknown"]


class TrailFlashcardGenerationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    step_ids: list[str] | None = Field(default=None, max_length=50)


class BilingualTranslationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_language: str = Field(min_length=1, max_length=64)
    paragraph_ids: list[str] | None = None


class BilingualCorrectionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target_language: str = Field(min_length=1, max_length=64)
    translation: str = Field(min_length=1)


class QuoteBoardInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=120)


class QuoteSaveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    citation_id: str = Field(min_length=1, max_length=200)
    document_id: str = Field(min_length=1, max_length=64)
    annotation: str = Field(default="", max_length=4000)
    tags: list[str] = Field(default_factory=list, max_length=20)


class QuoteUpdateInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    annotation: str | None = Field(default=None, max_length=4000)
    tags: list[str] | None = Field(default=None, max_length=20)
    position: int | None = Field(default=None, ge=0, le=500)


def _best_passage(body: str, question: str) -> str:
    paragraphs = [item.strip() for item in re.split(r"\n\s*\n", body) if item.strip()]
    if not paragraphs:
        return body[:4000]
    terms = re.findall(r"[a-z0-9]+", question.lower())
    cjk = "".join(re.findall(r"[\u3400-\u9fff]", question))
    terms.extend(cjk[index:index + 2] for index in range(max(0, len(cjk) - 1)))
    if not terms:
        return paragraphs[0][:4000]
    best = max(paragraphs, key=lambda paragraph: sum(paragraph.lower().count(term) for term in terms))
    return best[:4000]


def create_app(db_path=None, model_client=None, embedding_client=None):
    store = Store(Path(db_path or os.getenv("KNOWLEDGE_DB", "data/knowledge.sqlite3")))
    trails = ReadingTrails(store)
    flashcards = Flashcards(store)
    quote_boards = QuoteBoards(store)
    evidence_collections = EvidenceCollections(store)
    reading_queue = ReadingQueue(store)
    reading_history = ReadingHistory(store)
    reading_notes = ReadingNotes(store)
    reading_glossary = ReadingGlossary(store)
    reading_export = ReadingExport(store, reading_notes)
    reading_summaries = ReadingSummaries(store, reading_notes)
    reading_quizzes = QuizService(store)
    concept_maps = ConceptMaps(store)
    source_mindmaps = SourceMindmaps(store)
    source_glossaries = Glossaries(store)
    comparisons = ComparisonReading(store)
    source_comparisons = SourceComparisons(store, evidence_collections)
    parallel_reading = ParallelReading(store)
    model = model_client or ModelClient(ModelConfig.from_env())
    bilingual = BilingualReader(store, model)
    retriever = Retriever(store, embedding_client)

    @asynccontextmanager
    async def lifespan(app):
        store.initialize()
        bilingual.initialize()
        trails.initialize()
        flashcards.initialize()
        quote_boards.initialize()
        evidence_collections.initialize()
        reading_queue.initialize()
        reading_history.initialize()
        reading_notes.initialize()
        reading_glossary.initialize()
        reading_summaries.initialize()
        reading_quizzes.initialize()
        concept_maps.initialize()
        source_mindmaps.initialize()
        source_glossaries.initialize()
        comparisons.initialize()
        source_comparisons.initialize()
        parallel_reading.initialize()
        yield

    app = FastAPI(title="知径 · Knowledge Navigator", version="2.0.0", lifespan=lifespan)
    app.state.store, app.state.model, app.state.retriever, app.state.trails = store, model, retriever, trails
    app.state.flashcards = flashcards
    app.state.quote_boards = quote_boards
    app.state.evidence_collections = evidence_collections
    app.state.highlight_notebooks = evidence_collections
    app.state.reading_queue = reading_queue
    app.state.reading_history = reading_history
    app.state.reading_notes = reading_notes
    app.state.reading_glossary = reading_glossary
    app.state.reading_export = reading_export
    app.state.reading_summaries = reading_summaries
    app.state.reading_quizzes = reading_quizzes
    app.state.concept_maps = concept_maps
    app.state.source_mindmaps = source_mindmaps
    app.state.source_glossaries = source_glossaries
    app.state.comparisons = comparisons
    app.state.source_comparisons = source_comparisons
    app.state.parallel_reading = parallel_reading
    app.include_router(create_router(store, model, concept_maps))
    app.include_router(create_reading_queue_router(reading_queue, store))
    app.include_router(create_reading_history_router(reading_history))
    app.include_router(create_reading_notes_router(reading_notes))
    app.include_router(create_reading_glossary_router(reading_glossary, model))
    app.include_router(create_reading_export_router(reading_export))
    app.include_router(create_reading_summary_router(reading_summaries))
    app.include_router(create_reading_quiz_router(reading_quizzes))
    app.include_router(create_source_mindmap_router(store, model, source_mindmaps))
    app.include_router(create_source_glossary_router(store, model, source_glossaries))
    app.include_router(create_evidence_collection_router(store, evidence_collections))
    app.include_router(create_highlight_notebook_router(store, evidence_collections))
    app.include_router(create_comparison_reading_router(store, comparisons))
    app.include_router(create_source_comparison_router(store, source_comparisons))
    app.include_router(create_parallel_reading_router(store, parallel_reading))

    @app.get("/api/quote-boards")
    def quote_board_list():
        return quote_boards.list()

    @app.post("/api/quote-boards", status_code=201)
    def create_quote_board(value: QuoteBoardInput):
        title = value.title.strip()
        if not title:
            raise HTTPException(422, "主题名称不可为空白")
        try:
            return quote_boards.create(title)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/quote-boards/{board_id}")
    def quote_board(board_id: str):
        result = quote_boards.get(board_id)
        if result is None:
            raise HTTPException(404, "引文看板不存在")
        return result

    @app.post("/api/quote-boards/{board_id}/quotes", status_code=201)
    def save_board_quote(board_id: str, value: QuoteSaveInput):
        # Citation IDs come from the server's indexed chunks. Resolve the exact
        # current text and offsets here so the client cannot alter source evidence.
        citation = store.read_chunks([value.citation_id], [value.document_id])
        if not citation:
            raise HTTPException(409, "原文片段已更新或不存在，请重新检索后保存")
        source = citation[0]
        try:
            result = quote_boards.add_quote(
                board_id,
                {key: source[key] for key in (
                    "citation_id", "document_id", "title", "version", "digest", "quote",
                    "start", "end", "parent_start", "parent_end", "parent_quote")},
                annotation=value.annotation,
                tags=value.tags,
            )
            return JSONResponse(status_code=200 if result["duplicate"] else 201, content=result)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.patch("/api/quote-boards/{board_id}/quotes/{quote_id}")
    def update_board_quote(board_id: str, quote_id: str, value: QuoteUpdateInput):
        fields = value.model_dump(exclude_unset=True)
        if not fields:
            raise HTTPException(422, "请提供要修改的笔记、标签或顺序")
        try:
            result = quote_boards.update_quote(board_id, quote_id, fields)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if result is None:
            raise HTTPException(404, "看板中的引文不存在")
        return result

    @app.delete("/api/quote-boards/{board_id}/quotes/{quote_id}", status_code=204)
    def delete_board_quote(board_id: str, quote_id: str):
        if not quote_boards.delete_quote(board_id, quote_id):
            raise HTTPException(404, "看板中的引文不存在")

    @app.get("/api/quote-boards/{board_id}/export.md")
    def export_quote_board(board_id: str):
        try:
            content = quote_boards.export_markdown(board_id)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        if content is None:
            raise HTTPException(404, "引文看板不存在")
        return Response(content, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="study-pack-{board_id}.md"'})

    @app.get("/api/health")
    def health():
        return {"status": "ok", "model_configured": model.config.configured,
                "embedding_configured": retriever.embedding.config.configured,
                "default_mode": "local", "retrieval": "SQLite FTS5 / BM25 + dense + scoped graph RRF"}

    @app.post("/api/graph/query")
    def graph_query(value: GraphQuery):
        known_docs = {item["id"] for item in store.documents()}
        if not set(value.document_ids) <= known_docs:
            raise HTTPException(403, "检索范围包含不存在或不可访问的文档")
        intent = QueryIntent(tuple(EntityConstraint(item.name, item.entity_type) for item in value.entities),
                             tuple(value.allowed_relations), tuple(value.document_ids),
                             value.max_hops, value.limit, value.require_evidence)
        return store.plan_graph_query(intent)

    @app.get("/api/documents")
    def documents():
        return store.documents()

    @app.get("/api/documents/{document_id}/links")
    def document_links(document_id: str):
        all_documents = store.documents()
        document = next((item for item in all_documents if item["id"] == document_id), None)
        if document is None:
            raise HTTPException(404, "文档不存在")

        collection_id = document.get("collection_id")
        scoped_documents = [item for item in all_documents
                            if item.get("collection_id") == collection_id]
        documents_by_id = {item["id"]: item for item in scoped_documents}

        def enrich(source, link):
            target = next((item for item in scoped_documents
                           if item["id"] == link["target_document_id"]), None)
            heading = None
            if target is not None and link["fragment"]:
                heading = find_heading(target["body"], link["fragment"])
                if heading is None:
                    link = {**link, "status": "missing_heading"}
            return {
                **link,
                "source_document_id": source["id"],
                "source_title": source["title"],
                "source_path": source.get("source_path"),
                "source_version": source["version"],
                "source_digest": source["digest"],
                "target_source_path": (target.get("source_path") if target is not None
                                       else link["target_source_path"]),
                "target_version": target["version"] if target is not None else None,
                "target_digest": target["digest"] if target is not None else None,
                "target_candidates": [
                    {**candidate, "source_path": documents_by_id.get(candidate["id"], {}).get("source_path")}
                    for candidate in link["target_candidates"]
                ],
                "target_start": heading["start"] if heading is not None else None,
                "target_end": heading["end"] if heading is not None else None,
                "target_quote": (target["body"][heading["start"]:heading["end"]]
                                 if heading is not None else None),
                "target_heading": heading["title"] if heading is not None else None,
            }

        outgoing = [enrich(document, link) for link in parse_note_links(
            document.get("source_path"), document["body"], scoped_documents,
            collection_id=collection_id)]
        incoming = []
        for source in scoped_documents:
            if source["id"] == document_id:
                continue
            for link in parse_note_links(source.get("source_path"), source["body"], scoped_documents,
                                         collection_id=collection_id):
                if link["target_document_id"] == document_id:
                    incoming.append(enrich(source, link))
        return {
            "document_id": document["id"],
            "title": document["title"],
            "source_path": document.get("source_path"),
            "collection_id": collection_id,
            "outgoing": outgoing,
            "incoming": incoming,
        }

    @app.get("/api/favorites")
    def list_favorites():
        return store.favorites()

    @app.post("/api/favorites", status_code=201)
    def add_favorite(value: SourceFavoriteInput):
        favorite = store.favorite(value.document_id)
        if favorite is None:
            raise HTTPException(404, "文档不存在")
        return favorite

    @app.delete("/api/favorites/{document_id}", status_code=204)
    def remove_favorite(document_id: str):
        store.unfavorite(document_id)
        return Response(status_code=204)

    @app.post("/api/offline-reading-pack")
    def download_offline_reading_pack(value: OfflineReadingPackInput):
        selected_documents = []
        for document_id in value.document_ids:
            document = store.get(document_id)
            if document is None:
                raise HTTPException(403, "选择包含不存在或不可访问的文档")
            selected_documents.append({
                "id": document["id"],
                "title": document["title"],
                "body": document["body"],
                "imported_at": document.get("imported_at"),
                "source_url": document.get("source_url"),
            })
        archive = build_offline_reading_pack(selected_documents)
        return Response(
            archive,
            media_type="application/zip",
            headers={"Content-Disposition": 'attachment; filename="offline-reading-pack.zip"'},
        )

    def reading_progress(document_id):
        document = store.get(document_id)
        if document is None:
            raise HTTPException(404, "文档不存在")
        paragraph_ids = [item["id"] for item in split_paragraphs(document["body"])]
        return paragraph_ids

    @app.get("/api/reading-progress")
    def list_reading_progress():
        paragraph_ids_by_document = {
            document["id"]: [item["id"] for item in split_paragraphs(document["body"])]
            for document in store.documents()
        }
        return store.reading_progresses(paragraph_ids_by_document)

    @app.get("/api/reading-progress/{document_id}")
    def get_reading_progress(document_id: str):
        paragraph_ids = reading_progress(document_id)
        return store.reading_progress(document_id, paragraph_ids)

    @app.patch("/api/reading-progress/{document_id}")
    def update_reading_progress(document_id: str, value: ReadingProgressInput):
        paragraph_ids = reading_progress(document_id)
        changes = value.model_dump(exclude_unset=True)
        result = store.save_reading_progress(document_id, paragraph_ids, changes)
        if result is None:
            raise HTTPException(404, "文档不存在")
        if "current_paragraph_id" in changes:
            reading_history.update_position(document_id, result["current_paragraph_id"])
        return result

    @app.post("/api/reading-history/{document_id}/open")
    def record_reading_open(document_id: str):
        item = reading_history.record_open(document_id)
        if item is None:
            raise HTTPException(404, "文档不存在")
        return item

    @app.get("/api/bilingual/{document_id}")
    def bilingual_document(document_id: str, target_language: str = Query(default="Chinese", min_length=1, max_length=64)):
        try:
            return bilingual.get(document_id, target_language)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/bilingual/{document_id}/translate")
    async def translate_document(document_id: str, value: BilingualTranslationInput):
        try:
            return await bilingual.translate(document_id, value.target_language, value.paragraph_ids)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except (ModelFailure, TranslationFailure) as exc:
            raise HTTPException(502, str(exc)) from exc

    @app.put("/api/bilingual/{document_id}/paragraphs/{paragraph_id}")
    def correct_bilingual_paragraph(document_id: str, paragraph_id: str, value: BilingualCorrectionInput):
        try:
            return bilingual.correct(document_id, value.target_language, paragraph_id, value.translation)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/bilingual/{document_id}/export.md")
    def export_bilingual_document(document_id: str, target_language: str = Query(default="Chinese", min_length=1, max_length=64)):
        try:
            markdown = bilingual.export_markdown(document_id, target_language)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return Response(markdown, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": "attachment; filename=\"bilingual-reading.md\""})

    @app.get("/api/documents/{document_id}/versions")
    def document_versions(document_id: str):
        versions = store.versions(document_id)
        if not versions:
            raise HTTPException(404, "文档不存在")
        return versions

    @app.get("/api/documents/{document_id}/versions/{version}")
    def document_version(document_id: str, version: int):
        result = store.get_version(document_id, version)
        if result is None:
            raise HTTPException(404, "文档版本不存在")
        return result

    @app.get("/api/documents/{document_id}/diff")
    def document_diff(document_id: str, before: int, after: int):
        diff = store.version_diff(document_id, before, after)
        if diff is None:
            raise HTTPException(404, "文档版本不存在")
        return {"before": before, "after": after, "diff": diff}

    @app.get("/api/entries")
    def entries():
        return store.entries()

    @app.post("/api/cross-source-lookup")
    def cross_source_lookup(value: CrossSourceLookupInput):
        query = value.query.strip()
        if not query:
            raise HTTPException(422, "请输入要查找的词句")
        documents = store.documents()
        by_id = {item["id"]: item for item in documents}
        if value.current_document_id not in by_id:
            raise HTTPException(404, "当前资料不存在")
        scoped = documents
        if value.scope == "project":
            known_entries = {item["id"] for item in store.entries()}
            entry_ids = known_entries if value.entry_ids is None else set(value.entry_ids)
            if not entry_ids <= known_entries:
                raise HTTPException(403, "项目范围包含未知入口")
            scoped = [item for item in documents if set(item["entry_ids"]) & entry_ids]
        elif value.scope == "collection":
            known_collections = {item["id"] for item in store.collections()} | {"unfiled"}
            if value.collection_id not in known_collections:
                raise HTTPException(422, "请选择有效的知识集合")
            scoped = [item for item in documents
                      if (item["collection_id"] or "unfiled") == value.collection_id]
        source_ids = [item["id"] for item in scoped if item["id"] != value.current_document_id]
        matches = lookup_sources(store, query, source_ids, value.current_document_id,
                                 include_keyword=value.include_keyword, limit=value.limit)
        return {"query": query, "scope": value.scope, "searched_document_count": len(source_ids),
                **matches}

    def save(document_id, value):
        if not value.title.strip() or not value.body.strip():
            raise HTTPException(422, "标题和正文不可为空白")
        try:
            return store.put(document_id, value.title.strip(), value.body.strip(),
                             value.entry_ids, value.expected_version,
                             value.collection_id if "collection_id" in value.model_fields_set else UNCHANGED,
                             source_path=value.source_path if "source_path" in value.model_fields_set else UNCHANGED)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/documents", status_code=201)
    def create_document(value: DocumentInput):
        return save(uuid.uuid4().hex, value)

    @app.put("/api/documents/{document_id}")
    def update_document(document_id: str, value: DocumentInput):
        if not store.get(document_id):
            raise HTTPException(404, "文档不存在")
        return save(document_id, value)

    @app.delete("/api/documents/{document_id}", status_code=204)
    def delete_document(document_id: str):
        if not store.delete(document_id):
            raise HTTPException(404, "文档不存在")

    @app.get("/api/collections")
    def collections():
        return store.collections()

    def save_collection(value, collection_id=None):
        if not value.name.strip():
            raise HTTPException(422, "集合名称不可为空白")
        try:
            return store.save_collection(value.name.strip(), collection_id)
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.post("/api/collections", status_code=201)
    def create_collection(value: CollectionInput):
        return save_collection(value)

    @app.put("/api/collections/{collection_id}")
    def rename_collection(collection_id: str, value: CollectionInput):
        if collection_id not in {item["id"] for item in store.collections()}:
            raise HTTPException(404, "集合不存在")
        return save_collection(value, collection_id)

    @app.delete("/api/collections/{collection_id}", status_code=204)
    def delete_collection(collection_id: str):
        if not store.delete_collection(collection_id):
            raise HTTPException(404, "集合不存在")

    @app.get("/api/trails")
    def reading_trails():
        return trails.list()

    @app.post("/api/trails", status_code=201)
    def create_reading_trail(value: ReadingTrailInput):
        title = value.title.strip()
        if not title:
            raise HTTPException(422, "阅读路径名称不可为空白")
        try:
            return trails.create(title, value.steps)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc

    @app.get("/api/trails/{trail_id}")
    def reading_trail(trail_id: str):
        trail = trails.get(trail_id)
        if trail is None:
            raise HTTPException(404, "阅读路径不存在")
        return trail

    @app.put("/api/trails/{trail_id}")
    def update_reading_trail(trail_id: str, value: ReadingTrailInput):
        title = value.title.strip()
        if not title:
            raise HTTPException(422, "阅读路径名称不可为空白")
        try:
            trail = trails.update(trail_id, title, value.steps)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if trail is None:
            raise HTTPException(404, "阅读路径不存在")
        return trail

    @app.patch("/api/trails/{trail_id}/steps/{step_id}")
    def complete_reading_trail_step(trail_id: str, step_id: str, value: ReadingTrailCompletionInput):
        try:
            trail = trails.complete_step(trail_id, step_id, value.completed)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        if trail is None:
            raise HTTPException(404, "阅读路径不存在")
        return trail

    @app.delete("/api/trails/{trail_id}", status_code=204)
    def delete_reading_trail(trail_id: str):
        if not trails.delete(trail_id):
            raise HTTPException(404, "阅读路径不存在")

    @app.get("/api/flashcard-sets")
    def list_flashcard_sets():
        return flashcards.sets()

    @app.post("/api/flashcard-sets", status_code=201)
    def create_flashcard_set(value: FlashcardSetInput):
        try:
            return flashcards.create_set(value.title)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/flashcards")
    def list_flashcards(set_id: str | None = None, unmastered: bool = False):
        if unmastered:
            return flashcards.unmastered(set_id=set_id)
        return flashcards.list(set_id=set_id)

    @app.post("/api/flashcards", status_code=201)
    def create_flashcard(value: FlashcardInput):
        payload = value.model_dump(exclude_none=True)
        source_id = payload.pop("source_document_id", None) or payload.pop("document_id", None)
        if not source_id:
            raise HTTPException(422, "卡片必须关联一份来源资料")
        payload["source_document_id"] = source_id
        try:
            return flashcards.create(payload)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/flashcards/from-trail/{trail_id}", status_code=201)
    def generate_flashcards_from_trail(trail_id: str, value: TrailFlashcardGenerationInput):
        trail = trails.get(trail_id)
        if trail is None:
            raise HTTPException(404, "阅读路径不存在")
        selected = set(value.step_ids) if value.step_ids is not None else None
        if selected is not None and not selected <= {step["id"] for step in trail["steps"]}:
            raise HTTPException(404, "阅读步骤不存在")
        generated = []
        for step in trail["steps"]:
            if selected is not None and step["id"] not in selected:
                continue
            document = store.get(step["document_id"])
            if document is None:
                raise HTTPException(404, f"阅读路径来源资料不存在：{step['document_id']}")
            passage = _best_passage(document["body"], step["question"])
            prompt = step["question"].strip()[:500] or f"{document['title']} 的核心内容是什么？"
            answer = step.get("notes", "").strip() or passage
            generated.append({"prompt": prompt, "answer": answer, "passage": passage,
                              "source_document_id": document["id"], "trail_id": trail_id,
                              "trail_step_id": step["id"]})
        if not generated:
            raise HTTPException(422, "请选择至少一个阅读步骤")
        try:
            return flashcards.create_many(generated)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/flashcards/due")
    def due_flashcards(limit: int | None = None, set_id: str | None = None):
        if limit is not None and not 1 <= limit <= 100:
            raise HTTPException(422, "limit 必须介于 1 和 100 之间")
        due = flashcards.due(limit=limit, set_id=set_id)
        cards = flashcards.list(set_id=set_id)
        return {"cards": due, "due_count": len(due), "total_count": len(cards)}

    @app.get("/api/flashcards/stats")
    def flashcard_stats():
        return flashcards.stats()

    @app.get("/api/flashcards/export.md")
    def export_flashcards_markdown():
        return Response(flashcards.export_markdown(), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="flashcards.md"'})

    @app.get("/api/flashcards/export.csv")
    def export_flashcards_csv():
        return Response(flashcards.export_csv(), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="flashcards.csv"'})

    @app.get("/api/flashcards/{card_id}")
    def get_flashcard(card_id: str):
        card = flashcards.get(card_id)
        if card is None:
            raise HTTPException(404, "卡片不存在")
        return card

    @app.patch("/api/flashcards/{card_id}")
    def update_flashcard(card_id: str, value: FlashcardUpdate):
        fields = value.model_dump(exclude_unset=True)
        if not fields:
            raise HTTPException(422, "请提供要修改的卡片内容")
        try:
            card = flashcards.update(card_id, fields)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if card is None:
            raise HTTPException(404, "卡片不存在")
        return card

    @app.post("/api/flashcards/{card_id}/review")
    def review_flashcard(card_id: str, value: FlashcardReviewInput):
        try:
            confidence = {"known": "good", "fuzzy": "hard", "unknown": "again"}.get(
                value.confidence, value.confidence)
            card = flashcards.review(card_id, confidence)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        if card is None:
            raise HTTPException(404, "卡片不存在")
        return card

    @app.get("/api/trails/{trail_id}/export.md")
    def export_reading_trail(trail_id: str):
        content = trails.export_markdown(trail_id)
        if content is None:
            raise HTTPException(404, "阅读路径不存在")
        return Response(content, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="reading-trail-{trail_id}.md"'})

    @app.post("/api/documents/import", status_code=201)
    async def import_documents(request: Request):
        payload = bytearray()
        async for chunk in request.stream():
            payload.extend(chunk)
            if len(payload) > MAX_REQUEST_BYTES:
                raise HTTPException(413, "请求过大；整批未导入")
        try:
            batch = ImportBatch.model_validate_json(bytes(payload))
        except ValidationError as exc:
            raise HTTPException(422, "导入请求无效：每批 1–20 个文件，文件名最多 120 字符；整批未导入") from exc
        try:
            items = decode_files(batch.files)
            imported = store.import_documents(items, batch.collection_id, batch.entry_ids)
        except PermissionError as exc:
            raise HTTPException(403, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return {"imported": imported, "count": len(imported)}

    @app.post("/api/search")
    async def search(value: Search):
        if not value.query.strip():
            raise HTTPException(422, "请输入检索问题")
        documents = store.documents()
        known_docs = {item["id"] for item in documents}
        known_entries = store.entries()
        known_entry_ids = {item["id"] for item in known_entries}
        scope = list(dict.fromkeys(value.document_ids if value.document_ids is not None else sorted(known_docs)))
        entry_scope = set(value.entry_ids) if value.entry_ids is not None else known_entry_ids
        if not set(scope) <= known_docs:
            raise HTTPException(403, "检索范围包含不存在或不可访问的文档")
        if not entry_scope <= known_entry_ids:
            raise HTTPException(403, "请求包含白名单外的入口")
        continuation, previous, depth = None, None, 0
        if value.parent_research_id:
            previous = store.research(value.parent_research_id)
            if previous is None:
                raise HTTPException(404, "上一轮研究记录不存在")
            depth = store.research_depth(value.parent_research_id) + 1
            if depth > 4:
                raise HTTPException(409, "研究分支最多四层")
            if previous["evidence_status"] == "stale":
                raise HTTPException(409, "上一轮引用已过期，请先重新检索；旧证据不会注入续问")
            scope = [document_id for document_id in scope if document_id in previous["scope_document_ids"]]
            entry_scope &= set(previous.get("scope_entry_ids", []))
        if value.collection_ids is not None:
            known_collections = {item["id"] for item in store.collections()} | {"unfiled"}
            if not set(value.collection_ids) <= known_collections:
                raise HTTPException(403, "检索范围包含不存在的集合")
            collection_docs = {item["id"] for item in documents
                               if (item["collection_id"] or "unfiled") in value.collection_ids}
            scope = [document_id for document_id in scope if document_id in collection_docs]
        if previous:
            continuation = {"research_id": previous["research_id"], "query": previous["query"][:400],
                            "answer": previous.get("answer", "")[:1200]
                            if set(scope) == set(previous["scope_document_ids"]) else "",
                            "citations": [{"citation_id": item["citation_id"], "quote": item["quote"][:180]}
                                          for item in previous.get("citations", []) if item["document_id"] in scope][:3]}
        allowed = [item for item in known_entries if item["id"] in entry_scope]
        trace = [{"step": "scope", "detail": f"已限定 {len(scope)} 份文档、{len(allowed)} 个入口"}]
        if continuation:
            trace.append({"step": "context", "detail": "显式继续上一轮：注入有界公开上下文，文档与入口范围取交集",
                          "parent_research_id": value.parent_research_id,
                          "context_chars": len(json.dumps(continuation, ensure_ascii=False))})
        base = {"protocol_version": "1.1", "query": value.query, "mode": value.mode,
                "scope_document_ids": scope, "scope_collection_ids": value.collection_ids,
                "scope_entry_ids": sorted(entry_scope), "trace": trace,
                "parent_research_id": value.parent_research_id, "continuation_context": continuation,
                "research_depth": depth,
                "retrieval": {"requested": value.retrieval_method}}

        def recorded(result):
            response = {**base, **result}
            try:
                return {**response, **store.save_research(response)}
            except LookupError as exc:
                raise HTTPException(409, str(exc)) from exc

        if value.mode == "model":
            try:
                result = await run_agent(value.query, scope, allowed, store, model, trace, retriever,
                                         value.retrieval_method, continuation)
            except AgentFailure as exc:
                failure = recorded(exc.detail)
                raise HTTPException(502, failure) from exc
            return recorded(result)
        retrieval_query = value.query if not continuation else value.query + " " + continuation["query"][:180]
        try:
            evidence, retrieval = await retriever.search(retrieval_query, scope, value.retrieval_method)
        except RetrievalFailure as exc:
            failure = recorded({"status": "failed", "code": "retrieval_failure", "message": str(exc), "model_called": False})
            raise HTTPException(502, failure) from exc
        base["retrieval"] = retrieval
        base["conflicts"] = conflicts(evidence)
        trace.append({"step": "retrieve", "detail": f"{retrieval['path']} 命中 {len(evidence)} 个片段",
                      "input": {"query": retrieval_query}, "tool_ms": retrieval["elapsed_ms"], "retrieval": retrieval})
        if not evidence:
            return recorded({"status": "not_found", "answer": "所选文档内没有检索到证据，请调整关键词或范围。",
                    "citations": [], "entries": [], "model_called": False})
        linked = {entry for item in evidence for entry in item["entry_ids"]}
        proposal = Proposal(answer="本地检索找到了以下原文片段。未调用语言模型，请结合来源阅读。",
                            citation_ids=[item["citation_id"] for item in evidence],
                            entry_ids=sorted(linked & entry_scope))
        try:
            result = validate_result(proposal, evidence, scope, allowed, store)
        except InvalidResult as exc:
            failure = recorded({"status": "failed", "code": "invalid_result", "message": str(exc), "model_called": False})
            raise HTTPException(409, failure) from exc
        trace.append({"step": "validate", "detail": "引用版本、原文、文档范围和入口白名单校验通过"})
        return recorded({**result, "status": "matched", "model_called": False})

    @app.get("/api/research")
    def research_records():
        return store.research_records()

    @app.get("/api/research/{record_id}")
    def research(record_id: str):
        record = store.research(record_id)
        if record is None:
            raise HTTPException(404, "研究记录不存在")
        return record

    @app.get("/api/research/{record_id}/answer.md")
    def export_research_answer(record_id: str, request: Request):
        record = store.research(record_id)
        if record is None:
            raise HTTPException(404, "研究记录不存在")
        content = answer_markdown(record, str(request.base_url))
        filename_id = re.sub(r"[^A-Za-z0-9_-]", "_", record_id)
        return Response(content, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f'attachment; filename="answer-{filename_id}.md"'})

    @app.get("/api/research/{record_id}/tree")
    def research_tree(record_id: str):
        tree = store.research_tree(record_id)
        if tree is None:
            raise HTTPException(404, "研究记录不存在")
        return tree

    @app.get("/api/research/{record_id}/export")
    def export_research(record_id: str, format: Literal["md", "json", "html"] = "md"):
        tree = research_tree(record_id)
        content = tree_export(tree, format, record_id=record_id)
        types = {"md": "text/markdown", "json": "application/json", "html": "text/html"}
        return Response(content, media_type=types[format],
                        headers={"Content-Disposition": f'attachment; filename="research-{record_id}.{format}"'})

    @app.delete("/api/research/{record_id}", status_code=204)
    def delete_research(record_id: str):
        try:
            if not store.delete_research(record_id):
                raise HTTPException(404, "研究记录不存在")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.get("/api/workspace/{entry_id}")
    def workspace(entry_id: str):
        entry = next((item for item in store.entries() if item["id"] == entry_id), None)
        if not entry:
            raise HTTPException(404, "入口不在服务器白名单中")
        return {"entry": entry, "documents": [item for item in store.documents()
                                             if entry_id in item["entry_ids"]]}

    static = Path(__file__).with_name("static")
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/")
    @app.get("/workspace/{entry_id}")
    def home(entry_id: str | None = None, document_id: str | None = None):
        if entry_id and entry_id not in {item["id"] for item in store.entries()}:
            raise HTTPException(404, "入口不存在")
        if document_id and not store.get(document_id):
            raise HTTPException(404, "文档不存在")
        return FileResponse(static / "index.html")

    return app


app = create_app()
