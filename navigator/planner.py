"""Deterministic, evidence-constrained retrieval planning."""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from typing import Literal

from .verification import conflicts


@dataclass(frozen=True)
class RetrievalStep:
    id: str
    intent: str
    query: str
    depends_on: tuple[str, ...]
    requires: tuple[str, ...]
    budget: int


@dataclass(frozen=True)
class QueryPlan:
    question: str
    answer_form: str
    steps: tuple[RetrievalStep, ...]
    max_steps: int


def plan_query(question: str, max_steps: int = 6) -> QueryPlan:
    """Build a bounded plan without a model; each requested facet gets a retrieval intent."""
    if not isinstance(question, str) or not question.strip():
        raise ValueError("question must be non-empty")
    if type(max_steps) is not int or not 1 <= max_steps <= 32:
        raise ValueError("max_steps must be between 1 and 32")
    text = question.strip()
    form = ("comparison" if re.search(r"\b(compare|versus|vs)\b|比较|区别", text, re.I)
            else "list" if re.search(r"\b(list|which|what are)\b|哪些|列出", text, re.I)
            else "summary" if re.search(r"\b(summarize|summary|explain)\b|总结|解释", text, re.I)
            else "fact")
    # Split explicit multi-part questions while preserving the original query as fallback.
    facets = [part.strip(" ?。？！\t") for part in re.split(r"\s+(?:and|also)\s+|[?？;；]|以及|并且", text, flags=re.I)
              if part.strip(" ?。？！\t")]
    facets = facets[:max_steps]
    steps = tuple(RetrievalStep(f"retrieve_{i+1}", "retrieve", facet or text,
                                (f"retrieve_{i}",) if i > 1 else (),
                                ("direct_source_support",), 1)
                  for i, facet in enumerate(facets))
    return QueryPlan(text, form, steps, max_steps)


def evaluate_coverage(plan: QueryPlan, evidence: list[dict], completed_steps: int | None = None) -> dict:
    """Report missing plan facets and cross-source contradictions in machine-readable form."""
    completed = len(plan.steps) if completed_steps is None else max(0, completed_steps)
    supported = []
    missing = []
    for step in plan.steps:
        hits = [item for item in evidence if step.query.casefold() in item.get("quote", "").casefold()
                or any(token.casefold() in item.get("quote", "").casefold()
                       for token in re.findall(r"\w+", step.query) if len(token) > 2)]
        (supported if hits else missing).append({"step_id": step.id, "query": step.query,
                                                   "citation_ids": [x.get("citation_id") for x in hits]})
    exhausted = completed >= plan.max_steps and bool(missing)
    # The shared conflict detector consumes full citation records. Ignore incomplete
    # records for contradiction analysis while still evaluating their coverage text.
    complete_evidence = [item for item in evidence if all(key in item for key in
                         ("citation_id", "document_id", "version", "title", "digest", "quote"))]
    conflict_list = conflicts(complete_evidence)
    gaps = ([{"code": "unsupported_claim", **item} for item in missing]
            + ([{"code": "contradictory_sources", "conflicts": conflict_list}] if conflict_list else []))
    stop = bool(gaps) or exhausted
    return {"status": "stop" if stop else "supported", "stop": stop,
            "reason": "step_budget_exhausted" if exhausted else "evidence_gap" if gaps else None,
            "supported": supported, "gaps": gaps, "conflicts": conflict_list,
            "steps_completed": completed, "step_budget": plan.max_steps}


def _json(plan: QueryPlan) -> dict:
    return {"plan": {**asdict(plan), "steps": [asdict(step) for step in plan.steps]}}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("question")
    parser.add_argument("--max-steps", type=int, default=6)
    parser.add_argument("--evidence-json", help="path to JSON array of evidence objects")
    args = parser.parse_args(argv)
    plan = plan_query(args.question, args.max_steps)
    evidence = json.load(open(args.evidence_json, encoding="utf-8")) if args.evidence_json else []
    print(json.dumps({**_json(plan), "coverage": evaluate_coverage(plan, evidence)}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
