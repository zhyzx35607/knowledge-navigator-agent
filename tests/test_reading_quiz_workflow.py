"""阅读小测验的精简端到端流程：资料选段、作答、评分和出处回看。"""

from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from navigator.main import create_app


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
        source_query = parse_qs(urlsplit(source["reader_url"]).query)
        assert source_query["document_id"] == [document["id"]]
        assert source_query["paragraph_id"] == [source["paragraph_id"]]
        assert source_query["start"] == [str(source["start"])]
        assert source_query["end"] == [str(source["end"])]
        assert source_query["version"] == [str(source["version"])]
        assert client.get(source["reader_url"]).status_code == 200

        first, second = quiz["questions"]
        assert first["source"]["quote"] == "研究资料先按主题建立集合，再导入 UTF-8 笔记。"
        assert second["source"]["quote"] == "检索时选定文档范围，先核对原文，再整理判断。"
        first_correct_index = first["options"].index("按主题建立集合")
        second_correct_index = second["options"].index("核对原文")
        second_wrong_index = next(
            index for index in range(len(second["options"])) if index != second_correct_index
        )
        answered = client.post(
            f"/api/reading-quizzes/{quiz['id']}/answers",
            json={"question_id": first["id"], "selected_index": first_correct_index},
        )
        assert answered.status_code == 200, answered.text
        assert answered.json()["correct"] is True
        assert answered.json()["explanation"]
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
        review = review.json()
        assert review["score_percent"] == 50
        incorrect_source = review["incorrect"][0]["source"]
        assert incorrect_source == second["source"]
        assert incorrect_source["quote"] == second["source"]["quote"]
        incorrect_query = parse_qs(urlsplit(incorrect_source["reader_url"]).query)
        assert incorrect_query["document_id"] == [document["id"]]
        assert incorrect_query["paragraph_id"] == [incorrect_source["paragraph_id"]]
        assert incorrect_query["start"] == [str(incorrect_source["start"])]
        assert incorrect_query["end"] == [str(incorrect_source["end"])]
        assert incorrect_query["version"] == [str(incorrect_source["version"])]
        assert client.get(incorrect_source["reader_url"]).status_code == 200

        original = client.get(
            f"/api/documents/{document['id']}/versions/{incorrect_source['version']}"
        )
        assert original.status_code == 200
        original_text = list(original.json()["body"])
        assert "".join(original_text[incorrect_source["start"]:incorrect_source["end"]]) == incorrect_source["quote"]

