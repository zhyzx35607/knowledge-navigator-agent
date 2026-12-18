import json
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

from knowledge_navigator_agent.reading_progress.paragraphs import split_paragraphs
from navigator.main import create_app


BODY = """# 学习方法

这份资料先说明如何把观察变成可复核的记录。

## 实验设计

第一步记录问题。

第二步比较样本。

第三步复核证据。

第四步整理结论。

第五步发布报告。

## 复盘行动

复盘时先检查证据，再调整下一轮计划。

行动结果要写回记录，方便之后比较变化。
"""


class SourceQuizModel:
    quotes = [
        "第一步记录问题。",
        "第二步比较样本。",
        "第三步复核证据。",
        "第四步整理结论。",
        "第五步发布报告。",
    ]

    def __init__(self, *, hallucinate=False):
        self.hallucinate = hallucinate
        self.messages = []

    async def next_action(self, messages):
        self.messages.append(messages)
        request = json.loads(messages[1]["content"])
        count = request["题目数量"]
        chapter_text = request["章节原文"]
        if self.hallucinate:
            quotes = ["这句话并不存在于章节原文。"] * count
        else:
            quotes = [quote for quote in self.quotes if quote in chapter_text][:count]
            assert len(quotes) == count

        questions = []
        for index, quote in enumerate(quotes):
            correct_index = index % 4
            options = [f"干扰选项 {index}-{option}" for option in range(4)]
            options[correct_index] = f"依据：{quote}"
            questions.append({
                "prompt": f"第 {index + 1} 步的原文依据是什么？",
                "options": options,
                "correct_index": correct_index,
                "explanation": f"原文明确写道：{quote}",
                "quote": quote,
            })
        return {"questions": questions}


def _document(client):
    response = client.post("/api/documents", json={"title": "实验记录", "body": BODY})
    assert response.status_code == 201, response.text
    return response.json()


def _chapter(client, document_id, title="实验设计"):
    response = client.get(f"/api/source-quizzes/{document_id}/chapters")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["source_version"] >= 1
    assert payload["source_digest"]
    chapters = payload["chapters"]
    assert [chapter["title"] for chapter in chapters] == ["学习方法", "实验设计", "复盘行动"]
    for chapter in chapters:
        assert BODY[chapter["start"]:chapter["end"]]
    selected = next(chapter for chapter in chapters if chapter["title"] == title)
    return payload, selected


def _assert_question_locations(questions, chapter):
    paragraphs = split_paragraphs(BODY)
    paragraph_starts = []
    search_from = 0
    for paragraph in paragraphs:
        start = BODY.find(paragraph["original"], search_from)
        paragraph_starts.append((paragraph, start))
        search_from = start + len(paragraph["original"])

    for question in questions:
        assert chapter["start"] <= question["start"] < question["end"] <= chapter["end"]
        assert BODY[question["start"]:question["end"]] == question["quote"]
        containing = next(
            paragraph
            for paragraph, start in paragraph_starts
            if start <= question["start"] < start + len(paragraph["original"])
        )
        assert question["paragraph_id"] == containing["id"]


def test_source_quiz_chapters_generate_offsets_and_question_count_bounds(tmp_path):
    model = SourceQuizModel()
    with TestClient(create_app(tmp_path / "source-quiz.sqlite3", model_client=model)) as client:
        document = _document(client)
        chapters, chapter = _chapter(client, document["id"])
        assert chapters["document_id"] == document["id"]
        assert chapter["start"] == BODY.index("## 实验设计")
        assert chapter["end"] == BODY.index("## 复盘行动")

        base = {
            "document_id": document["id"],
            "chapter_id": chapter["id"],
            "source_version": chapters["source_version"],
            "source_digest": chapters["source_digest"],
        }
        for count in (3, 5):
            response = client.post(
                "/api/source-quizzes/generate",
                json={**base, "question_count": count},
            )
            assert response.status_code == 200, response.text
            generated = response.json()
            assert generated["chapter"] == chapter
            assert len(generated["questions"]) == count
            _assert_question_locations(generated["questions"], chapter)

        for count in (2, 6):
            response = client.post(
                "/api/source-quizzes/generate",
                json={**base, "question_count": count},
            )
            assert response.status_code == 422, response.text

        assert len(model.messages) == 2
        for count, messages in zip((3, 5), model.messages):
            assert messages[0]["role"] == "system"
            assert json.loads(messages[1]["content"]) == {
                "来源标题": document["title"],
                "章节标题": chapter["title"],
                "题目数量": count,
                "章节原文": BODY[chapter["start"]:chapter["end"]],
            }


def test_source_quiz_rejects_stale_source_and_hallucinated_quote(tmp_path):
    model = SourceQuizModel()
    with TestClient(create_app(tmp_path / "source-quiz.sqlite3", model_client=model)) as client:
        document = _document(client)
        chapters, chapter = _chapter(client, document["id"])
        base = {
            "document_id": document["id"],
            "chapter_id": chapter["id"],
            "question_count": 3,
            "source_version": chapters["source_version"],
            "source_digest": chapters["source_digest"],
        }

        changed_body = BODY.replace("第五步发布报告。", "第五步发布审计报告。")
        changed = client.put(
            f"/api/documents/{document['id']}",
            json={
                "title": document["title"],
                "body": changed_body,
                "expected_version": document["version"],
            },
        )
        assert changed.status_code == 200, changed.text
        stale = client.post("/api/source-quizzes/generate", json=base)
        assert stale.status_code == 409, stale.text

    hallucinating_model = SourceQuizModel(hallucinate=True)
    with TestClient(create_app(tmp_path / "hallucinated.sqlite3", model_client=hallucinating_model)) as client:
        document = _document(client)
        chapters, chapter = _chapter(client, document["id"])
        response = client.post(
            "/api/source-quizzes/generate",
            json={
                "document_id": document["id"],
                "chapter_id": chapter["id"],
                "question_count": 3,
                "source_version": chapters["source_version"],
                "source_digest": chapters["source_digest"],
            },
        )
        assert response.status_code == 502, response.text


def test_source_quiz_preview_can_be_saved_answered_persisted_and_redone(tmp_path):
    database = tmp_path / "source-quiz.sqlite3"
    model = SourceQuizModel()
    with TestClient(create_app(database, model_client=model)) as client:
        document = _document(client)
        chapters, chapter = _chapter(client, document["id"])
        generated_response = client.post(
            "/api/source-quizzes/generate",
            json={
                "document_id": document["id"],
                "chapter_id": chapter["id"],
                "question_count": 3,
                "source_version": chapters["source_version"],
                "source_digest": chapters["source_digest"],
            },
        )
        assert generated_response.status_code == 200, generated_response.text
        generated = generated_response.json()
        selection = BODY[chapter["start"]:chapter["end"]]
        saved_response = client.post(
            "/api/reading-quizzes",
            json={
                "document_id": document["id"],
                "title": "实验设计自测",
                "selection": selection,
                "start": chapter["start"],
                "end": chapter["end"],
                "source_version": generated["source_version"],
                "source_digest": generated["source_digest"],
                "questions": generated["questions"],
            },
        )
        assert saved_response.status_code == 201, saved_response.text
        quiz = saved_response.json()
        assert quiz["status"] == "in_progress"
        assert quiz["source"]["quote"] == selection.strip()
        assert len(quiz["questions"]) == 3
        assert all("correct_index" not in question for question in quiz["questions"])

        opened_response = client.get(f"/api/reading-quizzes/{quiz['id']}")
        assert opened_response.status_code == 200, opened_response.text
        opened = opened_response.json()
        assert opened["id"] == quiz["id"]
        assert opened["title"] == "实验设计自测"
        assert [question["id"] for question in opened["questions"]] == [
            question["id"] for question in quiz["questions"]
        ]
        assert all("correct_index" not in question for question in opened["questions"])

        listed_response = client.get(
            "/api/reading-quizzes", params={"document_id": document["id"]}
        )
        assert listed_response.status_code == 200, listed_response.text
        listed = listed_response.json()
        assert [item["id"] for item in listed] == [quiz["id"]]
        assert listed[0]["document_id"] == document["id"]
        assert listed[0]["status"] == "in_progress"

        first_source = quiz["questions"][0]["source"]
        source_query = parse_qs(urlsplit(first_source["reader_url"]).query)
        assert source_query["document_id"] == [document["id"]]
        assert source_query["paragraph_id"] == [first_source["paragraph_id"]]
        assert source_query["start"] == [str(first_source["start"])]
        assert source_query["end"] == [str(first_source["end"])]
        assert source_query["version"] == [str(first_source["version"])]
        assert source_query["source_digest"] == [first_source["digest"]]
        assert client.get(first_source["reader_url"]).status_code == 200

        for index, question in enumerate(quiz["questions"]):
            correct_index = generated["questions"][index]["correct_index"]
            selected_index = correct_index if index != 1 else (correct_index + 1) % len(question["options"])
            answered = client.post(
                f"/api/reading-quizzes/{quiz['id']}/answers",
                json={"question_id": question["id"], "selected_index": selected_index},
            )
            assert answered.status_code == 200, answered.text
            feedback = answered.json()
            assert feedback["correct"] is (index != 1)
            assert feedback["correct_index"] == correct_index
            assert feedback["explanation"]

        result_response = client.post(f"/api/reading-quizzes/{quiz['id']}/submit")
        assert result_response.status_code == 200, result_response.text
        result = result_response.json()
        assert result["status"] == "completed"
        assert result["score"] == 67
        assert result["correct_count"] == 2
        assert len(result["incorrect"]) == 1
        assert result["incorrect"][0]["source"]["quote"] in selection

        review = client.get(f"/api/reading-quizzes/{quiz['id']}/review")
        assert review.status_code == 200, review.text
        review_result = review.json()
        assert review_result["score_percent"] == 67
        incorrect = review_result["incorrect"]
        assert len(incorrect) == 1
        wrong_question = quiz["questions"][1]
        wrong_review = incorrect[0]
        assert wrong_review["id"] == wrong_question["id"]
        assert wrong_review["explanation"] == generated["questions"][1]["explanation"]
        assert wrong_review["source"] == wrong_question["source"]
        wrong_source = wrong_review["source"]
        assert BODY[wrong_source["start"]:wrong_source["end"]] == wrong_source["quote"]
        wrong_source_query = parse_qs(urlsplit(wrong_source["reader_url"]).query)
        assert wrong_source_query["paragraph_id"] == [wrong_source["paragraph_id"]]
        assert wrong_source_query["start"] == [str(wrong_source["start"])]
        assert wrong_source_query["end"] == [str(wrong_source["end"])]
        assert wrong_source_query["version"] == [str(wrong_source["version"])]
        assert wrong_source_query["source_digest"] == [wrong_source["digest"]]
        assert client.get(wrong_source["reader_url"]).status_code == 200

        quiz_id = quiz["id"]
        original_question_ids = [question["id"] for question in quiz["questions"]]

    with TestClient(create_app(database, model_client=SourceQuizModel())) as client:
        persisted = client.get(f"/api/reading-quizzes/{quiz_id}")
        assert persisted.status_code == 200, persisted.text
        persisted_quiz = persisted.json()
        assert persisted_quiz["status"] == "completed"
        assert persisted_quiz["answered_count"] == 3
        assert [question["id"] for question in persisted_quiz["questions"]] == original_question_ids
        assert all("correct_index" not in question for question in persisted_quiz["questions"])

        redo = client.post(f"/api/reading-quizzes/{quiz_id}/redo")
        assert redo.status_code == 200, redo.text
        redone = redo.json()
        assert redone["status"] == "in_progress"
        assert redone["score"] is None
        assert redone["answered_count"] == 0
        assert [question["id"] for question in redone["questions"]] == original_question_ids
        assert all(question["answered"] is False for question in redone["questions"])

        first = redone["questions"][0]
        answered = client.post(
            f"/api/reading-quizzes/{quiz_id}/answers",
            json={"question_id": first["id"], "selected_index": 0},
        )
        assert answered.status_code == 200, answered.text
        assert answered.json()["correct"] is True
