"""Data structures for a local, source-attributed evidence graph."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Node:
    id: str
    text: str
    source_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Edge:
    id: str
    source: str
    target: str
    cost: float
    source_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Source:
    id: str
    uri: str
    title: str = ""
    locator: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class EvidenceGraph:
    nodes: dict[str, Node]
    edges: dict[str, Edge]
    sources: dict[str, Source]

    @property
    def adjacency(self) -> dict[str, list[Edge]]:
        """Return deterministic undirected traversal adjacency.

        Edges retain their stored source and target, while a connection search
        may traverse either endpoint because the output requirement is a
        connected evidence subgraph rather than a directed flow.
        """
        result: dict[str, list[Edge]] = {node_id: [] for node_id in self.nodes}
        for edge in sorted(self.edges.values(), key=lambda item: item.id):
            if edge.source in result and edge.target in result:
                result[edge.source].append(edge)
                if edge.target != edge.source:
                    result[edge.target].append(edge)
        for node_id, edges in result.items():
            edges.sort(key=lambda edge: (edge.target if edge.source == node_id else edge.source,
                                         edge.id))
        return result
