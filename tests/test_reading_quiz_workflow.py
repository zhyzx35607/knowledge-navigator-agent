"""阅读小测验的精简端到端流程：资料选段、作答、评分和出处回看。"""

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from navigator.main import create_app
from knowledge_navigator_agent.reading_quiz.quiz import QuizService


ROOT = Path(__file__).resolve().parents[1]


def test_create_answer_score_and_review_source_from_example_document(tmp_path):
    body = (ROOT / "examples" / "研究方法.md").read_text(encoding="utf-8")
    paragraphs = [part for part in body.split("\n\n") if part and not part.startswith("#")]
    selection = "\n\n".join(paragraphs[:2]).strip()

    with TestClient(create_app(tmp_path / "reading-quiz.sqlite3")) as client:
        document_response = client.post(
            "/api/documents", json={"title": "合成研究方法", "body": body}
        )
        assert document_response.status_code == 201, document_response.text
        document = document_response.json()

        created = client.post(
            "/api/reading-quizzes",
            json={
                "document_id": document["id"],
                "title": "研究方法小测验",
                "selection": selection,
                "question_count": 2,
            },
        )
        assert created.status_code == 201, created.text
        quiz = created.json()
        assert quiz["status"] == "in_progress"
        assert len(quiz["questions"]) == 2
        assert all("correct_index" not in question for question in quiz["questions"])
        assert quiz["source"]["quote"] == selection

        source = quiz["questions"][0]["source"]
        assert source["quote"] in selection
        assert source["document_id"] == document["id"]
        for question in quiz["questions"]:
            question_source = question["source"]
            assert question_source["quote"] in selection
            assert body[question_source["start"]:question_source["end"]] == question_source["quote"]
            assert question_source["version"] == document["version"]
            question_query = parse_qs(urlsplit(question_source["reader_url"]).query)
            assert question_query["document_id"] == [document["id"]]
            assert question_query["paragraph_id"] == [question_source["paragraph_id"]]
            assert question_query["start"] == [str(question_source["start"])]
            assert question_query["end"] == [str(question_source["end"])]
            assert question_query["version"] == [str(question_source["version"])]
            assert client.get(question_source["reader_url"]).status_code == 200
        source_query = parse_qs(urlsplit(source["reader_url"]).query)
        assert source_query["document_id"] == [document["id"]]
        assert source_query["paragraph_id"] == [source["paragraph_id"]]
        assert source_query["start"] == [str(source["start"])]
        assert source_query["end"] == [str(source["end"])]
        assert source_query["version"] == [str(source["version"])]
        assert client.get(source["reader_url"]).status_code == 200

        first, second = quiz["questions"]
        first_correct_index = first["options"].index(first["source"]["quote"])
        second_correct_index = second["options"].index(second["source"]["quote"])
        assert first["prompt"] == "根据原文，以下哪段完整且正确地说明了操作顺序？"
        assert "先导入 UTF-8 笔记，再按主题建立集合。" in first["options"]
        assert "原文没有说明“按主题建立集合”和“导入 UTF-8 笔记”的先后顺序。" in first["options"]
        assert second["prompt"] == "根据原文，以下哪段完整且正确地说明了操作顺序？"
        assert "先整理判断，再核对原文。" in second["options"]
        assert "原文没有说明“核对原文”和“整理判断”的先后顺序。" in second["options"]
        assert first["source"]["quote"] == "研究资料先按主题建立集合，再导入 UTF-8 笔记。"
        assert second["source"]["quote"] == "检索时选定文档范围，先核对原文，再整理判断。"
        second_wrong_index = second["options"].index("先整理判断，再核对原文。")
        answered = client.post(
            f"/api/reading-quizzes/{quiz['id']}/answers",
            json={"question_id": first["id"], "selected_index": first_correct_index},
        )
        assert answered.status_code == 200, answered.text
        assert answered.json()["correct"] is True
        assert answered.json()["explanation"]
        assert answered.json()["correct_index"] == first_correct_index
        assert answered.json()["source"] == first["source"]

        answered = client.post(
            f"/api/reading-quizzes/{quiz['id']}/answers",
            json={"question_id": second["id"], "selected_index": second_wrong_index},
        )
        assert answered.status_code == 200, answered.text
        assert answered.json()["correct"] is False
        assert answered.json()["source"] == second["source"]

        result = client.post(f"/api/reading-quizzes/{quiz['id']}/submit")
        assert result.status_code == 200, result.text
        result = result.json()
        assert result["status"] == "completed"
        assert result["score"] == 50
        assert result["correct_count"] == 1
        assert len(result["incorrect"]) == 1
        assert result["incorrect"][0]["explanation"]
        assert result["incorrect"][0]["source"] == second["source"]

        review = client.get(f"/api/reading-quizzes/{quiz['id']}/review")
        assert review.status_code == 200
        assert review.json()["score_percent"] == 50
        assert review.json()["incorrect"][0]["source"] == second["source"]


def test_generic_question_uses_false_distractors_not_other_source_facts():
    questions = QuizService._generate_questions(
        "巡查时记录树冠、树干和地表状态。每次巡查完成后保存原始记录。",
        2,
    )

    assert questions[0].options == [
        "巡查时记录树冠、树干和地表状态。",
        "原文没有提到这一内容。",
        "以上内容都不符合原文。",
    ]
    assert "每次巡查完成后保存原始记录。" not in questions[0].options

