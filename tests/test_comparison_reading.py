import os
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from navigator.main import create_app


def test_comparison_smoke_help_is_localized_and_documents_defaults():
    script = Path(__file__).resolve().parents[1] / "examples" / "comparison_reading" / "smoke.py"
    result = subprocess.run([sys.executable, str(script), "--help"], capture_output=True,
                            check=True, encoding="utf-8",
                            env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert "用法：" in result.stdout
    assert "回车后关闭；配合 --headed 显示浏览器窗口" in result.stdout
    assert "默认：.tmp/comparison-reading.md" in result.stdout


def test_comparison_saves_reopens_and_exports_source_locations(tmp_path):
    database = tmp_path / "comparison.sqlite3"
    with TestClient(create_app(database)) as client:
        sources = client.get("/api/documents").json()[:2]
        comparison = client.post("/api/comparisons", json={
            "title": "两份资料的步骤差异",
            "left_document_id": sources[0]["id"],
            "right_document_id": sources[1]["id"],
        }).json()
        row = client.post(f"/api/comparisons/{comparison['id']}/rows",
                          json={"topic": "如何安排复习"}).json()["rows"][0]
        excerpts = []
        for source in sources:
            version = client.get(
                f"/api/documents/{source['id']}/versions/{source['version']}"
            ).json()
            quote = "".join(list(version["body"])[:16])
            excerpts.append({"document_id": source["id"], "version": version["version"],
                             "start": 0, "end": 16, "quote": quote})
        saved = client.put(f"/api/comparisons/{comparison['id']}", json={
            "title": "两份资料的步骤差异",
            "rows": [{"id": row["id"], "topic": "如何安排复习",
                      "left_excerpt": excerpts[0], "right_excerpt": excerpts[1],
                      "difference": "两份资料给出了不同的复习节奏。"}],
        })
        assert saved.status_code == 200

    with TestClient(create_app(database)) as client:
        reopened = client.get(f"/api/comparisons/{comparison['id']}").json()
        row = reopened["rows"][0]
        assert row["left_excerpt"]["quote"] == excerpts[0]["quote"]
        assert row["right_excerpt"]["quote"] == excerpts[1]["quote"]
        assert "read=1" in row["left_excerpt"]["source_url"]
        assert "start=0" in row["left_excerpt"]["source_url"]
        markdown = client.get(f"/api/comparisons/{comparison['id']}/export.md").text
        assert excerpts[0]["quote"] in markdown and excerpts[1]["quote"] in markdown
        assert "两份资料给出了不同的复习节奏。" in markdown
        assert "字符 0–16" in markdown
        assert row["left_excerpt"]["source_url"] in markdown
