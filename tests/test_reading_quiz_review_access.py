import pytest
from fastapi.testclient import TestClient

from navigator.main import create_app


@pytest.mark.parametrize("prefix", ["/api/reading-quizzes", "/api/quizzes"])
def test_result_and_review_require_completed_quiz(tmp_path, prefix):
    with TestClient(create_app(tmp_path / "reading-quiz.sqlite3")) as client:
        document_response = client.post(
            "/api/documents",
            json={"title": "测验来源", "body": "原文证据支持正确答案。"},
        )
        assert document_response.status_code == 201, document_response.text
        document = document_response.json()

        created = client.post(
            prefix,
            json={
                "document_id": document["id"],
                "title": "答案保护测试",
                "selection": "原文证据支持正确答案。",
                "questions": [
                    {
                        "prompt": "正确答案是什么？",
                        "options": ["原文证据", "其他内容"],
                        "correct_index": 0,
                        "explanation": "原文证据支持正确答案。",
                        "quote": "原文证据支持正确答案。",
                    }
                ],
            },
        )
        assert created.status_code == 201, created.text
        quiz = created.json()
        quiz_id = quiz["id"]

        for endpoint in ("result", "review"):
            response = client.get(f"{prefix}/{quiz_id}/{endpoint}")
            assert response.status_code == 409
            assert "correct_index" not in response.text
            assert "原文证据支持正确答案" not in response.text

        question = quiz["questions"][0]
        answered = client.post(
            f"{prefix}/{quiz_id}/answers",
            json={"question_id": question["id"], "selected_index": 0},
        )
        assert answered.status_code == 200, answered.text

        submitted = client.post(f"{prefix}/{quiz_id}/submit")
        assert submitted.status_code == 200, submitted.text
        assert submitted.json()["status"] == "completed"

        for endpoint in ("result", "review"):
            response = client.get(f"{prefix}/{quiz_id}/{endpoint}")
            assert response.status_code == 200, response.text
            assert response.json()["status"] == "completed"
            assert response.json()["questions"][0]["correct_index"] == 0
