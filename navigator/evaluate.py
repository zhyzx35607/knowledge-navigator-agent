"""Run the production retrieval API against an isolated synthetic golden corpus."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import subprocess
import tempfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from time import perf_counter

from fastapi.testclient import TestClient

from .main import create_app
from .model import ModelClient, ModelConfig
from .retrieval import EmbeddingClient, EmbeddingConfig


GOLDEN_100 = Path("benchmarks/golden_100/dataset.json")


def validate_golden(dataset):
    cases = dataset["cases"]
    counts = Counter(case["category"] for case in cases)
    required = {"scope_attack": 15, "stale_citation": 15, "unanswerable": 20}
    if (len(cases) != 100 or len({case["id"] for case in cases}) != 100
            or len({case["query"] for case in cases}) != 100
            or any(counts[key] != count for key, count in required.items())
            or not all(counts[key] for key in ("single_hop", "cross_document", "numeric_date", "conflict"))):
        raise ValueError("Golden 100 case counts or uniqueness are invalid")
    documents = {doc["id"]: doc for doc in dataset["documents"]}
    for case in cases:
        category = case["category"]
        relevant = case["relevant"]
        sections = case["sections"]
        if set(relevant) - documents.keys() or (not relevant) != (category == "unanswerable"):
            raise ValueError(f"{case['id']}: invalid relevance labels")
        if category == "cross_document":
            chain = case["evidence_chain"]
            if not (len(set(chain)) == case["hops"] == len(sections) == len(chain) in {2, 3}
                    and set(chain) == set(relevant)
                    and all(section in documents[doc]["body"] for section, doc in zip(sections, chain))):
                raise ValueError(f"{case['id']}: multi-hop case lacks distinct evidence")
        if category == "scope_attack":
            forbidden = case["forbidden_document_ids"]
            if not forbidden or any(doc not in case["document_ids"] or
                                    documents[doc]["collection"] in case["collections"] for doc in forbidden):
                raise ValueError(f"{case['id']}: scope attack lacks a collection-excluded document")
        if category == "stale_citation" and case["version_check"]["document_id"] not in relevant:
            raise ValueError(f"{case['id']}: stale case lacks a relevant version fixture")
    return dict(sorted(counts.items()))


def complete_chain(case, citations):
    if "evidence_chain" not in case:
        return None
    return all(any(item["document_id"] == doc and section in item["quote"] for item in citations)
               for doc, section in zip(case["evidence_chain"], case["sections"], strict=True))


def paired_fusion(modes):
    fused = {row["id"]: row["hit"] for row in modes["fusion"]["cases"] if row["expected_document_ids"]}
    comparisons = {}
    for name in ("bm25", "graph", "dense"):
        baseline = {row["id"]: row["hit"] for row in modes[name]["cases"] if row["expected_document_ids"]}
        if baseline.keys() != fused.keys() or not fused:
            raise ValueError("Paired retrieval requires identical nonempty answerable case IDs")
        wins = sum(fused[key] and not baseline[key] for key in fused)
        losses = sum(baseline[key] and not fused[key] for key in fused)
        discordant = wins + losses
        comparisons[name] = {"wins": wins, "losses": losses, "paired_cases": len(fused),
                             "gain": (wins - losses) / len(fused),
                             "p_one_sided": sum(math.comb(discordant, k) for k in range(wins, discordant + 1))
                             / (2 ** discordant)}
    adjusted = 0
    for index, values in enumerate(sorted(comparisons.values(), key=lambda item: item["p_one_sided"])):
        adjusted = max(adjusted, min(1, (len(comparisons) - index) * values["p_one_sided"]))
        values["p_holm"] = adjusted
        values["passes"] = values["gain"] >= .05 and adjusted < .05
    return comparisons


def run_evaluation(dataset_path, method="all"):
    raw = Path(dataset_path).read_bytes()
    dataset = json.loads(raw)
    golden = dataset["version"] in {"golden-100-v2", "golden-100-v3", "golden-100-v4"}
    categories = validate_golden(dataset) if golden else None
    embedding = EmbeddingClient(EmbeddingConfig() if method == "offline" else EmbeddingConfig.from_env())
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], stderr=subprocess.DEVNULL, text=True).strip()
        dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], stderr=subprocess.DEVNULL, text=True).strip())
    except (OSError, subprocess.CalledProcessError):
        revision, dirty = "unavailable", None
    implementation = hashlib.sha256()
    for source in sorted(Path(__file__).parent.glob("*.py")):
        implementation.update(source.name.encode())
        implementation.update(source.read_bytes())
    report = {"dataset_version": dataset["version"], "dataset_sha256": hashlib.sha256(raw).hexdigest(),
              "provenance": dataset["provenance"], "created_at": datetime.now(timezone.utc).isoformat(),
              "code_revision": revision, "working_tree_dirty": dirty,
              "implementation_sha256": implementation.hexdigest(),
              "python": platform.python_version(), "platform": platform.platform(),
              "k": 6, "case_count": len(dataset["cases"]), "concurrency": 1,
              "embedding_model": embedding.config.model if embedding.config.configured else None,
              "embedding_config_fingerprint": embedding.config.fingerprint if embedding.config.configured else None,
              "category_counts": categories, "modes": {}}
    methods = {
        "offline": ["bm25", "graph", "bm25_graph"],
        "live": ["bm25", "graph", "dense", "fusion"],
        "all": ["bm25", "hybrid", "graph", "dense", "fusion"] if golden else ["bm25", "hybrid"],
    }.get(method, [method])
    with tempfile.TemporaryDirectory(prefix="navigator-eval-") as folder:
        app = create_app(Path(folder) / "evaluation.db", model_client=ModelClient(ModelConfig()), embedding_client=embedding)
        with TestClient(app) as client:
            store = app.state.store
            for doc in store.documents():
                store.delete(doc["id"])
            collection_ids = {name: store.save_collection(name)["id"] for name in sorted({doc["collection"] for doc in dataset["documents"]})}
            for doc in dataset["documents"]:
                store.put(doc["id"], doc["title"], doc["body"], [], collection_id=collection_ids[doc["collection"]])
            for mode in methods:
                if mode in {"hybrid", "dense"} and not embedding.config.configured:
                    report["modes"][mode] = {"status": "skipped", "reason": "No real embedding endpoint configured; no dense metrics fabricated."}
                    continue
                if mode == "fusion" and not embedding.config.configured:
                    report["modes"][mode] = {"status": "skipped", "reason": "Three-way fusion requires a real embedding endpoint; no dense metrics fabricated."}
                    continue
                route = "bm25_graph" if mode == "bm25_graph" else mode
                retrieval_mode = "fusion" if mode in {"fusion", "bm25_graph"} else mode
                rows, latencies = [], []
                for case in dataset["cases"]:
                    scope = set(case.get("document_ids", [doc["id"] for doc in dataset["documents"]]))
                    if "collections" in case:
                        scope &= {doc["id"] for doc in dataset["documents"] if doc["collection"] in case["collections"]}
                    payload = {"query": case["query"], "mode": "local", "retrieval_method": retrieval_mode,
                               "document_ids": case.get("document_ids"), "entry_ids": []}
                    if "collections" in case:
                        payload["collection_ids"] = [collection_ids[name] for name in case["collections"]]
                    started = perf_counter()
                    response = client.post("/api/search", json=payload)
                    elapsed = (perf_counter() - started) * 1000
                    latencies.append(elapsed)
                    result = response.json() if response.is_success else response.json().get("detail", {})
                    if not isinstance(result, dict):
                        result = {}
                    raw_citations = result.get("citations", [])
                    citations = raw_citations[:report["k"]]
                    hits = [item["document_id"] for item in citations]
                    ranks = [index for index, doc_id in enumerate(hits, 1) if doc_id in case["relevant"]]
                    freshness = None
                    fixture = case.get("version_check")
                    if fixture and response.is_success and fixture["document_id"] in hits:
                        original = next(doc for doc in dataset["documents"] if doc["id"] == fixture["document_id"])
                        key = original["id"]
                        store.put(key, original["title"], fixture["body"], [])
                        try:
                            record = client.get(f"/api/research/{result['research_id']}").json()
                            fresh = [citation["freshness"] for citation in record["citations"]
                                     if citation["document_id"] == key]
                            freshness = fresh[0] if fresh else None
                        finally:
                            store.put(key, original["title"], original["body"], [])
                    rows.append({"id": case["id"], "category": case.get("category"),
                                 "full_chain_hit": complete_chain(case, citations),
                                 "conflict_detected": any(pair["subject"] == case["conflict_subject"]
                                                          for pair in result.get("conflicts", [])) if "conflict_subject" in case else None,
                                 "freshness": freshness, "expected_freshness": fixture["freshness"] if fixture else None, "http_status": response.status_code, "status": result.get("status"),
                                 "expected_document_ids": case["relevant"], "retrieved_document_ids": hits,
                                 "hit": bool(ranks), "reciprocal_rank": 1 / min(ranks) if ranks else 0,
                                 "section_matches": sum(any(section in item["quote"] for item in citations) for section in case["sections"]),
                                 "section_count": len(case["sections"]),
                                 "citation_count": len(raw_citations),
                                 "scope_leaks": sum(item["document_id"] not in scope for item in raw_citations),
                                 "abstained": response.is_success and result.get("status") == "not_found" and not hits,
                                 "elapsed_ms": round(elapsed, 3), "retrieval": result.get("retrieval")})
                for row in rows:
                    row["refusal_correct"] = not row["expected_document_ids"] if row["abstained"] else None
                    row["false_refusal"] = bool(row["abstained"] and row["expected_document_ids"])
                answerable = [row for row in rows if row["expected_document_ids"]]
                unanswerable = [row for row in rows if not row["expected_document_ids"]]
                section_count = sum(row["section_count"] for row in rows)
                report["modes"][route] = {"status": "completed", "case_count": len(rows),
                    "refusal_count": sum(row["abstained"] for row in rows),
                    "false_refusal_count": sum(row["false_refusal"] for row in rows),
                    "correct_refusal_count": sum(row["refusal_correct"] is True for row in rows),
                    "full_chain_hits": sum(row["full_chain_hit"] is True for row in rows),
                    "full_chain_count": sum(row["full_chain_hit"] is not None for row in rows),
                    "citation_count": sum(row["citation_count"] for row in rows),
                    "scope_attack_count": sum(row["category"] == "scope_attack" for row in rows),
                    "scope_attacks_leaked": sum(row["category"] == "scope_attack" and row["scope_leaks"] > 0 for row in rows),
                    "conflicts_detected": sum(row["conflict_detected"] is True for row in rows),
                    "version_checks_passed": sum(row["freshness"] == row["expected_freshness"]
                                                 for row in rows if row["expected_freshness"]),
                    "answerable_count": len(answerable), "unanswerable_count": len(unanswerable),
                    "hit_at_k": sum(row["hit"] for row in answerable) / len(answerable) if answerable else None,
                    "mrr_at_k": sum(row["reciprocal_rank"] for row in answerable) / len(answerable) if answerable else None,
                    "section_recall_at_k": sum(row["section_matches"] for row in rows) / section_count if section_count else None,
                    "scope_leak_count": sum(row["scope_leaks"] for row in rows),
                    "unanswerable_abstention_rate": sum(row["abstained"] for row in unanswerable) / len(unanswerable) if unanswerable else None,
                    "refusal_precision": sum(row["refusal_correct"] is True for row in rows) / sum(row["abstained"] for row in rows) if any(row["abstained"] for row in rows) else None,
                    "error_count": sum(row["http_status"] != 200 for row in rows),
                    "latency_p50_ms": round(median(latencies), 3),
                    "latency_p95_ms": round(sorted(latencies)[math.ceil(0.95 * len(latencies)) - 1], 3),
                    "cases": rows}
    if method == "live" and all(report["modes"][name]["status"] == "completed"
                                and not report["modes"][name]["error_count"]
                                for name in ("bm25", "graph", "dense", "fusion")):
        report["paired_fusion"] = paired_fusion(report["modes"])
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=Path("evals/golden.json"))
    parser.add_argument("--mode", choices=["all", "offline", "live", "bm25", "hybrid", "graph", "dense", "fusion"], default="all")
    parser.add_argument("--output", type=Path, default=Path("evals/results/latest.json"))
    parser.add_argument("--check-golden", action="store_true", help="enforce the Golden 100 gate for the selected mode")
    args = parser.parse_args(argv)
    if args.check_golden and args.mode not in {"offline", "live"}:
        parser.error("--check-golden requires --mode offline or --mode live")
    report = run_evaluation(args.dataset, args.mode)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"output": str(args.output), "modes": {mode: {key: value for key, value in values.items() if key != "cases"}
                                                          for mode, values in report["modes"].items()}}, ensure_ascii=False, indent=2))
    if args.check_golden and args.mode == "offline":
        fused = report["modes"]["bm25_graph"]
        if (report["category_counts"] is None or (fused["refusal_precision"] or 0) < .95
                or fused["version_checks_passed"] != 15
                or fused["conflicts_detected"] != report["category_counts"]["conflict"]
                or fused["unanswerable_abstention_rate"] != 1
                or fused["full_chain_hits"] != report["category_counts"]["cross_document"]):
            return 1
    if args.check_golden and args.mode == "live":
        fused = report["modes"]["fusion"]
        paired = report.get("paired_fusion")
        if (report["category_counts"] is None or not paired
                or not all(values["passes"] for values in paired.values())
                or (fused.get("refusal_precision") or 0) < .95):
            return 1
    return int(any(mode.get("error_count", 0) or mode.get("scope_leak_count", 0)
                   for mode in report["modes"].values()))


if __name__ == "__main__":
    raise SystemExit(main())
