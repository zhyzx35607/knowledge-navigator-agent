import json
import subprocess
import sys

from navigator.planner import evaluate_coverage, plan_query


def test_planner_coverage_complete_missing_conflict_and_budget():
    plan = plan_query("What is Alpha? And what is Beta?", max_steps=2)
    complete = [{"citation_id": "a", "document_id": "a", "quote": "Alpha is ready."},
                {"citation_id": "b", "document_id": "b", "quote": "Beta is ready."}]
    assert evaluate_coverage(plan, complete)["status"] == "supported"

    missing = evaluate_coverage(plan, complete[:1])
    assert missing["stop"] and missing["gaps"][0]["code"] == "unsupported_claim"

    # Existing conflict evaluator intentionally recognizes explicit fact forms across documents.
    conflict_plan = plan_query("What is Alpha?")
    def citation(cid, quote):
        return {"citation_id": cid, "document_id": cid, "version": 1, "title": cid,
                "digest": cid, "quote": quote}
    conflicting = evaluate_coverage(conflict_plan, [
        citation("a", "Alpha = 1."), citation("c", "Alpha = 2.")])
    assert conflicting["stop"] and conflicting["gaps"][-1]["code"] == "contradictory_sources"
    exhausted = evaluate_coverage(plan, complete[:1], completed_steps=2)
    assert exhausted["reason"] == "step_budget_exhausted"


def test_planner_cli_is_offline_and_machine_readable():
    result = subprocess.run([sys.executable, "-m", "navigator.planner", "List project owners"],
                            check=True, capture_output=True, text=True)
    payload = json.loads(result.stdout)
    assert payload["plan"]["answer_form"] == "list"
    assert payload["coverage"]["status"] == "stop"
