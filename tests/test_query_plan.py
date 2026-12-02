import json
import subprocess
import sys

from navigator.query_plan import build_plan, execute_plan, replay, score_coverage


def test_coverage_gate_distinguishes_complete_partial_and_irrelevant_evidence():
    plan = build_plan("Who owns the launch and when is the review?")
    complete = [
        {"citation_id": "a", "quote": "Mina owns the launch."},
        {"citation_id": "b", "quote": "The review is scheduled for Friday."},
    ]
    partial = complete[:1]
    irrelevant = [{"citation_id": "x", "quote": "The garden has three orchids."}]
    full = score_coverage(plan, complete)
    assert full.ready and full.covered_facets == 2
    assert [f.supported for f in full.facets] == [True, True]
    assert not score_coverage(plan, partial).ready
    off_topic = score_coverage(plan, irrelevant)
    assert not off_topic.ready and off_topic.covered_facets == 0


def test_planner_executes_configured_stages_and_bounds_expansion_depth():
    plan = build_plan("launch owner?", adapters=("lexical", "semantic"), max_expansion_depth=1)
    seen = []

    def adapter(name):
        def run(query, source, facet, depth):
            seen.append((name, query, depth))
            return [{"citation_id": name, "quote": "Mina owns the launch."}]
        return run

    evidence, trace = execute_plan(plan, {"lexical": adapter("lexical"), "semantic": adapter("semantic")})
    assert len(evidence) == 2
    assert [row[2] for row in seen] == [0, 1]
    assert [row["adapter"] for row in trace] == ["lexical", "semantic"]


def test_replay_cli_emits_plan_and_not_ready_for_partial_fixture():
    payload = {"question": "Who owns launch and when is review?", "adapters": ["lexical"],
               "evidence": [{"citation_id": "a", "quote": "Mina owns launch."}]}
    result = replay(payload)
    assert result["coverage"]["decision"] == "insufficient_coverage"
    proc = subprocess.run([sys.executable, "-m", "navigator.query_plan"], input=json.dumps(payload),
                          text=True, capture_output=True, check=True)
    output = json.loads(proc.stdout)
    assert output["plan"]["stages"][0]["adapter"] == "lexical"
    assert output["coverage"]["ready"] is False
