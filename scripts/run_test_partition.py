"""Run one deterministic pytest partition used by the CI matrix."""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

PARTITIONS = {
    "acceptance": (
        "tests/test_acceptance_v2.py",
    ),
    "misc": (
        "tests/test_backend_gap.py",
        "tests/test_evaluation.py",
        "tests/test_model_config.py",
        "tests/test_planner.py",
        "tests/test_query_plan.py",
        "tests/test_query_planner.py",
    ),
    "reading": (
        "tests/test_bilingual_reader.py",
        "tests/test_comparison_reading.py",
        "tests/test_offline_reading_pack.py",
        "tests/test_reading_export_workflow.py",
        "tests/test_reading_glossary_draft.py",
        "tests/test_reading_glossary_workflow.py",
        "tests/test_reading_history.py",
        "tests/test_reading_notes_anchor.py",
        "tests/test_reading_notes_workflow.py",
        "tests/test_reading_progress.py",
        "tests/test_reading_queue_workflow.py",
        "tests/test_reading_quiz_workflow.py",
        "tests/test_reading_summary_workflow.py",
        "tests/test_reading_trails.py",
    ),
    "retrieval": (
        "tests/test_retrieval.py",
        "tests/test_store_concurrency.py",
    ),
    "v2": (
        "tests/test_v2.py",
    ),
    "workflows": (
        "tests/test_concept_maps.py",
        "tests/test_cross_source_lookup.py",
        "tests/test_flashcard_workflow.py",
        "tests/test_flashcards.py",
        "tests/test_highlight_notebook_workflow.py",
        "tests/test_quote_board_workflow.py",
        "tests/test_source_comparison_workflow.py",
        "tests/test_source_favorites.py",
        "tests/test_source_glossary_workflow.py",
        "tests/test_source_mindmap.py",
    ),
    "workspace": (
        "tests/test_workspace.py",
    ),
}

API_PARTITIONS = {"api-a": 0, "api-b": 1}


def collect_nodeids(path: str) -> list[str]:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", path],
        cwd=ROOT,
        check=False,
        text=True,
        capture_output=True,
    )
    if result.returncode != 0:
        sys.stdout.write(result.stdout)
        sys.stderr.write(result.stderr)
        raise SystemExit(result.returncode)
    nodeids = [line.strip() for line in result.stdout.splitlines() if line.startswith("tests/")]
    if not nodeids:
        raise SystemExit(f"pytest did not collect tests from {path}")
    return nodeids


def command_for(partition: str) -> list[str]:
    if partition in API_PARTITIONS:
        nodeids = collect_nodeids("tests/test_api.py")
        selected = nodeids[API_PARTITIONS[partition] :: 2]
        if not selected:
            raise SystemExit(f"pytest partition {partition} is empty")
        return [sys.executable, "-m", "pytest", "-q", *selected]
    try:
        paths = PARTITIONS[partition]
    except KeyError as error:
        valid = ", ".join([*PARTITIONS, *API_PARTITIONS])
        raise SystemExit(f"unknown partition {partition}; choose from {valid}") from error
    return [sys.executable, "-m", "pytest", "-q", *paths]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("partition", choices=[*PARTITIONS, *API_PARTITIONS])
    args = parser.parse_args()
    return subprocess.run(command_for(args.partition), cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
