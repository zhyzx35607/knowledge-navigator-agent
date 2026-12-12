"""Deterministic behavioral verification for evidence-subgraph retrieval."""

from __future__ import annotations

import argparse
import heapq
import json
import math
import sys
from collections import defaultdict
from typing import Any, Iterable

from .models import Edge, EvidenceGraph, Node, Source
from .retrieval import retrieve
from .synthetic import SyntheticCase, make_random_case, make_scenario


def _entity_id(entity: Any) -> str:
    if isinstance(entity, str):
        return entity
    if isinstance(entity, dict):
        return str(entity["id"])
    return str(entity.id)


def _entity_map(entities: Any) -> dict[str, Any]:
    if isinstance(entities, dict):
        return {str(key): value for key, value in entities.items()}
    return {_entity_id(entity): entity for entity in entities}


def _edge_endpoints(edge: Any) -> tuple[str, str]:
    if isinstance(edge, dict):
        return str(edge["source"]), str(edge["target"])
    return str(edge.source), str(edge.target)


def _source_ids(entity: Any) -> tuple[str, ...]:
    if isinstance(entity, dict):
        values = entity.get("source_ids", ())
    else:
        values = getattr(entity, "source_ids", ())
    return tuple(str(value) for value in (values or ()))


def _connected_components(node_ids: Iterable[str], edges: Iterable[Any]) -> list[set[str]]:
    remaining = set(node_ids)
    neighbors: dict[str, set[str]] = defaultdict(set)
    for edge in edges:
        left, right = _edge_endpoints(edge)
        if left in remaining and right in remaining:
            neighbors[left].add(right)
            neighbors[right].add(left)

    components: list[set[str]] = []
    while remaining:
        first = min(remaining)
        component = {first}
        stack = [first]
        remaining.remove(first)
        while stack:
            current = stack.pop()
            for neighbor in neighbors[current] & remaining:
                remaining.remove(neighbor)
                component.add(neighbor)
                stack.append(neighbor)
        components.append(component)
    return components


def validate_result(
    case: SyntheticCase,
    result: Any,
    *,
    token_budget: int,
    max_cost: float,
) -> dict[str, Any]:
    """Raise on malformed, over-budget, or internally disconnected output."""
    selected_nodes = _entity_map(result.nodes)
    selected_edges = _entity_map(result.edges)
    selected_sources = _entity_map(result.sources)
    node_ids = set(selected_nodes)
    edge_ids = set(selected_edges)
    source_ids = set(selected_sources)

    unknown_nodes = node_ids - set(case.graph.nodes)
    unknown_edges = edge_ids - set(case.graph.edges)
    unknown_sources = source_ids - set(case.graph.sources)
    if unknown_nodes or unknown_edges or unknown_sources:
        raise AssertionError(
            f"retrieval returned unknown entities: nodes={sorted(unknown_nodes)}, "
            f"edges={sorted(unknown_edges)}, sources={sorted(unknown_sources)}"
        )

    for edge_id, edge in selected_edges.items():
        left, right = _edge_endpoints(edge)
        if left not in node_ids or right not in node_ids:
            raise AssertionError(f"selected edge {edge_id} has an unselected endpoint")

    omitted = set(str(value) for value in result.omitted_anchors)
    unknown_omitted = omitted - set(case.anchors)
    if unknown_omitted:
        raise AssertionError(f"retrieval reported unknown omitted anchors {sorted(unknown_omitted)}")
    if omitted & node_ids:
        raise AssertionError(f"retrieval both selected and omitted anchors {sorted(omitted & node_ids)}")
    missing_omissions = set(case.anchors) - node_ids - omitted
    if missing_omissions:
        raise AssertionError(f"unselected anchors were not reported as omitted {sorted(missing_omissions)}")
    included_anchors = [anchor for anchor in case.anchors if anchor in node_ids and anchor not in omitted]
    components = _connected_components(node_ids, selected_edges.values())
    if node_ids and len(components) != 1:
        raise AssertionError("selected evidence nodes do not form one connected subgraph")
    if len(included_anchors) > 1:
        component_for = {node: index for index, component in enumerate(components) for node in component}
        component_indexes = {component_for.get(anchor) for anchor in included_anchors}
        if None in component_indexes or len(component_indexes) != 1:
            raise AssertionError(f"included anchors are not connected: {included_anchors}")

    for entity_id, entity in (*selected_nodes.items(), *selected_edges.items()):
        missing = set(_source_ids(entity)) - source_ids
        if missing:
            raise AssertionError(f"entity {entity_id} has unattributed source references {sorted(missing)}")

    token_count = int(result.token_count)
    total_cost = float(result.total_cost)
    summed_cost = sum(
        float(edge.get("cost", 0) if isinstance(edge, dict) else getattr(edge, "cost", 0))
        for edge in selected_edges.values()
    )
    incomplete = bool(result.incomplete_search)
    omitted_reasons = getattr(result, "omitted_reasons", {})
    reported_unreachable = set(getattr(result, "unreachable_anchors", ()))
    for anchor in omitted:
        reason = omitted_reasons.get(anchor)
        if reason is None:
            raise AssertionError(f"omitted anchor {anchor!r} has no reported reason")
        if reason == "unreachable" and not incomplete and anchor not in reported_unreachable:
            raise AssertionError(f"complete search failed to list unreachable anchor {anchor!r}")
        if reason == "search_incomplete" and anchor in reported_unreachable:
            raise AssertionError(f"incomplete search mislabeled anchor {anchor!r} as unreachable")
    if not incomplete and not reported_unreachable.issubset(omitted):
        raise AssertionError("unreachable anchors must also be reported as omitted")
    if token_count < 0 or token_count > token_budget:
        raise AssertionError(f"token budget exceeded: {token_count} > {token_budget}")
    if not math.isfinite(total_cost) or total_cost < 0 or total_cost > max_cost + 1e-9:
        raise AssertionError(f"invalid or over-budget total cost {total_cost} (limit {max_cost})")
    if abs(summed_cost - total_cost) > 1e-8:
        raise AssertionError(f"reported cost {total_cost} differs from selected edge sum {summed_cost}")

    return {
        "node_count": len(node_ids),
        "edge_count": len(edge_ids),
        "source_count": len(source_ids),
        "token_count": token_count,
        "total_cost": total_cost,
        "omitted_anchors": sorted(omitted),
        "included_anchors": included_anchors,
        "incomplete_search": incomplete,
        "unreachable_anchors": sorted(reported_unreachable),
        "expansions": int(result.expansions),
    }


def exact_steiner_cost(graph: EvidenceGraph, anchors: Iterable[str]) -> float:
    """Compute exact unconstrained undirected Steiner cost for small graphs.

    This Dreyfus-Wagner dynamic program is exponential in the number of anchors
    and is used only by the small-graph verifier. Parallel/directed records are
    treated as links with the cheapest available nonnegative cost.
    """
    terminals = tuple(sorted(set(anchors)))
    if len(terminals) <= 1:
        return 0.0
    vertices = tuple(sorted(graph.nodes))
    if any(anchor not in graph.nodes for anchor in terminals):
        return math.inf
    adjacency: dict[str, list[tuple[str, float]]] = {vertex: [] for vertex in vertices}
    for edge in graph.edges.values():
        cost = float(edge.cost)
        if cost < 0 or not math.isfinite(cost):
            raise ValueError(f"invalid traversal cost on {edge.id}")
        adjacency[edge.source].append((edge.target, cost))
        adjacency[edge.target].append((edge.source, cost))

    def propagate(bases: dict[str, float]) -> dict[str, float]:
        distances = dict(bases)
        queue = [(value, node) for node, value in distances.items()]
        heapq.heapify(queue)
        while queue:
            distance, current = heapq.heappop(queue)
            if distance != distances[current]:
                continue
            for neighbor, cost in adjacency[current]:
                candidate = distance + cost
                if candidate < distances.get(neighbor, math.inf):
                    distances[neighbor] = candidate
                    heapq.heappush(queue, (candidate, neighbor))
        return distances

    table: dict[int, dict[str, float]] = {}
    for index, terminal in enumerate(terminals):
        table[1 << index] = propagate({terminal: 0.0})

    full_mask = (1 << len(terminals)) - 1
    for mask in range(1, full_mask + 1):
        if mask & (mask - 1) == 0:
            continue
        bases: dict[str, float] = {}
        subset = (mask - 1) & mask
        while subset:
            other = mask ^ subset
            if other and subset < other:
                first = table[subset]
                second = table[other]
                for vertex in vertices:
                    cost = first.get(vertex, math.inf) + second.get(vertex, math.inf)
                    if cost < bases.get(vertex, math.inf):
                        bases[vertex] = cost
            subset = (subset - 1) & mask
        table[mask] = propagate(bases)
    return min(table[full_mask].values(), default=math.inf)


def _run_case(
    case: SyntheticCase,
    *,
    token_budget: int = 100_000,
    max_cost: float = 10_000.0,
    max_expansions: int = 100_000,
    compare_small_exhaustive: bool = False,
) -> dict[str, Any]:
    result = retrieve(
        case.graph,
        case.anchors,
        max_cost=max_cost,
        token_budget=token_budget,
        max_expansions=max_expansions,
    )
    row = {"case": case.name, **validate_result(case, result, token_budget=token_budget, max_cost=max_cost)}
    if compare_small_exhaustive and len(case.graph.nodes) <= 12 and len(case.anchors) <= 8:
        exact = exact_steiner_cost(case.graph, case.anchors)
        can_compare = (
            math.isfinite(exact)
            and not result.incomplete_search
            and not row["omitted_anchors"]
        )
        gap = float(result.total_cost) - exact if can_compare else None
        if not math.isfinite(exact):
            comparison_status = "no_connected_subgraph_exists"
        elif result.incomplete_search:
            comparison_status = "search_incomplete"
        elif row["omitted_anchors"]:
            comparison_status = "anchors_omitted_under_budget_or_cost_limit"
        else:
            comparison_status = "compared"
        row["optimality"] = {
            "exact_unconstrained_cost": exact if math.isfinite(exact) else None,
            "heuristic_cost": float(result.total_cost),
            "gap": gap,
            "ratio": (float(result.total_cost) / exact if exact > 0 else (1.0 if result.total_cost == 0 else None))
            if can_compare
            else None,
            "comparison_status": comparison_status,
            "scope": "cost comparison ignores text/provenance token budget and search-expansion limits",
        }
    return row


def _verify_incomplete_status() -> dict[str, Any]:
    source = Source(id="s", uri="synthetic://scenario/expansion-limit")
    nodes = {f"n{i:03d}": Node(id=f"n{i:03d}", text="x", source_ids=("s",)) for i in range(80)}
    edges: dict[str, Edge] = {}
    for i in range(79):
        left, right = f"n{i:03d}", f"n{i + 1:03d}"
        edges[f"f{i:03d}"] = Edge(id=f"f{i:03d}", source=left, target=right, cost=1, source_ids=("s",))
        edges[f"r{i:03d}"] = Edge(id=f"r{i:03d}", source=right, target=left, cost=1, source_ids=("s",))
    case = SyntheticCase(EvidenceGraph(nodes, edges, {"s": source}), ("n000", "n079"), "expansion-limit")
    result = retrieve(case.graph, case.anchors, max_cost=1000, token_budget=100_000, max_expansions=1)
    if not bool(result.incomplete_search):
        raise AssertionError("search-limit case did not report incomplete_search")
    return {"case": case.name, "incomplete_search": True, "expansions": int(result.expansions)}


def _verify_edge_cost_budget() -> dict[str, Any]:
    source = Source(id="s", uri="synthetic://scenario/edge-cost-budget")
    nodes = {
        "a": Node(id="a", text="anchor a", source_ids=("s",)),
        "b": Node(id="b", text="anchor b", source_ids=("s",)),
    }
    edges = {"ab": Edge(id="ab", source="a", target="b", cost=3, source_ids=("s",))}
    case = SyntheticCase(EvidenceGraph(nodes, edges, {"s": source}), ("a", "b"), "edge-cost-budget")
    result = retrieve(case.graph, case.anchors, max_cost=1, token_budget=10_000)
    report = validate_result(case, result, token_budget=10_000, max_cost=1)
    if result.omitted_reasons.get("b") != "edge_cost_budget":
        raise AssertionError("edge-cost case did not report the budget omission reason")
    if result.unreachable_anchors or result.incomplete_search:
        raise AssertionError("edge-cost omission was mislabeled unreachable or incomplete")
    return {"case": case.name, **report, "omitted_reason": result.omitted_reasons["b"]}


def verify(
    *,
    seed: int = 731,
    graphs: int = 100,
    scenarios: Iterable[str] = (),
    compare_small_exhaustive: bool = False,
) -> dict[str, Any]:
    if graphs < 0:
        raise ValueError("graphs must be nonnegative")
    rows: list[dict[str, Any]] = []
    for index in range(graphs):
        node_count = 5 + (index % 6)
        anchor_count = min(2 + index % 3, node_count)
        generated = make_random_case(seed + index, node_count=node_count, anchor_count=anchor_count)
        case = SyntheticCase(generated.graph, generated.anchors, f"random-{seed + index}")
        rows.append(_run_case(case, compare_small_exhaustive=compare_small_exhaustive))

    for scenario_name in scenarios:
        if scenario_name not in {"disconnected", "tight-budget", "zero-cost-cycle"}:
            raise ValueError(f"unknown scenario {scenario_name!r}")
        case = make_scenario(scenario_name)
        budget = 90 if scenario_name == "tight-budget" else 100_000
        row = _run_case(case, token_budget=budget, compare_small_exhaustive=compare_small_exhaustive)
        if scenario_name == "disconnected" and not row["omitted_anchors"]:
            raise AssertionError("disconnected case did not report an unreachable anchor")
        if scenario_name == "tight-budget" and not row["omitted_anchors"]:
            raise AssertionError("tight-budget case did not omit an anchor or node under the small budget")
        if scenario_name == "tight-budget" and len(row["included_anchors"]) != 1:
            raise AssertionError("tight-budget case should retain one anchor while omitting the other")
        rows.append(row)

    edge_cost_budget = _verify_edge_cost_budget()
    incomplete = _verify_incomplete_status()
    gaps = [row for row in rows if row.get("optimality", {}).get("gap") not in (None, 0, 0.0)]
    non_comparable = [
        row for row in rows
        if row.get("optimality", {}).get("comparison_status") not in (None, "compared")
    ]
    scenario_rows = [row for row in rows if row["case"] not in {f"random-{seed + index}" for index in range(graphs)}]
    notable_random_rows = [
        row for row in rows
        if row["case"].startswith("random-")
        and (row["omitted_anchors"] or row["incomplete_search"]
             or row.get("optimality", {}).get("gap") not in (None, 0, 0.0))
    ]
    comparison_count = sum(
        row.get("optimality", {}).get("comparison_status") == "compared"
        for row in rows
    )
    return {
        "status": "passed",
        "seed": seed,
        "random_graphs": graphs,
        "scenario_count": len(rows) - graphs,
        "checks": len(rows) + 2,
        "edge_cost_budget_check": edge_cost_budget,
        "search_limit_check": incomplete,
        "optimality_gap_count": len(gaps),
        "optimality_comparison_count": comparison_count,
        "optimality_gaps": [
            {"case": row["case"], **row["optimality"]}
            for row in gaps
        ],
        "non_comparable_comparisons": [
            {"case": row["case"], **row["optimality"]}
            for row in non_comparable
        ],
        "cases": [
            {
                key: value
                for key, value in row.items()
                if key in {
                    "case", "node_count", "edge_count", "source_count", "token_count",
                    "total_cost", "omitted_anchors", "included_anchors", "unreachable_anchors",
                    "incomplete_search", "expansions", "optimality",
                }
            }
            for row in (*scenario_rows, *notable_random_rows)
        ],
        "heuristic_limitations": [
            "The join heuristic is not guaranteed to find a globally minimum-cost Steiner subgraph.",
            "The exhaustive comparison is limited to small graphs and reports unconstrained cost, so it does not certify token-budgeted optimality.",
        ],
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=731)
    parser.add_argument("--graphs", type=int, default=100)
    parser.add_argument(
        "--scenario",
        action="append",
        choices=("disconnected", "tight-budget", "zero-cost-cycle"),
        default=[],
        help="run an additional deterministic edge case; may be repeated",
    )
    parser.add_argument("--compare-small-exhaustive", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        report = verify(
            seed=arguments.seed,
            graphs=arguments.graphs,
            scenarios=arguments.scenario,
            compare_small_exhaustive=arguments.compare_small_exhaustive,
        )
    except Exception as error:
        print(f"verification failed: {error}", file=sys.stderr)
        return 1
    json.dump(report, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
