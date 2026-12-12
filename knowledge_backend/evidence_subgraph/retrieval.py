"""Budgeted heuristic retrieval of connected evidence subgraphs."""
from __future__ import annotations

import heapq
import json
import math
import re
from dataclasses import dataclass, field
from typing import Iterable

from .models import Edge, EvidenceGraph, Node, Source


_TOKEN = re.compile(r"\w+|[^\w\s]", re.UNICODE)
_Payload = dict[str, list[dict[str, object]]]
HEURISTIC = "greedy multi-source shortest-cost anchor attachment"
LIMITATIONS = (
    "The greedy sequence of shortest-cost attachments is a heuristic and does not minimize the global Steiner-subgraph cost.",
    "Each anchor is joined using one shortest-cost route. A higher-cost route with shorter text or provenance may use fewer output tokens.",
    "Traversal is undirected for connectivity, while returned edges retain their stored source-to-target orientation.",
    "A bounded search that stops before resolving every anchor reports incomplete reachability rather than claiming those anchors are unreachable.",
    "Token units count Unicode word and punctuation tokens in canonical JSON for selected nodes, edges, and sources. This is deterministic but is not a model tokenizer, and excludes the response envelope.",
)


@dataclass
class RetrievalResult:
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: dict[str, Edge] = field(default_factory=dict)
    sources: dict[str, Source] = field(default_factory=dict)
    total_cost: float = 0.0
    omitted_anchors: tuple[str, ...] = ()
    unreachable_anchors: tuple[str, ...] = ()
    omitted_reasons: dict[str, str] = field(default_factory=dict)
    incomplete_search: bool = False
    expansions: int = 0
    heuristic: str = HEURISTIC
    limitations: tuple[str, ...] = LIMITATIONS
    token_count: int = 0


@dataclass(frozen=True)
class _Route:
    anchor: str
    nodes: tuple[str, ...]
    edges: tuple[str, ...]


def _finite(value: int | float) -> bool:
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _cost_sum(values: Iterable[float]) -> float:
    try:
        return math.fsum(values)
    except OverflowError:
        return math.inf


def _validate_graph(graph: EvidenceGraph) -> None:
    if not isinstance(graph, EvidenceGraph):
        raise TypeError("graph must be an EvidenceGraph")
    for key, node in graph.nodes.items():
        if key != node.id or not isinstance(node.id, str) or not node.id:
            raise ValueError("node mapping keys must match nonempty node IDs")
        if not isinstance(node.text, str):
            raise ValueError(f"node {node.id!r} text must be a string")
        for source_id in node.source_ids:
            if source_id not in graph.sources:
                raise ValueError(f"node {node.id!r} references unknown source {source_id!r}")
    for key, edge in graph.edges.items():
        if key != edge.id or not isinstance(edge.id, str) or not edge.id:
            raise ValueError("edge mapping keys must match nonempty edge IDs")
        if edge.source not in graph.nodes or edge.target not in graph.nodes:
            raise ValueError(f"edge {edge.id!r} has an unknown endpoint")
        if isinstance(edge.cost, bool) or not isinstance(edge.cost, (int, float)):
            raise ValueError(f"edge {edge.id!r} cost must be numeric")
        if not _finite(edge.cost) or edge.cost < 0:
            raise ValueError(f"edge {edge.id!r} cost must be finite and nonnegative")
        for source_id in edge.source_ids:
            if source_id not in graph.sources:
                raise ValueError(f"edge {edge.id!r} references unknown source {source_id!r}")
    for key, source in graph.sources.items():
        if key != source.id or not isinstance(source.id, str) or not source.id:
            raise ValueError("source mapping keys must match nonempty source IDs")
        if not all(isinstance(value, str) for value in (source.uri, source.title, source.locator)):
            raise ValueError(f"source {source.id!r} string fields must be strings")


def _node_json(node: Node) -> dict[str, object]:
    return {"id": node.id, "text": node.text, "source_ids": list(node.source_ids)}


def _edge_json(edge: Edge) -> dict[str, object]:
    return {
        "id": edge.id,
        "source": edge.source,
        "target": edge.target,
        "cost": edge.cost,
        "source_ids": list(edge.source_ids),
    }


def _source_json(source: Source) -> dict[str, object]:
    return {
        "id": source.id,
        "uri": source.uri,
        "title": source.title,
        "locator": source.locator,
        "metadata": source.metadata,
    }


def _payload(graph: EvidenceGraph, node_ids: set[str], edge_ids: set[str]) -> _Payload:
    nodes = [_node_json(graph.nodes[node_id]) for node_id in sorted(node_ids)]
    edges = [_edge_json(graph.edges[edge_id]) for edge_id in sorted(edge_ids)]
    source_ids = {
        source_id
        for node_id in node_ids
        for source_id in graph.nodes[node_id].source_ids
    }
    source_ids.update(
        source_id
        for edge_id in edge_ids
        for source_id in graph.edges[edge_id].source_ids
    )
    sources = [_source_json(graph.sources[source_id]) for source_id in sorted(source_ids)]
    return {"nodes": nodes, "edges": edges, "sources": sources}


def _token_count(payload: _Payload) -> int:
    return sum(
        len(_TOKEN.findall(json.dumps(record, ensure_ascii=False, sort_keys=True,
                                      separators=(",", ":"), allow_nan=False)))
        for records in payload.values()
        for record in records
    )


def _prune_subgraph(
    graph: EvidenceGraph,
    node_ids: set[str],
    edge_ids: set[str],
    required_anchors: set[str],
) -> tuple[set[str], set[str]]:
    """Keep a deterministic minimum-cost tree, then remove non-anchor leaves."""
    parents = {node_id: node_id for node_id in node_ids}

    def find(node_id: str) -> str:
        while parents[node_id] != node_id:
            parents[node_id] = parents[parents[node_id]]
            node_id = parents[node_id]
        return node_id

    tree_edges: set[str] = set()
    for edge_id in sorted(edge_ids, key=lambda item: (graph.edges[item].cost, item)):
        edge = graph.edges[edge_id]
        source_root = find(edge.source)
        target_root = find(edge.target)
        if source_root != target_root:
            parents[target_root] = source_root
            tree_edges.add(edge_id)

    degrees = {node_id: 0 for node_id in node_ids}
    for edge_id in tree_edges:
        edge = graph.edges[edge_id]
        degrees[edge.source] += 1
        degrees[edge.target] += 1
    remaining_nodes = set(node_ids)
    remaining_edges = set(tree_edges)
    leaves = sorted(node_id for node_id, degree in degrees.items()
                    if degree <= 1 and node_id not in required_anchors)
    while leaves:
        node_id = leaves.pop(0)
        if node_id not in remaining_nodes or node_id in required_anchors:
            continue
        incident = [edge_id for edge_id in remaining_edges
                    if node_id in (graph.edges[edge_id].source, graph.edges[edge_id].target)]
        remaining_nodes.remove(node_id)
        for edge_id in incident:
            remaining_edges.remove(edge_id)
            edge = graph.edges[edge_id]
            neighbor = edge.target if edge.source == node_id else edge.source
            degrees[neighbor] -= 1
            if degrees[neighbor] <= 1 and neighbor not in required_anchors:
                leaves.append(neighbor)
        leaves.sort()
    return remaining_nodes, remaining_edges


def _shortest_routes(
    graph: EvidenceGraph,
    adjacency: dict[str, list[Edge]],
    starts: set[str],
    targets: set[str],
    remaining_expansions: int,
) -> tuple[dict[str, _Route], int, bool]:
    """Find settled shortest routes from any selected node to pending anchors."""
    distances: dict[str, float] = {}
    predecessors: dict[str, tuple[str, str]] = {}
    settled: set[str] = set()
    pending_heap: list[tuple[float, str]] = []
    for node_id in sorted(starts):
        distances[node_id] = 0.0
        heapq.heappush(pending_heap, (0.0, node_id))

    expansions = 0
    settled_targets: set[str] = set()
    truncated = False
    while pending_heap and settled_targets != targets:
        distance, node_id = heapq.heappop(pending_heap)
        if node_id in settled or distance != distances.get(node_id):
            continue
        if expansions >= remaining_expansions:
            truncated = True
            heapq.heappush(pending_heap, (distance, node_id))
            break
        settled.add(node_id)
        expansions += 1
        if node_id in targets:
            settled_targets.add(node_id)
        for edge in adjacency[node_id]:
            neighbor = edge.target if edge.source == node_id else edge.source
            if neighbor in settled:
                continue
            candidate_distance = distance + edge.cost
            known_distance = distances.get(neighbor)
            if known_distance is None or candidate_distance < known_distance:
                distances[neighbor] = candidate_distance
                predecessors[neighbor] = (node_id, edge.id)
                heapq.heappush(pending_heap, (candidate_distance, neighbor))

    if settled_targets != targets and pending_heap:
        truncated = True

    routes: dict[str, _Route] = {}
    for target in sorted(settled_targets):
        route_nodes = [target]
        route_edges: list[str] = []
        current = target
        while current not in starts:
            previous, edge_id = predecessors[current]
            route_edges.append(edge_id)
            route_nodes.append(previous)
            current = previous
        route_nodes.reverse()
        route_edges.reverse()
        routes[target] = _Route(target, tuple(route_nodes), tuple(route_edges))
    return routes, expansions, truncated


def retrieve(
    graph: EvidenceGraph,
    anchors: Iterable[str],
    *,
    max_cost: float,
    token_budget: int,
    max_expansions: int = 10_000,
) -> RetrievalResult:
    """Greedily connect anchors within cost, payload-token, and search bounds.

    The expansion budget counts settled graph nodes across all repeated
    multi-source Dijkstra searches. The token budget counts canonical JSON
    tokens in selected node, edge, and source records, including text and
    provenance, without array or response-envelope punctuation.
    """
    _validate_graph(graph)
    if isinstance(max_cost, bool) or not isinstance(max_cost, (int, float)):
        raise TypeError("max_cost must be numeric")
    if not _finite(max_cost) or max_cost < 0:
        raise ValueError("max_cost must be finite and nonnegative")
    for name, value in (("token_budget", token_budget), ("max_expansions", max_expansions)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError(f"{name} must be an integer")
        if value < 0:
            raise ValueError(f"{name} must be nonnegative")
    if isinstance(anchors, str):
        anchors = (anchors,)
    unique_anchors: list[str] = []
    seen: set[str] = set()
    for anchor in anchors:
        if not isinstance(anchor, str) or not anchor:
            raise ValueError("anchor IDs must be nonempty strings")
        if anchor not in seen:
            unique_anchors.append(anchor)
            seen.add(anchor)

    selected_nodes: set[str] = set()
    selected_edges: set[str] = set()
    omitted_reasons: dict[str, str] = {}
    unreachable: set[str] = set()
    total_cost = 0.0
    token_count = 0

    # Preserve caller order for the seed, skipping anchors that cannot fit on
    # their own so a large first item does not hide a smaller usable anchor.
    for anchor in unique_anchors:
        if anchor not in graph.nodes:
            omitted_reasons[anchor] = "unknown_anchor"
            continue
        candidate_nodes = {anchor}
        candidate_payload = _payload(graph, candidate_nodes, set())
        candidate_tokens = _token_count(candidate_payload)
        if candidate_tokens <= token_budget:
            selected_nodes.add(anchor)
            token_count = candidate_tokens
            break
        omitted_reasons[anchor] = "token_budget"

    pending = [anchor for anchor in unique_anchors
               if anchor in graph.nodes and anchor not in selected_nodes]
    adjacency = graph.adjacency
    expansions = 0
    incomplete_search = False

    while selected_nodes and pending:
        routes, used_expansions, truncated = _shortest_routes(
            graph,
            adjacency,
            selected_nodes,
            set(pending),
            max_expansions - expansions,
        )
        expansions += used_expansions
        incomplete_search = incomplete_search or truncated

        feasible: list[tuple[float, int, tuple[str, ...], tuple[str, ...], _Route, int]] = []
        for anchor_index, anchor in enumerate(pending):
            route = routes.get(anchor)
            if route is None:
                continue
            new_edges = set(route.edges) - selected_edges
            new_nodes = set(route.nodes) - selected_nodes
            added_cost = _cost_sum(graph.edges[edge_id].cost for edge_id in sorted(new_edges))
            candidate_cost = _cost_sum((total_cost, added_cost))
            if candidate_cost > max_cost:
                continue
            candidate_nodes = selected_nodes | new_nodes
            candidate_edges = selected_edges | new_edges
            candidate_tokens = _token_count(_payload(graph, candidate_nodes, candidate_edges))
            if candidate_tokens <= token_budget:
                feasible.append((added_cost, anchor_index, route.nodes, route.edges,
                                 route, candidate_tokens))

        if not feasible:
            if not incomplete_search:
                for anchor in pending:
                    if anchor not in routes:
                        omitted_reasons[anchor] = "unreachable"
                        unreachable.add(anchor)
                    else:
                        route = routes[anchor]
                        candidate_edges = selected_edges | set(route.edges)
                        candidate_nodes = selected_nodes | set(route.nodes)
                        added_cost = _cost_sum(
                            graph.edges[edge_id].cost
                            for edge_id in sorted(candidate_edges - selected_edges)
                        )
                        cost = _cost_sum((total_cost, added_cost))
                        token_cost = _token_count(_payload(graph, candidate_nodes, candidate_edges))
                        if cost > max_cost:
                            omitted_reasons[anchor] = "edge_cost_budget"
                        elif token_cost > token_budget:
                            omitted_reasons[anchor] = "token_budget"
                        else:
                            raise AssertionError("a feasible attachment was excluded")
            else:
                for anchor in pending:
                    omitted_reasons[anchor] = "search_incomplete"
            break

        _, _, _, _, chosen, token_count = min(feasible,
            key=lambda item: (item[0], item[1], item[2], item[3]))
        for node_id in chosen.nodes:
            selected_nodes.add(node_id)
        for edge_id in chosen.edges:
            selected_edges.add(edge_id)
        total_cost = _cost_sum(graph.edges[edge_id].cost for edge_id in sorted(selected_edges))
        pending = [anchor for anchor in pending if anchor not in selected_nodes]

    for anchor in unique_anchors:
        if anchor not in selected_nodes and anchor not in omitted_reasons:
            omitted_reasons[anchor] = "search_incomplete" if incomplete_search else "unreachable"
            if not incomplete_search:
                unreachable.add(anchor)

    selected_nodes, selected_edges = _prune_subgraph(
        graph, selected_nodes, selected_edges, set(unique_anchors) & selected_nodes
    )
    total_cost = _cost_sum(graph.edges[edge_id].cost for edge_id in sorted(selected_edges))
    result_payload = _payload(graph, selected_nodes, selected_edges)
    token_count = _token_count(result_payload)
    result_nodes = {node_id: graph.nodes[node_id] for node_id in sorted(selected_nodes)}
    result_edges = {edge_id: graph.edges[edge_id] for edge_id in sorted(selected_edges)}
    source_ids = {
        source_id
        for source in result_payload["sources"]
        if isinstance((source_id := source.get("id")), str)
    }
    result_sources = {source_id: graph.sources[source_id] for source_id in sorted(source_ids)}
    return RetrievalResult(
        nodes=result_nodes,
        edges=result_edges,
        sources=result_sources,
        total_cost=total_cost,
        omitted_anchors=tuple(anchor for anchor in unique_anchors if anchor not in selected_nodes),
        unreachable_anchors=tuple(anchor for anchor in unique_anchors if anchor in unreachable),
        omitted_reasons={anchor: omitted_reasons[anchor] for anchor in unique_anchors
                         if anchor in omitted_reasons},
        incomplete_search=incomplete_search,
        expansions=expansions,
        token_count=token_count,
    )
