from pathlib import Path

from navigator.evaluate import run_evaluation


def test_golden_evaluation_uses_production_scope_and_skips_unconfigured_dense(monkeypatch):
    for name in ("EMBEDDING_BASE_URL", "EMBEDDING_NAME", "EMBEDDING_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    dataset_path = Path(__file__).parents[1] / "evals/golden.json"
    report = run_evaluation(dataset_path, "bm25")
    baseline = report["modes"]["bm25"]
    assert report["case_count"] == 100 and report["k"] == 6
    assert baseline["answerable_count"] == 75 and baseline["unanswerable_count"] == 25
    assert baseline["error_count"] == 0 and baseline["scope_leak_count"] == 0
    assert baseline["hit_at_k"] == sum(item["hit"] for item in baseline["cases"] if item["expected_document_ids"]) / 75
    hybrid = run_evaluation(dataset_path, "hybrid")["modes"]["hybrid"]
    assert hybrid["status"] == "skipped"
    assert "hit_at_k" not in hybrid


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


def test_three_way_live_route_skips_without_real_embedding(monkeypatch, tmp_path):
    import json
    from pathlib import Path
    from navigator.evaluate import run_evaluation

    for name in ("EMBEDDING_BASE_URL", "EMBEDDING_NAME", "EMBEDDING_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    dataset = {
        "version": "live-route-test-v1",
        "provenance": {"name": "live-route-test"},
        "documents": [{"id": "orchid", "title": "Orchid notes", "body": "Orchid leaves are green.",
                       "collection": "test"}],
        "cases": [{"id": "orchid-query", "query": "orchid leaves", "relevant": ["orchid"],
                   "sections": ["Orchid leaves"]}],
    }
    dataset_path = tmp_path / "live-route-test.json"
    dataset_path.write_text(json.dumps(dataset), encoding="utf-8")
    result = run_evaluation(dataset_path, "live")
    assert result["modes"]["bm25"]["status"] == "completed"
    assert result["modes"]["bm25"]["case_count"] == 1
    assert result["modes"]["graph"]["status"] == "completed"
    assert result["modes"]["graph"]["case_count"] == 1
    assert all(result["modes"][key]["status"] == "skipped" for key in ("dense", "fusion"))
    assert "real embedding endpoint" in result["modes"]["dense"]["reason"]


def test_paired_fusion_reports_discordance_and_holm_adjustment():
    from navigator.evaluate import paired_fusion

    def route(misses):
        return {"cases": [{"id": str(index), "expected_document_ids": ["doc"], "hit": index not in misses}
                          for index in range(80)]}

    report = paired_fusion({
        "fusion": route({79}),
        "bm25": route(set(range(15))),
        "graph": route(set(range(10))),
        "dense": route({0, 1, 2, 79}),
    })
    assert report["bm25"]["wins"] == 15
    assert report["bm25"]["losses"] == 1
    assert report["bm25"]["passes"]
    assert report["graph"]["passes"]
    assert report["dense"]["p_holm"] == 0.125
    assert not report["dense"]["passes"]


def test_complete_chain_pairs_each_document_with_its_own_evidence():
    from navigator.evaluate import complete_chain

    case = {"evidence_chain": ["bridge", "answer"], "sections": ["handoff", "resolution"]}
    assert complete_chain(case, [
        {"document_id": "bridge", "quote": "the handoff"},
        {"document_id": "answer", "quote": "the resolution"},
    ])
    assert not complete_chain(case, [
        {"document_id": "bridge", "quote": "the resolution"},
        {"document_id": "answer", "quote": "the handoff"},
    ])
