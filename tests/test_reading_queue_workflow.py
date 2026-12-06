import subprocess
import sys
from pathlib import Path


def test_reading_queue_reader_resume_filters_status_and_export(tmp_path):
    root = Path(__file__).resolve().parents[1]
    result = subprocess.run(
        [sys.executable, str(root / "scripts" / "smoke_reading_queue.py"),
         "--database", str(tmp_path / "reading-queue.sqlite3")],
        cwd=root, capture_output=True, text=True, check=True,
    )
    assert "resumed at p0003 after reopen" in result.stdout
    assert "completed-note export verified" in result.stdout
