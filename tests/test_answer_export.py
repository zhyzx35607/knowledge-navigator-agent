from fastapi.testclient import TestClient
from urllib.parse import urljoin

from navigator.main import create_app


def test_answer_markdown_export_contains_only_selected_record_and_citations(tmp_path):
    with TestClient(create_app(tmp_path / "knowledge.db")) as client:
        result = client.post("/api/search", json={"query": "每周复盘"}).json()
        other = client.post("/api/search", json={"query": "unique-no-answer-export-match"}).json()
        assert result["citations"]

        response = client.get(f"/api/research/{result['research_id']}/answer.md")

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/markdown")
        assert response.headers["content-disposition"] == (
            f'attachment; filename="answer-{result["research_id"]}.md"'
        )
        markdown = response.text
        assert result["query"] in markdown
        assert result["answer"] in markdown
        assert other["query"] not in markdown
        assert other.get("answer", other.get("message", "")) not in markdown
        assert markdown.count("## 引用 ") == len(result["citations"])

        for citation in result["citations"]:
            assert citation["title"] in markdown
            assert citation["quote"] in markdown
            assert f'v{citation["version"]} · 字符 {citation["start"]}–{citation["end"]}' in markdown
            absolute_source_url = urljoin(
                f"{response.request.url.scheme}://{response.request.url.host}/", citation["source_url"]
            )
            assert f"({absolute_source_url})" in markdown


def test_answer_markdown_export_returns_404_for_missing_record(tmp_path):
    with TestClient(create_app(tmp_path / "knowledge.db")) as client:
        response = client.get("/api/research/missing-record/answer.md")

    assert response.status_code == 404
