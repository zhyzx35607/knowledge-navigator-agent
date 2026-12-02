"""Deterministic, evidence-aware retrieval planning and replay.

Plans keep requested facets separate from retrieval stages so a successful search
is not confused with evidence that actually supports the question.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping


@dataclass(frozen=True)
class Facet:
    id: str
    query: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class SourceConstraint:
    document_ids: tuple[str, ...] = ()
    source_types: tuple[str, ...] = ()


@dataclass(frozen=True)
class RetrievalStage:
    name: str
    adapter: str
    facet_ids: tuple[str, ...]
    depth: int


@dataclass(frozen=True)
class QueryPlan:
    question: str
    facets: tuple[Facet, ...]
    source: SourceConstraint
    stages: tuple[RetrievalStage, ...]
    max_expansion_depth: int


@dataclass(frozen=True)
class FacetCoverage:
    facet_id: str
    supported: bool
    evidence_ids: tuple[str, ...]
    matched_terms: tuple[str, ...]


@dataclass(frozen=True)
class CoverageReport:
    ready: bool
    threshold: float
    covered_facets: int
    total_facets: int
    coverage: float
    facets: tuple[FacetCoverage, ...]
    decision: str


def _terms(text: str) -> tuple[str, ...]:
    # Keep Unicode words, discard punctuation and short connective words.
    words = re.findall(r"[^\W_]+", text.casefold(), flags=re.UNICODE)
    stop = {"what", "when", "where", "which", "who", "why", "how", "the", "and", "for", "with",
            "from", "that", "this", "are", "was", "were", "does", "did", "have", "has", "into",
            "about", "tell", "me", "please", "的", "了", "和", "是", "在", "什么", "如何", "哪些", "吗"}
    return tuple(dict.fromkeys(w for w in words if len(w) > 1 and w not in stop))


def parse_facets(question: str) -> tuple[Facet, ...]:
    """Split explicit multi-part questions deterministically, with safe fallback."""
    text = question.strip()
    if not text:
        raise ValueError("question must not be empty")
    # Coordinated question clauses usually signal independent requested facts.
    parts = re.split(r"\s*(?:[?？;；]|\band\b|\balso\b|\b以及\b|\b并且\b|\b还有\b)\s*", text, flags=re.I)
    parts = [p.strip(" ，,。.") for p in parts if _terms(p)]
    if not parts:
        parts = [text]
    facets = []
    for part in parts[:8]:
        terms = _terms(part)
        facets.append(Facet(f"facet-{len(facets) + 1}", part, terms))
    return tuple(facets)


def build_plan(question: str, *, adapters: tuple[str, ...] = ("lexical", "metadata", "semantic"),
               source: SourceConstraint | None = None, max_expansion_depth: int = 2) -> QueryPlan:
    if not 0 <= max_expansion_depth <= 5:
        raise ValueError("max_expansion_depth must be between 0 and 5")
    allowed = {"lexical", "metadata", "semantic"}
    if not adapters or any(a not in allowed for a in adapters):
        raise ValueError("adapters must contain lexical, metadata, and/or semantic")
    facets = parse_facets(question)
    stages = tuple(RetrievalStage(f"{adapter}-{i + 1}", adapter, tuple(f.id for f in facets),
                                  min(max_expansion_depth, i)) for i, adapter in enumerate(adapters))
    return QueryPlan(question.strip(), facets, source or SourceConstraint(), stages, max_expansion_depth)


def execute_plan(plan: QueryPlan, adapters: Mapping[str, Callable[..., list[dict[str, Any]]]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Run stages in declared order; adapters receive query, source, facet, depth."""
    evidence: dict[str, dict[str, Any]] = {}
    trace = []
    for stage in plan.stages:
        adapter = adapters.get(stage.adapter)
        if adapter is None:
            raise ValueError(f"no configured adapter for {stage.adapter}")
        count = 0
        for facet_id in stage.facet_ids:
            facet = next(f for f in plan.facets if f.id == facet_id)
            results = adapter(facet.query, plan.source, facet, stage.depth) or []
            for result in results:
                identifier = str(result.get("citation_id") or result.get("id") or "")
                if not identifier:
                    continue
                evidence.setdefault(identifier, dict(result, citation_id=identifier))
                count += 1
        trace.append({"stage": stage.name, "adapter": stage.adapter, "depth": stage.depth,
                      "result_count": count})
    return list(evidence.values()), trace


def score_coverage(plan: QueryPlan, evidence: list[Mapping[str, Any]], *, threshold: float = 1.0) -> CoverageReport:
    if not 0 < threshold <= 1:
        raise ValueError("threshold must be in (0, 1]")
    facet_reports = []
    for facet in plan.facets:
        hits = []
        matched = set()
        for item in evidence:
            content = " ".join(str(item.get(k, "")) for k in ("title", "quote", "text", "content", "summary"))
            content_terms = set(_terms(content))
            common = set(facet.terms) & content_terms
            if facet.terms and len(common) / len(facet.terms) >= 0.5:
                hits.append(str(item.get("citation_id") or item.get("id") or ""))
                matched.update(common)
        facet_reports.append(FacetCoverage(facet.id, bool(hits), tuple(sorted(set(filter(None, hits)))),
                                           tuple(sorted(matched))))
    covered = sum(f.supported for f in facet_reports)
    coverage = covered / len(facet_reports) if facet_reports else 0.0
    ready = coverage >= threshold
    return CoverageReport(ready, threshold, covered, len(facet_reports), coverage, tuple(facet_reports),
                          "ready" if ready else "insufficient_coverage")


def replay(payload: Mapping[str, Any]) -> dict[str, Any]:
    plan = build_plan(payload["question"], adapters=tuple(payload.get("adapters", ("lexical", "metadata", "semantic"))),
                      source=SourceConstraint(tuple(payload.get("document_ids", ())),
                                              tuple(payload.get("source_types", ()))),
                      max_expansion_depth=int(payload.get("max_expansion_depth", 2)))
    evidence = payload.get("evidence", [])
    if not isinstance(evidence, list):
        raise ValueError("evidence must be a JSON array")
    report = score_coverage(plan, evidence, threshold=float(payload.get("coverage_threshold", 1.0)))
    return {"plan": asdict(plan), "evidence_count": len(evidence), "coverage": asdict(report)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay retrieval evidence against a deterministic query plan")
    parser.add_argument("input", nargs="?", help="JSON fixture path; reads stdin when omitted")
    args = parser.parse_args(argv)
    try:
        raw = Path(args.input).read_text(encoding="utf-8") if args.input else sys.stdin.read()
        print(json.dumps(replay(json.loads(raw)), ensure_ascii=False, indent=2))
        return 0
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        print(json.dumps({"error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
