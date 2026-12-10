#!/usr/bin/env python3
"""Run the reading-queue source, resume, status, filtering, and export workflow."""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from navigator.main import create_app

FIXTURES = ROOT / "examples" / "reading_queue"


def require(response, status: int = 200):
    if response.status_code != status:
        raise RuntimeError(f"{response.request.method} {response.request.url.path}: "
                           f"expected HTTP {status}, got {response.status_code}: {response.text}")
    return response.json() if response.content else None


def run_workflow(database: Path) -> dict:
    sources = [
        ("focused-reading.md", "Methods", 1, 25, "Return to the paragraph about resuming."),
        ("review-practice.md", "Planning", 4, 15, "Try this in the next short session."),
    ]
    ids = {}
    with TestClient(create_app(database)) as client:
        for filename, topic, priority, minutes, notes in sources:
            content = (FIXTURES / filename).read_text(encoding="utf-8")
            document = require(client.post("/api/documents", json={
                "title": filename.removesuffix(".md").replace("-", " ").title(),
                "body": content,
            }), 201)
            ids[filename] = document["id"]
            require(client.post("/api/reading-queue", json={
                "document_id": document["id"], "priority": priority, "topic": topic,
                "due_date": "", "status": "queued", "estimated_minutes": minutes,
                "notes": notes,
            }), 201)

        initial_order = require(client.get("/api/reading-queue"))
        assert [item["document_id"] for item in initial_order] == [
            ids["focused-reading.md"], ids["review-practice.md"],
        ]
        require(client.post(f"/api/reading-queue/{ids['review-practice.md']}/move",
                             json={"direction": "up"}))
        moved_order = require(client.get("/api/reading-queue"))
        assert [item["document_id"] for item in moved_order] == [
            ids["review-practice.md"], ids["focused-reading.md"],
        ]
        require(client.post(f"/api/reading-queue/{ids['review-practice.md']}/move",
                             json={"direction": "up"}))
        assert [item["document_id"] for item in require(client.get("/api/reading-queue"))] == [
            ids["review-practice.md"], ids["focused-reading.md"],
        ]
        require(client.post(f"/api/reading-queue/{ids['review-practice.md']}/move",
                             json={"direction": "down"}))

        first = require(client.get(f"/api/reading-queue/{ids['focused-reading.md']}/reader"))
        assert [item["id"] for item in first["paragraphs"]] == ["p0001", "p0002", "p0003", "p0004"]
        saved = require(client.patch(f"/api/reading-queue/{ids['focused-reading.md']}", json={
            "paragraph_id": "p0003", "status": "in_progress",
        }))
        assert saved["paragraph_id"] == "p0003" and saved["status"] == "in_progress"
        progress = require(client.patch(f"/api/reading-progress/{ids['focused-reading.md']}", json={
            "current_paragraph_id": "p0003", "read_paragraph_ids": ["p0001", "p0002"],
        }))
        assert progress["progress_percent"] == 50
        focused = next(item for item in require(client.get("/api/reading-queue"))
                       if item["document_id"] == ids["focused-reading.md"])
        assert focused["paragraph_count"] == 4
        assert focused["read_paragraph_count"] == 2
        assert focused["progress_percent"] == 75

        daily = require(client.post("/api/reading-queue/daily", json={"limit": 1}))
        assert len(daily) == 1 and daily[0]["document_id"] in ids.values()
        active = require(client.get("/api/reading-queue", params={"status": "in_progress"}))
        assert [item["document_id"] for item in active] == [ids["focused-reading.md"]]
        topic = require(client.get("/api/reading-queue", params={"topic": "Planning"}))
        assert [item["document_id"] for item in topic] == [ids["review-practice.md"]]
        priority_order = require(client.get("/api/reading-queue", params={"sort": "priority"}))
        assert [item["document_id"] for item in priority_order] == [
            ids["focused-reading.md"], ids["review-practice.md"],
        ]

        snoozed = require(client.patch(f"/api/reading-queue/{ids['focused-reading.md']}", json={
            "status": "snoozed", "due_date": "2099-01-02",
        }))
        assert snoozed["status"] == "snoozed"
        completed = require(client.patch(f"/api/reading-queue/{ids['focused-reading.md']}", json={
            "status": "completed",
        }))
        assert completed["status"] == "completed"

    # A new app and database connection exercise persisted reader position and queue metadata.
    with TestClient(create_app(database)) as client:
        resumed = require(client.get(f"/api/reading-queue/{ids['focused-reading.md']}/reader"))
        assert resumed["queue"]["paragraph_id"] == "p0003"
        assert resumed["queue"]["status"] == "completed"
        assert resumed["paragraphs"][2]["original"].startswith("Read one paragraph at a time")
        completed_items = require(client.get("/api/reading-queue", params={"status": "completed"}))
        assert [item["document_id"] for item in completed_items] == [ids["focused-reading.md"]]
        assert completed_items[0]["progress_percent"] == 100
        require(client.delete(f"/api/reading-queue/{ids['review-practice.md']}"), 204)
        remaining = require(client.get("/api/reading-queue"))
        assert [item["document_id"] for item in remaining] == [ids["focused-reading.md"]]

        exported = client.get("/api/reading-queue/export.md")
        if exported.status_code != 200:
            raise RuntimeError(f"GET {exported.request.url.path}: HTTP {exported.status_code}: {exported.text}")
        markdown = exported.text
        assert "Return to the paragraph about resuming." in markdown
        assert "Focused Reading" in markdown
        links = [parse_qs(urlsplit(link).query).get("document_id", [None])[0]
                 for link in re.findall(r"\[[^\]]+\]\(([^)]+)\)", markdown)]
        assert ids["focused-reading.md"] in links
        return {"document_ids": ids, "resume_paragraph": resumed["queue"]["paragraph_id"],
                "completed_count": len(completed_items), "export": markdown,
                "remaining_count": len(remaining)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, help="use this SQLite file instead of an isolated temporary database")
    args = parser.parse_args()
    if args.database:
        args.database.parent.mkdir(parents=True, exist_ok=True)
        result = run_workflow(args.database)
    else:
        with TemporaryDirectory(prefix="reading-queue-smoke-") as temporary:
            result = run_workflow(Path(temporary) / "knowledge.sqlite3")
    print(f"Reading queue smoke passed: {len(result['document_ids'])} fixture sources added, order moved, "
          f"progress displayed, resumed at {result['resume_paragraph']} after reopen, "
          f"removed one source, completed-note export verified.")


if __name__ == "__main__":
    main()
