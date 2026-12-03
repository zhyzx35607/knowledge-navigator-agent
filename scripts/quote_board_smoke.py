"""Exercise quote-board import, search, save, organization, and export over HTTP.

Start an isolated navigator first, for example:
    KNOWLEDGE_DB=.tmp/quote-board-smoke.sqlite3 python -m uvicorn navigator.main:app --port 8792
Then run:
    python scripts/quote_board_smoke.py
The script opens the navigator homepage over HTTP, imports both fixtures, saves
and organizes one quote from each, then writes /tmp/study-pack.md.
"""
from __future__ import annotations

import argparse
import base64
import os
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "quote-board"
SOURCES = (
    ("field-observation.md", "save exact sentence source heading paragraph"),
    ("study-review.md", "compare quotation full source passage page heading"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.getenv("NAVIGATOR_URL", "http://127.0.0.1:8792"),
                        help="base URL of a running navigator (or NAVIGATOR_URL)")
    parser.add_argument("--output", default="/tmp/study-pack.md", help="Markdown output path")
    args = parser.parse_args()
    base_url = args.url.rstrip("/")

    with httpx.Client(base_url=base_url, timeout=15) as client:
        homepage = client.get("/")
        homepage.raise_for_status()
        if not all(marker in homepage.text for marker in (
            'id="quote-boards-nav"',
            '<button type="submit" class="primary">创建引文板</button>',
            '<button type="submit" class="primary">保存引文</button>',
        )):
            raise RuntimeError("the quote-board navigator UI is not available")

        files = []
        for filename, _ in SOURCES:
            content = (FIXTURES / filename).read_bytes()
            files.append({"filename": filename, "content_base64": base64.b64encode(content).decode("ascii")})
        imported = client.post("/api/documents/import", json={"files": files})
        imported.raise_for_status()
        document_ids = {item["title"]: item["id"] for item in imported.json()["imported"]}

        board_response = client.post("/api/quote-boards", json={"title": "Fixture study pack"})
        board_response.raise_for_status()
        board_id = board_response.json()["id"]
        saved = []
        for filename, query in SOURCES:
            result = client.post("/api/search", json={"query": query, "document_ids": [document_ids[filename]]})
            result.raise_for_status()
            citations = result.json().get("citations", [])
            citation = next(item for item in citations if item["document_id"] == document_ids[filename])
            response = client.post(f"/api/quote-boards/{board_id}/quotes", json={
                "citation_id": citation["citation_id"],
                "document_id": citation["document_id"],
                "annotation": f"Check this evidence against {filename}.",
                "tags": ["study", "source review"],
            })
            response.raise_for_status()
            saved.append(response.json()["quote"])

        duplicate = client.post(f"/api/quote-boards/{board_id}/quotes", json={
            "citation_id": saved[0]["citation_id"], "document_id": saved[0]["document_id"],
        })
        duplicate.raise_for_status()
        if not duplicate.json()["duplicate"]:
            raise RuntimeError("saving the same source quote did not detect a duplicate")

        for quote, position in zip(saved, (1, 0)):
            updated = client.patch(f"/api/quote-boards/{board_id}/quotes/{quote['quote_id']}", json={
                "annotation": f"Read with the complete source: {quote['title']}.",
                "tags": ["study", quote["title"]], "position": position,
            })
            updated.raise_for_status()

        board = client.get(f"/api/quote-boards/{board_id}")
        board.raise_for_status()
        if len(board.json()["quotes"]) != 2:
            raise RuntimeError("expected two distinct quotes on the board")
        exported = client.get(f"/api/quote-boards/{board_id}/export.md")
        exported.raise_for_status()

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(exported.text, encoding="utf-8")
    print(f"Saved 2 fixture quotes to board {board_id}; study pack: {output}")


if __name__ == "__main__":
    main()
