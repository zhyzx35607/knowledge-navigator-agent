from pathlib import Path

from navigator.evaluate import run_evaluation


def test_golden_evaluation_uses_production_scope_and_skips_unconfigured_dense(monkeypatch):
    for name in ("EMBEDDING_BASE_URL", "EMBEDDING_NAME", "EMBEDDING_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    report = run_evaluation(Path(__file__).parents[1] / "evals/golden.json")
    baseline = report["modes"]["bm25"]
    assert report["case_count"] == 100 and report["k"] == 6
    assert baseline["answerable_count"] == 75 and baseline["unanswerable_count"] == 25
    assert baseline["error_count"] == 0 and baseline["scope_leak_count"] == 0
    assert baseline["hit_at_k"] == sum(item["hit"] for item in baseline["cases"] if item["expected_document_ids"]) / 75
    assert report["modes"]["hybrid"]["status"] == "skipped"
    assert "hit_at_k" not in report["modes"]["hybrid"]


def test_golden_100_structure_enforces_hard_category_counts():
    import json
    from collections import Counter
    from pathlib import Path
    from navigator.evaluate import validate_golden

    dataset = json.loads((Path(__file__).parents[1] / "benchmarks/golden_100/dataset.json").read_text())
    counts = validate_golden(dataset)
    assert counts["scope_attack"] == counts["stale_citation"] == 15
    assert counts["unanswerable"] == 20
    assert counts["cross_document"] == 15
    assert sum(counts.values()) == 100


def test_three_way_live_route_skips_without_real_embedding(monkeypatch):
    import os
    from pathlib import Path
    from navigator.evaluate import run_evaluation

    for name in ("EMBEDDING_BASE_URL", "EMBEDDING_NAME", "EMBEDDING_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    result = run_evaluation(Path(__file__).parents[1] / "benchmarks/golden_100/dataset.json", "live")
    assert all(result["modes"][key]["status"] == "skipped" for key in ("dense", "fusion"))
    assert "real embedding endpoint" in result["modes"]["dense"]["reason"]
