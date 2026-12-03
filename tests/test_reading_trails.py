import re
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient

from navigator.main import create_app


def test_trail_progress_survives_restart_and_export_keeps_notes_and_links(tmp_path):
    database = tmp_path / "trails.db"
    steps = [
        {"document_id": "weekly-review", "question": "Which weekly review steps should I try?"},
        {"document_id": "learning-notes", "question": "What makes a useful knowledge card?"},
        {"document_id": "retrieval-guide", "question": "How does retrieval find its sources?"},
    ]

    with TestClient(create_app(database)) as client:
        assert {item["id"] for item in client.get("/api/documents").json()} >= {
            step["document_id"] for step in steps
        }
        created = client.post("/api/trails", json={"title": "My reading route", "steps": steps})
        assert created.status_code == 201
        trail = created.json()
        assert len(trail["steps"]) == 3
        first_step = trail["steps"][0]
        assert client.patch(
            f"/api/trails/{trail['id']}/steps/{first_step['id']}", json={"completed": True}
        ).status_code == 200

    with TestClient(create_app(database)) as client:
        trail = client.get(f"/api/trails/{trail['id']}").json()
        assert trail["title"] == "My reading route"
        assert [step["document_id"] for step in trail["steps"]] == [step["document_id"] for step in steps]
        assert [step["completed"] for step in trail["steps"]] == [True, False, False]
        assert trail["next_step_id"] == trail["steps"][1]["id"]

        exported = client.get(f"/api/trails/{trail['id']}/export.md")
        assert exported.status_code == 200
        markdown = exported.text
        positions = [markdown.index(step["question"]) for step in steps]
        assert positions == sorted(positions)
        assert all(step["document_id"] in markdown for step in steps)
        assert all(step["question"] in markdown for step in steps)
        assert "weekly-review" in markdown and "learning-notes" in markdown and "retrieval-guide" in markdown
        links = re.findall(r"\[[^\]]+\]\(([^)]+)\)", markdown)
        assert [parse_qs(urlsplit(link).query)["document_id"][0] for link in links] == [
            step["document_id"] for step in steps
        ]
        assert all(client.get(link).status_code == 200 for link in links)
