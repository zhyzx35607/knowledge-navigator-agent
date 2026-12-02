"""Bounded, evidence-constrained traversal over the indexed knowledge graph."""
from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class EntityConstraint:
    name: str
    entity_type: str | None = None


@dataclass(frozen=True)
class QueryIntent:
    entities: tuple[EntityConstraint, ...]
    allowed_relations: tuple[str, ...]
    document_ids: tuple[str, ...]
    max_hops: int = 2
    limit: int = 20
    require_evidence: bool = True

    def __post_init__(self):
        if not 0 <= self.max_hops <= 8:
            raise ValueError("max_hops must be between 0 and 8")
        if not 1 <= self.limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if any(not value.strip() for value in self.allowed_relations):
            raise ValueError("relation constraints must be non-empty")
        if any(not entity.name.strip() for entity in self.entities):
            raise ValueError("entity names must be non-empty")


@dataclass(frozen=True)
class TraversalStep:
    source: str
    relation: str
    target: str
    chunk_id: str
    document_id: str


@dataclass(frozen=True)
class QueryResult:
    entity: str
    entity_type: str | None
    path: tuple[TraversalStep, ...]
    source_ids: tuple[str, ...]


def plan_query(conn, intent: QueryIntent) -> dict:
    """Build and execute a deterministic traversal plan against graph tables."""
    relation_set = set(intent.allowed_relations)
    plan = {
        "strategy": "breadth_first",
        "seed_entities": [asdict(entity) for entity in sorted(intent.entities, key=lambda item: (item.name.casefold(), item.entity_type or ""))],
        "allowed_relations": sorted(relation_set),
        "document_ids": sorted(set(intent.document_ids)),
        "max_hops": intent.max_hops,
        "limit": intent.limit,
        "require_evidence": intent.require_evidence,
    }
    scope = sorted(set(intent.document_ids))
    if not scope or not intent.entities or not relation_set:
        return {"plan": plan, "results": []}
    marks = ",".join("?" for _ in scope)
    rows = conn.execute(f"""SELECT e.chunk_id,e.document_id,e.source,e.target
        FROM graph_edges e
        WHERE e.document_id IN ({marks}) ORDER BY e.source,e.target,e.document_id,e.chunk_id""", scope)
    adjacency: dict[str, list[TraversalStep]] = {}
    for row in rows:
        # The existing index stores undirected co-occurrence edges. Its indexed
        # edge vocabulary is "co_occurs" and carries the originating chunk.
        if "co_occurs" not in relation_set:
            continue
        step = TraversalStep(row["source"], "co_occurs", row["target"], row["chunk_id"], row["document_id"])
        reverse = TraversalStep(row["target"], "co_occurs", row["source"], row["chunk_id"], row["document_id"])
        adjacency.setdefault(step.source, []).append(step)
        adjacency.setdefault(reverse.source, []).append(reverse)
    types = {entity.name.casefold(): entity.entity_type for entity in intent.entities}
    seed_names = sorted({entity.name.casefold(): entity for entity in intent.entities}.values(), key=lambda item: item.name.casefold())
    queue: list[tuple[str, tuple[TraversalStep, ...], frozenset[str]]] = []
    visited = set()
    for entity in seed_names:
        node = entity.name.casefold()
        if node not in visited:
            visited.add(node)
            queue.append((node, (), frozenset({node})))
    found: dict[str, QueryResult] = {}
    cursor = 0
    while cursor < len(queue):
        node, path, seen = queue[cursor]
        cursor += 1
        if len(path) >= intent.max_hops:
            continue
        for edge in sorted(adjacency.get(node, ()), key=lambda item: (item.target.casefold(), item.document_id, item.chunk_id)):
            target = edge.target.casefold()
            if target in seen:
                continue
            next_path = (*path, edge)
            next_seen = seen | {target}
            evidence = tuple(sorted({item.chunk_id for item in next_path}))
            if not intent.require_evidence or evidence:
                result = QueryResult(edge.target, types.get(target), next_path, evidence)
                found.setdefault(target, result)
            queue.append((target, next_path, next_seen))
    results = sorted(found.values(), key=lambda item: (len(item.path), item.entity.casefold(), item.source_ids))[:intent.limit]
    return {"plan": plan, "results": [{"entity": result.entity,
            "entity_type": result.entity_type,
            "path": [asdict(step) for step in result.path],
            "source_ids": list(result.source_ids)} for result in results]}
