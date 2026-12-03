"""Small deterministic evidence graphs for exercising retrieval behavior."""

from __future__ import annotations

import random
from dataclasses import dataclass

from .models import Edge, EvidenceGraph, Node, Source


@dataclass(frozen=True)
class SyntheticCase:
    graph: EvidenceGraph
    anchors: tuple[str, ...]
    name: str = "random"


def make_random_case(seed: int, *, node_count: int = 12, anchor_count: int = 3) -> SyntheticCase:
    """Build a seeded, connected graph with a spanning tree and extra links.

    Every logical link is represented by two directed edges, allowing the
    retrieval backend to traverse in either direction without assuming that
    edge records are intrinsically undirected.
    """
    if node_count < 1:
        raise ValueError("node_count must be positive")
    if anchor_count < 1 or anchor_count > node_count:
        raise ValueError("anchor_count must be between one and node_count")

    rng = random.Random(seed)
    nodes = {
        f"n{i:03d}": Node(
            id=f"n{i:03d}",
            text=f"Synthetic evidence node {i} for seed {seed}.",
            source_ids=(f"s{i:03d}",),
        )
        for i in range(node_count)
    }
    sources = {
        f"s{i:03d}": Source(
            id=f"s{i:03d}",
            uri=f"synthetic://seed-{seed}/node-{i}",
            title=f"Synthetic source {i}",
        )
        for i in range(node_count)
    }
    logical_links: dict[tuple[int, int], int] = {}
    for node in range(1, node_count):
        parent = rng.randrange(node)
        logical_links[(parent, node)] = rng.randint(1, 9)

    target_links = min(node_count * 2, node_count * (node_count - 1) // 2)
    candidates = [(a, b) for a in range(node_count) for b in range(a + 1, node_count)]
    rng.shuffle(candidates)
    for pair in candidates:
        if len(logical_links) >= target_links:
            break
        logical_links.setdefault(pair, rng.randint(1, 9))

    edges: dict[str, Edge] = {}
    for (left, right), cost in sorted(logical_links.items()):
        for source, target in ((left, right), (right, left)):
            edge_id = f"e{source:03d}-{target:03d}"
            edges[edge_id] = Edge(
                id=edge_id,
                source=f"n{source:03d}",
                target=f"n{target:03d}",
                cost=cost,
                source_ids=(f"s{source:03d}",),
            )

    # Anchors are spread across the generated graph, which makes the joining
    # path exercise meaningful while keeping the seed as the sole input.
    anchor_ids = tuple(f"n{i:03d}" for i in sorted(rng.sample(range(node_count), anchor_count)))
    return SyntheticCase(EvidenceGraph(nodes=nodes, edges=edges, sources=sources), anchor_ids)


def make_scenario(name: str) -> SyntheticCase:
    """Return a compact deterministic graph for a named edge case."""
    source = Source(id="s0", uri=f"synthetic://scenario/{name}", title=f"Scenario {name}")

    def node(identifier: str, text: str = "evidence") -> Node:
        return Node(id=identifier, text=text, source_ids=(source.id,))

    def edge(identifier: str, left: str, right: str, cost: float) -> Edge:
        return Edge(id=identifier, source=left, target=right, cost=cost, source_ids=(source.id,))

    if name == "disconnected":
        nodes = {key: node(key) for key in ("a", "b", "x", "y")}
        edges = {"ab": edge("ab", "a", "b", 1), "xy": edge("xy", "x", "y", 1)}
        return SyntheticCase(EvidenceGraph(nodes, edges, {source.id: source}), ("a", "x"), name)

    if name == "tight-budget":
        nodes = {key: node(key, "budget evidence " * 5) for key in ("a", "m", "b")}
        edges = {
            "am": edge("am", "a", "m", 1),
            "mb": edge("mb", "m", "b", 1),
            "ab": edge("ab", "a", "b", 8),
        }
        return SyntheticCase(EvidenceGraph(nodes, edges, {source.id: source}), ("a", "b"), name)

    if name == "zero-cost-cycle":
        nodes = {key: node(key) for key in ("a", "b", "c", "d")}
        edges = {
            "ab": edge("ab", "a", "b", 0),
            "ba": edge("ba", "b", "a", 0),
            "bc": edge("bc", "b", "c", 0),
            "cb": edge("cb", "c", "b", 0),
            "ca": edge("ca", "c", "a", 0),
            "ac": edge("ac", "a", "c", 0),
            "cd": edge("cd", "c", "d", 2),
            "dc": edge("dc", "d", "c", 2),
        }
        return SyntheticCase(EvidenceGraph(nodes, edges, {source.id: source}), ("a", "d"), name)

    raise ValueError(f"unknown synthetic scenario: {name}")
