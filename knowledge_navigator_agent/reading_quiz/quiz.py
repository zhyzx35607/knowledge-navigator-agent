"""从阅读资料选段创建、完成并复习小测验。

测验题目和作答记录全部保存在应用的 SQLite ``Store`` 中。每道题都保存
选段中的原文位置，因此结果页可以直接回到阅读器复习出处。
"""
from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, model_validator

from knowledge_navigator_agent.reading_progress.paragraphs import split_paragraphs


class QuizQuestionInput(BaseModel):
    """一个题目的输入结构。

    ``correct_index`` 是从 0 开始的选项下标。为方便前端使用，也接受
    ``answer_index`` 或 ``correct_answer`` 作为同义字段。
    """

    model_config = ConfigDict(extra="allow", populate_by_name=True)

    prompt: str = Field(min_length=1, max_length=1000)
    options: list[str] = Field(min_length=2, max_length=8)
    correct_index: int | None = Field(default=None, ge=0, alias="answer_index")
    answer_index: int | None = Field(default=None, ge=0)
    correct_answer: int | None = Field(default=None, ge=0)
    explanation: str = Field(default="", max_length=4000)
    quote: str = Field(default="", max_length=20000)
    source_quote: str = Field(default="", max_length=20000)
    paragraph_id: str | None = Field(default=None, max_length=32)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def normalize(self):
        # Pydantic's alias keeps backwards compatibility with clients that use
        # answer_index while the canonical representation remains correct_index.
        index = self.correct_index
        if index is None:
            index = self.answer_index
        if index is None:
            index = self.correct_answer
        if index is None:
            raise ValueError("题目必须提供正确答案选项")
        self.correct_index = index
        self.options = [str(option).strip() for option in self.options]
        if any(not option for option in self.options):
            raise ValueError("选项内容不能为空")
        if index >= len(self.options):
            raise ValueError("正确答案选项超出范围")
        return self


class QuizCreateInput(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    document_id: str = Field(min_length=1, max_length=64)
    title: str = Field(default="阅读小测验", min_length=1, max_length=160)
    # ``selection`` is the canonical field; selected_text/quote are accepted by
    # the reader UI and older clients.
    selection: str | None = Field(default=None, max_length=20000)
    selected_text: str | None = Field(default=None, max_length=20000)
    quote: str | None = Field(default=None, max_length=20000)
    source_version: int | None = Field(default=None, ge=1)
    source_digest: str | None = Field(default=None, max_length=128)
    paragraph_id: str | None = Field(default=None, max_length=32)
    start: int | None = Field(default=None, ge=0)
    end: int | None = Field(default=None, ge=0)
    questions: list[QuizQuestionInput] = Field(default_factory=list, max_length=20)
    question_count: int = Field(default=3, ge=1, le=10)

    @model_validator(mode="after")
    def normalize_selection(self):
        if not self.selection:
            self.selection = self.selected_text or self.quote
        return self


class QuizAnswerInput(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    question_id: str = Field(min_length=1, max_length=64)
    selected_index: int | None = Field(default=None, ge=0, alias="answer_index")
    answer_index: int | None = Field(default=None, ge=0)
    answer: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def normalize_answer(self):
        selected = self.selected_index
        if selected is None:
            selected = self.answer_index
        if selected is None:
            selected = self.answer
        if selected is None:
            raise ValueError("请选择一个答案")
        self.selected_index = selected
        return self


class QuizService:
    """持久化阅读小测验并返回适合前端渲染的字典。"""

    def __init__(self, store):
        self.store = store

    def initialize(self):
        with self.store.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS reading_quizzes (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    source_title TEXT NOT NULL,
                    source_version INTEGER NOT NULL,
                    source_digest TEXT NOT NULL,
                    selection_quote TEXT NOT NULL,
                    selection_paragraph_id TEXT,
                    selection_start INTEGER,
                    selection_end INTEGER,
                    status TEXT NOT NULL DEFAULT 'in_progress'
                        CHECK(status IN ('in_progress','completed')),
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS reading_quiz_questions (
                    id TEXT PRIMARY KEY,
                    quiz_id TEXT NOT NULL REFERENCES reading_quizzes(id) ON DELETE CASCADE,
                    position INTEGER NOT NULL,
                    prompt TEXT NOT NULL,
                    options_json TEXT NOT NULL,
                    correct_index INTEGER NOT NULL,
                    explanation TEXT NOT NULL DEFAULT '',
                    quote TEXT NOT NULL,
                    paragraph_id TEXT,
                    start INTEGER,
                    end INTEGER,
                    UNIQUE(quiz_id, position)
                );
                CREATE TABLE IF NOT EXISTS reading_quiz_attempts (
                    id TEXT PRIMARY KEY,
                    quiz_id TEXT NOT NULL UNIQUE REFERENCES reading_quizzes(id) ON DELETE CASCADE,
                    status TEXT NOT NULL DEFAULT 'in_progress'
                        CHECK(status IN ('in_progress','completed')),
                    score INTEGER,
                    total INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS reading_quiz_answers (
                    attempt_id TEXT NOT NULL REFERENCES reading_quiz_attempts(id) ON DELETE CASCADE,
                    question_id TEXT NOT NULL REFERENCES reading_quiz_questions(id) ON DELETE CASCADE,
                    selected_index INTEGER NOT NULL,
                    correct INTEGER NOT NULL,
                    answered_at TEXT NOT NULL,
                    PRIMARY KEY(attempt_id, question_id)
                );
                CREATE INDEX IF NOT EXISTS reading_quizzes_document
                    ON reading_quizzes(document_id, created_at DESC);
                CREATE INDEX IF NOT EXISTS reading_quiz_questions_quiz
                    ON reading_quiz_questions(quiz_id, position);
                """
            )

    def create(self, value: QuizCreateInput | dict[str, Any]) -> dict:
        payload = value if isinstance(value, QuizCreateInput) else QuizCreateInput.model_validate(value)
        source = self.store.get(payload.document_id)
        if source is None:
            raise LookupError("来源资料不存在")
        if payload.source_version is not None and payload.source_version != source["version"]:
            raise ValueError("原文已更新，请重新打开资料后创建测验")
        if payload.source_digest and payload.source_digest != source["digest"]:
            raise ValueError("原文已更新，请重新打开资料后创建测验")

        body = source["body"]
        raw_selection = payload.selection if payload.selection is not None else body
        selection = raw_selection.strip()
        if not selection:
            raise ValueError("请选择一段原文")
        # Trim surrounding whitespace while keeping the browser's original
        # character offsets aligned with the saved source.
        trim_left = len(raw_selection) - len(raw_selection.lstrip())
        start = payload.start + trim_left if payload.start is not None else None
        if start is None:
            start = body.find(selection)
        if start < 0 or body[start:start + len(selection)] != selection:
            raise ValueError("所选内容不在当前资料中，请重新选择")
        end = start + len(selection)
        paragraph_id = self._paragraph_id(body, start)
        if payload.paragraph_id and payload.paragraph_id != paragraph_id:
            raise ValueError("所选段落与原文位置不一致，请重新选择原文")

        questions = payload.questions
        if not questions:
            questions = self._generate_questions(selection, payload.question_count)
        normalized = []
        next_search = start
        for question in questions:
            quote = (question.quote or question.source_quote or selection).strip()
            q_start = question.start
            if q_start is None:
                q_start = body.find(quote, next_search, end)
                if q_start < 0:
                    q_start = body.find(quote, start, end)
            if not quote or q_start < start or q_start < 0:
                raise ValueError("题目引用必须来自所选原文")
            q_end = question.end if question.end is not None else q_start + len(quote)
            if q_end <= q_start or q_end > end or body[q_start:q_end] != quote:
                raise ValueError("题目引用位置与所选原文不一致")
            q_paragraph = self._paragraph_id(body, q_start)
            if question.paragraph_id and question.paragraph_id != q_paragraph:
                raise ValueError("题目引用段落与原文位置不一致")
            next_search = q_end
            normalized.append(
                {
                    "prompt": question.prompt.strip(),
                    "options": question.options,
                    "correct_index": int(question.correct_index),
                    "explanation": question.explanation.strip()
                    or f"答案依据原文：{quote}",
                    "quote": quote,
                    "paragraph_id": q_paragraph,
                    "start": q_start,
                    "end": q_end,
                }
            )

        quiz_id = uuid.uuid4().hex
        attempt_id = uuid.uuid4().hex
        now = self._now()
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """INSERT INTO reading_quizzes
                (id,title,document_id,source_title,source_version,source_digest,
                 selection_quote,selection_paragraph_id,selection_start,selection_end,
                 status,created_at,completed_at)
                VALUES (?,?,?,?,?,?,?,?,?,?, 'in_progress',?,NULL)""",
                (
                    quiz_id,
                    payload.title.strip(),
                    source["id"],
                    source["title"],
                    source["version"],
                    source["digest"],
                    selection,
                    paragraph_id,
                    start,
                    end,
                    now,
                ),
            )
            for position, question in enumerate(normalized):
                conn.execute(
                    """INSERT INTO reading_quiz_questions
                    (id,quiz_id,position,prompt,options_json,correct_index,explanation,
                     quote,paragraph_id,start,end)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        uuid.uuid4().hex,
                        quiz_id,
                        position,
                        question["prompt"],
                        json.dumps(question["options"], ensure_ascii=False),
                        question["correct_index"],
                        question["explanation"],
                        question["quote"],
                        question["paragraph_id"],
                        question["start"],
                        question["end"],
                    ),
                )
            conn.execute(
                """INSERT INTO reading_quiz_attempts
                (id,quiz_id,status,score,total,created_at,completed_at)
                VALUES (?,?, 'in_progress',NULL,?,?,NULL)""",
                (attempt_id, quiz_id, len(normalized), now),
            )
        return self.get(quiz_id)

    def list(self, document_id: str | None = None) -> list[dict]:
        clauses, values = [], []
        if document_id:
            clauses.append("document_id=?")
            values.append(document_id)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.store.connection() as conn:
            ids = [row["id"] for row in conn.execute(
                f"SELECT id FROM reading_quizzes{where} ORDER BY created_at DESC,id", values
            )]
        return [self.get(quiz_id) for quiz_id in ids]

    def get(self, quiz_id: str, include_answers: bool = False) -> dict | None:
        with self.store.connection() as conn:
            quiz = conn.execute("SELECT * FROM reading_quizzes WHERE id=?", (quiz_id,)).fetchone()
            if quiz is None:
                return None
            questions = conn.execute(
                "SELECT * FROM reading_quiz_questions WHERE quiz_id=? ORDER BY position", (quiz_id,)
            ).fetchall()
            attempt = conn.execute(
                "SELECT * FROM reading_quiz_attempts WHERE quiz_id=?", (quiz_id,)
            ).fetchone()
            answers = {
                row["question_id"]: dict(row)
                for row in conn.execute(
                    "SELECT * FROM reading_quiz_answers WHERE attempt_id=?", (attempt["id"],)
                )
            } if attempt else {}
        return self._serialize(dict(quiz), questions, dict(attempt) if attempt else None, answers, include_answers)

    def answer(self, quiz_id: str, value: QuizAnswerInput | dict[str, Any]) -> dict:
        payload = value if isinstance(value, QuizAnswerInput) else QuizAnswerInput.model_validate(value)
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            quiz = conn.execute("SELECT * FROM reading_quizzes WHERE id=?", (quiz_id,)).fetchone()
            if quiz is None:
                raise LookupError("测验不存在")
            question = conn.execute(
                "SELECT * FROM reading_quiz_questions WHERE id=? AND quiz_id=?",
                (payload.question_id, quiz_id),
            ).fetchone()
            if question is None:
                raise LookupError("题目不存在")
            options = json.loads(question["options_json"])
            if payload.selected_index >= len(options):
                raise ValueError("答案选项超出范围")
            attempt = conn.execute("SELECT * FROM reading_quiz_attempts WHERE quiz_id=?", (quiz_id,)).fetchone()
            if attempt is None:
                raise LookupError("测验作答记录不存在")
            if attempt["status"] == "completed":
                raise ValueError("测验已提交，不能修改答案")
            correct = int(payload.selected_index == question["correct_index"])
            conn.execute(
                """INSERT INTO reading_quiz_answers
                (attempt_id,question_id,selected_index,correct,answered_at)
                VALUES (?,?,?,?,?) ON CONFLICT(attempt_id,question_id) DO UPDATE SET
                selected_index=excluded.selected_index,correct=excluded.correct,
                answered_at=excluded.answered_at""",
                (attempt["id"], payload.question_id, payload.selected_index, correct, self._now()),
            )
        # Return immediate feedback, including explanation and exact citation.
        answer = self.get(quiz_id, include_answers=True)
        item = next(item for item in answer["questions"] if item["id"] == payload.question_id)
        return {
            "quiz_id": quiz_id,
            "question_id": payload.question_id,
            "selected_index": payload.selected_index,
            "correct": bool(correct),
            "correct_index": item["correct_index"],
            "explanation": item["explanation"],
            "source": answer["source"],
            "answered_count": answer["answered_count"],
            "total": answer["total"],
        }

    def submit(self, quiz_id: str) -> dict:
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            quiz = conn.execute("SELECT * FROM reading_quizzes WHERE id=?", (quiz_id,)).fetchone()
            if quiz is None:
                raise LookupError("测验不存在")
            attempt = conn.execute("SELECT * FROM reading_quiz_attempts WHERE quiz_id=?", (quiz_id,)).fetchone()
            total = conn.execute("SELECT COUNT(*) FROM reading_quiz_questions WHERE quiz_id=?", (quiz_id,)).fetchone()[0]
            answered = conn.execute("SELECT COUNT(*) FROM reading_quiz_answers WHERE attempt_id=?", (attempt["id"],)).fetchone()[0]
            if answered < total:
                raise ValueError(f"请先完成全部题目（已答 {answered}/{total}）")
            correct = conn.execute(
                "SELECT COALESCE(SUM(correct),0) FROM reading_quiz_answers WHERE attempt_id=?", (attempt["id"],)
            ).fetchone()[0]
            score = round(correct / total * 100) if total else 0
            now = self._now()
            conn.execute(
                "UPDATE reading_quiz_attempts SET status='completed',score=?,completed_at=? WHERE id=?",
                (score, now, attempt["id"]),
            )
            conn.execute("UPDATE reading_quizzes SET status='completed',completed_at=? WHERE id=?", (now, quiz_id))
        return self.result(quiz_id)

    def redo(self, quiz_id: str) -> dict:
        """Reset a saved quiz's current attempt while keeping its questions."""
        now = self._now()
        with self.store.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            quiz = conn.execute("SELECT id FROM reading_quizzes WHERE id=?", (quiz_id,)).fetchone()
            if quiz is None:
                raise LookupError("测验不存在")
            attempt = conn.execute(
                "SELECT id FROM reading_quiz_attempts WHERE quiz_id=?", (quiz_id,)
            ).fetchone()
            if attempt is None:
                raise LookupError("测验作答记录不存在")
            conn.execute("DELETE FROM reading_quiz_answers WHERE attempt_id=?", (attempt["id"],))
            conn.execute(
                """UPDATE reading_quiz_attempts
                SET status='in_progress',score=NULL,total=(
                    SELECT COUNT(*) FROM reading_quiz_questions WHERE quiz_id=?
                ),created_at=?,completed_at=NULL WHERE id=?""",
                (quiz_id, now, attempt["id"]),
            )
            conn.execute(
                "UPDATE reading_quizzes SET status='in_progress',completed_at=NULL WHERE id=?",
                (quiz_id,),
            )
        return self.get(quiz_id)

    def result(self, quiz_id: str) -> dict:
        quiz = self.get(quiz_id, include_answers=True)
        if quiz is None:
            return None
        incorrect = [question for question in quiz["questions"] if question.get("answered") and not question["correct"]]
        return {
            "quiz_id": quiz["id"],
            "title": quiz["title"],
            "document_id": quiz["document_id"],
            "source": quiz["source"],
            "status": quiz["status"],
            "score": quiz["score"],
            "score_percent": quiz["score"],
            "correct_count": quiz["correct_count"],
            "answered_count": quiz["answered_count"],
            "total": quiz["total"],
            "questions": quiz["questions"],
            "incorrect": incorrect,
            "completed_at": quiz["completed_at"],
        }

    def _serialize(self, quiz: dict, rows, attempt: dict | None, answers: dict, include_answers: bool) -> dict:
        source = self._source(
            quiz["document_id"], quiz["source_title"], quiz["source_version"],
            quiz["selection_quote"], quiz["selection_paragraph_id"],
            quiz["selection_start"], quiz["selection_end"], quiz["source_digest"],
        )
        questions = []
        for row in rows:
            item = dict(row)
            answer = answers.get(item["id"])
            question_source = self._source(
                quiz["document_id"], quiz["source_title"], quiz["source_version"],
                item["quote"], item["paragraph_id"], item["start"], item["end"], quiz["source_digest"],
            )
            output = {
                "id": item["id"],
                "number": item["position"] + 1,
                "prompt": item["prompt"],
                "options": json.loads(item["options_json"]),
                "explanation": item["explanation"],
                "source": question_source,
                "answered": answer is not None,
                "selected_index": answer["selected_index"] if answer else None,
            }
            if include_answers:
                output.update({
                    "correct_index": item["correct_index"],
                    "correct": bool(answer["correct"]) if answer else None,
                })
            questions.append(output)
        correct_count = sum(1 for answer in answers.values() if answer["correct"])
        total = len(questions)
        score = attempt.get("score") if attempt else None
        if score is None and attempt and attempt.get("status") == "completed":
            score = round(correct_count / total * 100) if total else 0
        return {
            "id": quiz["id"],
            "quiz_id": quiz["id"],
            "title": quiz["title"],
            "document_id": quiz["document_id"],
            "source": source,
            "questions": questions,
            "status": attempt["status"] if attempt else quiz["status"],
            "score": score,
            "correct_count": correct_count,
            "answered_count": len(answers),
            "total": total,
            "created_at": quiz["created_at"],
            "completed_at": quiz["completed_at"],
        }

    @staticmethod
    def _source(document_id, title, version, quote, paragraph_id, start, end, digest):
        params = {"document_id": document_id, "read": "1"}
        if version is not None:
            params["version"] = str(version)
        if digest:
            params["source_digest"] = digest
        if paragraph_id:
            params["paragraph_id"] = paragraph_id
        if start is not None:
            params.update({"start": str(start), "end": str(end)})
        return {
            "document_id": document_id,
            "title": title,
            "quote": quote,
            "paragraph_id": paragraph_id,
            "start": start,
            "end": end,
            "version": version,
            "digest": digest,
            "reader_url": "/?" + urlencode(params),
        }

    @staticmethod
    def _paragraph_id(body: str, offset: int) -> str:
        cursor = 0
        for paragraph in split_paragraphs(body):
            start = body.find(paragraph["original"], cursor)
            end = start + len(paragraph["original"])
            if start <= offset <= end:
                return paragraph["id"]
            cursor = end
        return "p0001"

    @classmethod
    def _generate_questions(cls, selection: str, count: int) -> list[QuizQuestionInput]:
        # Chinese sentences usually have no space after punctuation, so split
        # on punctuation boundaries directly. Keep each citation as an exact
        # substring of the selected text.
        pieces = [piece.strip() for piece in re.split(r"(?<=[。！？!?；;])\s*|\n+", selection) if piece.strip()]
        if not pieces:
            pieces = [selection.strip()]
        questions = []
        for piece in pieces[:count]:
            sequence = re.search(
                r"先\s*(.+?)\s*[，,]\s*再\s*(.+?)(?:[。！？!?；;]|$)", piece
            )
            included = re.search(r"(.{1,40}?)包括\s*(.+?)(?:[。！？!?；;]|$)", piece)
            if sequence:
                first = sequence.group(1).strip(" ，,。；;\t\n")
                second = sequence.group(2).strip(" ，,。；;\t\n")
                options = cls._distinct_options(first, [second, f"先{second}，再{first}"])
                prompt = "根据原文，首先应该做什么？"
                explanation = f"原文写明先“{first}”，再“{second}”。"
                quote = first
            elif included:
                subject = included.group(1).strip()
                answer = included.group(2).strip(" ，,。；;\t\n")
                items = [part.strip() for part in re.split(r"[、，,和与]\s*", answer) if part.strip()]
                shortened = "、".join(items[:-1]) if len(items) > 1 else "原文未提到这些内容"
                reversed_items = "、".join(reversed(items))
                options = cls._distinct_options(answer, [shortened, reversed_items])
                prompt = f"根据原文，{subject}包括哪些内容？"
                explanation = f"原文列出的内容是：{answer}。"
                quote = answer
            else:
                answer = piece[:500]
                # Other sentences from the user's selection make better
                # distractors than generic, visibly false filler options.
                distractors = [other[:500] for other in pieces if other != piece]
                distractors.extend(["原文没有提到这一内容。", "原文建议忽略上述信息。"])
                options = cls._distinct_options(answer, distractors)
                prompt = "根据原文，以下哪项说法正确？"
                explanation = f"原文指出：“{answer}”"
                quote = answer
            questions.append(
                QuizQuestionInput(
                    prompt=prompt,
                    options=options,
                    correct_index=0,
                    explanation=explanation,
                    quote=quote,
                )
            )
        return questions

    @staticmethod
    def _distinct_options(answer: str, distractors: list[str]) -> list[str]:
        options = [answer]
        for option in distractors:
            option = option.strip()
            if option and option not in options:
                options.append(option)
            if len(options) == 3:
                break
        for fallback in ("原文没有提到这一内容。", "以上内容都不符合原文。"):
            if len(options) == 3:
                break
            if fallback not in options:
                options.append(fallback)
        return options

    @staticmethod
    def _now():
        return datetime.now(UTC).isoformat()


def create_router(quizzes: QuizService) -> APIRouter:
    """返回阅读页使用的测验 API 路由。"""
    router = APIRouter(tags=["reading-quiz"])

    def create(value: QuizCreateInput):
        try:
            return quizzes.create(value)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    def list_quizzes(document_id: str | None = Query(default=None)):
        return quizzes.list(document_id)

    def get(quiz_id: str):
        value = quizzes.get(quiz_id)
        if value is None:
            raise HTTPException(status_code=404, detail="测验不存在")
        return value

    def answer(quiz_id: str, value: QuizAnswerInput):
        try:
            return quizzes.answer(quiz_id, value)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    def submit(quiz_id: str):
        try:
            return quizzes.submit(quiz_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    def result(quiz_id: str):
        value = quizzes.result(quiz_id)
        if value is None:
            raise HTTPException(status_code=404, detail="测验不存在")
        if value["status"] != "completed":
            raise HTTPException(status_code=409, detail="测验尚未提交")
        return value

    def redo(quiz_id: str):
        try:
            return quizzes.redo(quiz_id)
        except LookupError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    # Keep both names so links from older reader builds continue to work.
    for prefix in ("/api/reading-quizzes", "/api/quizzes"):
        router.add_api_route(prefix, list_quizzes, methods=["GET"], name=f"list_{prefix.strip('/').replace('/', '_')}")
        router.add_api_route(prefix, create, methods=["POST"], status_code=201, name=f"create_{prefix.strip('/').replace('/', '_')}")
        router.add_api_route(prefix + "/{quiz_id}", get, methods=["GET"], name=f"get_{prefix.strip('/').replace('/', '_')}")
        router.add_api_route(prefix + "/{quiz_id}/answers", answer, methods=["POST"], name=f"answer_{prefix.strip('/').replace('/', '_')}")
        router.add_api_route(prefix + "/{quiz_id}/submit", submit, methods=["POST"], name=f"submit_{prefix.strip('/').replace('/', '_')}")
        router.add_api_route(prefix + "/{quiz_id}/result", result, methods=["GET"], name=f"result_{prefix.strip('/').replace('/', '_')}")
        router.add_api_route(prefix + "/{quiz_id}/review", result, methods=["GET"], name=f"review_{prefix.strip('/').replace('/', '_')}")
        router.add_api_route(prefix + "/{quiz_id}/redo", redo, methods=["POST"], name=f"redo_{prefix.strip('/').replace('/', '_')}")
    return router
