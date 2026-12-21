"""日期与资料筛选后的 Markdown 学习记录导出。"""
from __future__ import annotations

import json
from datetime import date, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from knowledge_navigator_agent.reading_progress import split_paragraphs


class ReadingExport:
    """Combine recent reading, saved progress, and personal notes for export."""

    def __init__(self, store, notes):
        self.store = store
        self.notes = notes

    def list(self, from_date: date | None = None, to_date: date | None = None,
             document_id: str | None = None,
             source_base_url: str | None = None,
             from_at: datetime | None = None,
             before_at: datetime | None = None) -> list[dict]:
        if from_date and to_date and from_date > to_date:
            raise ValueError("开始日期不能晚于结束日期")

        conditions, values = [], []
        if from_at:
            conditions.append("julianday(r.opened_at)>=julianday(?)")
            values.append(from_at.isoformat())
        elif from_date:
            conditions.append("date(r.opened_at)>=date(?)")
            values.append(from_date.isoformat())
        if before_at:
            conditions.append("julianday(r.opened_at)<julianday(?)")
            values.append(before_at.isoformat())
        elif to_date:
            conditions.append("date(r.opened_at)<=date(?)")
            values.append(to_date.isoformat())
        if document_id:
            conditions.append("r.document_id=?")
            values.append(document_id)
        where = " WHERE " + " AND ".join(conditions) if conditions else ""

        with self.store.connection() as conn:
            rows = conn.execute(f"""SELECT r.document_id,r.opened_at,r.paragraph_id,
                    d.title,d.body,p.current_paragraph_id,p.read_paragraph_ids
                FROM recent_reading r JOIN documents d ON d.id=r.document_id
                LEFT JOIN reading_progress p ON p.document_id=r.document_id{where}
                ORDER BY r.opened_at DESC,d.title COLLATE NOCASE,r.document_id""", values).fetchall()

        notes_by_document: dict[str, list[dict]] = {}
        for note in self.notes.list():
            if note["note"].strip() or note["quote"].strip():
                notes_by_document.setdefault(note["document_id"], []).append(note)

        records = []
        for row in rows:
            paragraphs = split_paragraphs(row["body"])
            paragraph_ids = [item["id"] for item in paragraphs]
            read_ids = set(json.loads(row["read_paragraph_ids"] or "[]")) & set(paragraph_ids)
            current_paragraph_id = row["current_paragraph_id"] or row["paragraph_id"]
            current_number = (paragraph_ids.index(current_paragraph_id) + 1
                              if current_paragraph_id in paragraph_ids else None)
            records.append({
                "document_id": row["document_id"],
                "title": row["title"],
                "opened_at": row["opened_at"],
                "source_url": (source_base_url.rstrip("/") if source_base_url else "") + "/?" + urlencode({
                    "document_id": row["document_id"], "read": "1",
                }),
                "progress_percent": round(len(read_ids) * 100 / len(paragraph_ids)) if paragraph_ids else 0,
                "read_paragraph_count": len(read_ids),
                "paragraph_count": len(paragraph_ids),
                "current_paragraph_number": current_number,
                "notes": notes_by_document.get(row["document_id"], []),
            })
        return records

    def sources(self) -> list[dict]:
        """List every source with a saved reading-history entry."""
        with self.store.connection() as conn:
            rows = conn.execute("""SELECT r.document_id,d.title
                FROM recent_reading r JOIN documents d ON d.id=r.document_id
                ORDER BY r.opened_at DESC,d.title COLLATE NOCASE,r.document_id""").fetchall()
        return [{"document_id": row["document_id"], "title": row["title"]} for row in rows]

    def selected(self, document_ids: list[str], source_base_url: str | None = None) -> list[dict]:
        selected_ids = list(dict.fromkeys(document_ids))
        if not selected_ids:
            return []

        rows_by_id = {}
        with self.store.connection() as conn:
            for offset in range(0, len(selected_ids), 500):
                batch = selected_ids[offset:offset + 500]
                placeholders = ",".join("?" for _ in batch)
                rows = conn.execute(f"""SELECT d.id AS document_id,d.title,d.body,
                        p.current_paragraph_id,p.read_paragraph_ids
                    FROM documents d LEFT JOIN reading_progress p ON p.document_id=d.id
                    WHERE d.id IN ({placeholders})""", batch).fetchall()
                rows_by_id.update({row["document_id"]: row for row in rows})

        notes_by_document: dict[str, list[dict]] = {}
        for note in self.notes.list():
            if note["note"].strip() or note["quote"].strip():
                notes_by_document.setdefault(note["document_id"], []).append(note)

        records = []
        for document_id in selected_ids:
            row = rows_by_id.get(document_id)
            if row is None:
                continue
            paragraphs = split_paragraphs(row["body"])
            paragraph_ids = [item["id"] for item in paragraphs]
            read_ids = set(json.loads(row["read_paragraph_ids"] or "[]")) & set(paragraph_ids)
            current_paragraph_id = row["current_paragraph_id"]
            current_number = (paragraph_ids.index(current_paragraph_id) + 1
                              if current_paragraph_id in paragraph_ids else None)
            records.append({
                "document_id": document_id,
                "title": row["title"],
                "source_url": (source_base_url.rstrip("/") if source_base_url else "") + "/?" + urlencode({
                    "document_id": document_id, "read": "1",
                }),
                "progress_percent": round(len(read_ids) * 100 / len(paragraph_ids)) if paragraph_ids else 0,
                "read_paragraph_count": len(read_ids),
                "paragraph_count": len(paragraph_ids),
                "current_paragraph_number": current_number,
                "notes": notes_by_document.get(document_id, []),
            })
        return records

    def markdown(self, from_date: date | None = None, to_date: date | None = None,
                 document_id: str | None = None,
                 source_base_url: str | None = None,
                 from_at: datetime | None = None,
                 before_at: datetime | None = None) -> str:
        records = self.list(from_date, to_date, document_id, source_base_url,
                            from_at, before_at)
        lines = ["# 学习记录", ""]
        if from_date or to_date:
            lines.append(f"记录日期：{from_date.isoformat() if from_date else '不限'} 至 "
                         f"{to_date.isoformat() if to_date else '不限'}")
            lines.append("")
        if not records:
            return "\n".join([*lines, "没有符合条件的阅读记录。", ""])

        for record in records:
            title = _inline(record["title"])
            lines.extend([
                f"## {title}",
                "",
                f"- 来源：[打开《{title}》]({record['source_url']})",
                f"- 最后阅读：{record['opened_at']}",
                f"- 阅读进度：{record['progress_percent']}%（已读 "
                f"{record['read_paragraph_count']}/{record['paragraph_count']} 段）",
            ])
            if record["current_paragraph_number"]:
                lines.append(f"- 最近位置：第 {record['current_paragraph_number']} 段")
            lines.extend(["", "### 个人笔记", ""])
            if record["notes"]:
                for note in record["notes"]:
                    lines.extend([
                        f"> 摘录：{note['quote'].replace(chr(10), chr(10) + '> ')}",
                        "",
                    ])
                    if note["note"].strip():
                        lines.extend([note["note"].strip(), ""])
            else:
                lines.extend(["暂无个人笔记。", ""])
        return "\n".join(lines)

    def selected_markdown(self, document_ids: list[str],
                          source_base_url: str | None = None) -> str:
        records = self.selected(document_ids, source_base_url)
        lines = ["# 已选阅读清单", ""]
        if not records:
            return "\n".join([*lines, "没有可导出的已选资料。", ""])

        for record in records:
            title = _inline(record["title"])
            lines.extend([
                f"## {title}",
                "",
                f"- 来源：[打开《{title}》]({record['source_url']})",
                f"- 阅读进度：{record['progress_percent']}%（已读 "
                f"{record['read_paragraph_count']}/{record['paragraph_count']} 段）",
            ])
            if record["current_paragraph_number"]:
                lines.append(f"- 最近位置：第 {record['current_paragraph_number']} 段")
            lines.extend(["", "### 个人笔记", ""])
            if record["notes"]:
                for note in record["notes"]:
                    lines.extend([
                        f"> 摘录：{note['quote'].replace(chr(10), chr(10) + '> ')}",
                        "",
                    ])
                    if note["note"].strip():
                        lines.extend([note["note"].strip(), ""])
            else:
                lines.extend(["暂无个人笔记。", ""])
        return "\n".join(lines)


def create_router(reading_export: ReadingExport) -> APIRouter:
    router = APIRouter(prefix="/api/reading-export", tags=["学习记录导出"])

    @router.get("/sources")
    def list_reading_export_sources():
        return reading_export.sources()

    @router.get("")
    def list_reading_export(
        request: Request,
        from_date: date | None = Query(default=None),
        to_date: date | None = Query(default=None),
        from_at: datetime | None = Query(default=None),
        before_at: datetime | None = Query(default=None),
        document_id: str | None = Query(default=None, max_length=64),
    ):
        try:
            return reading_export.list(from_date, to_date, document_id,
                                       str(request.base_url).rstrip("/"), from_at, before_at)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get(".md")
    def export_reading_markdown(
        request: Request,
        from_date: date | None = Query(default=None),
        to_date: date | None = Query(default=None),
        from_at: datetime | None = Query(default=None),
        before_at: datetime | None = Query(default=None),
        document_id: str | None = Query(default=None, max_length=64),
    ):
        try:
            markdown = reading_export.markdown(from_date, to_date, document_id,
                                               str(request.base_url).rstrip("/"), from_at,
                                               before_at)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return Response(markdown, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="learning-record.md"'})

    @router.get("/selected.md")
    def export_selected_markdown(
        request: Request,
        document_ids: list[str] = Query(default=[]),
    ):
        markdown = reading_export.selected_markdown(
            document_ids, str(request.base_url).rstrip("/")
        )
        return Response(markdown, media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="selected-reading-list.md"'})

    return router


def _inline(value: str) -> str:
    return str(value).replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]").replace("\n", " ")


__all__ = ["ReadingExport", "create_router"]
