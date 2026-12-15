"""SQLite-backed ingestion and indexed access for evidence graphs."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from .models import Edge, EvidenceGraph, Node, Source


class SQLiteEvidenceStore:
    """Store a graph loaded from three JSONL files in indexed SQLite tables.

    Each input row is a JSON object. Nodes use ``id`` and ``text``. Edges use
    ``source`` and ``target`` node identifiers plus a nonnegative ``cost``.
    Sources use ``id`` and may include ``uri``, ``title``, and ``locator``.
    Nodes and edges may refer to source records through ``source_ids``.

    Missing identifiers are filled with a deterministic SHA-256 identifier
    derived from the canonical row contents. Explicit identifiers are kept as
    supplied. Every ingest replaces the prior graph atomically.
    """

    def __init__(self, path: str | Path):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        self._connection.row_factory = sqlite3.Row
        self._connection.execute("PRAGMA foreign_keys = ON")
        self._connection.execute("PRAGMA busy_timeout = 30000")
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS sources (
                id TEXT PRIMARY KEY,
                uri TEXT NOT NULL,
                title TEXT NOT NULL,
                locator TEXT NOT NULL,
                metadata_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS nodes (
                id TEXT PRIMARY KEY,
                text TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS edges (
                id TEXT PRIMARY KEY,
                source_node TEXT NOT NULL REFERENCES nodes(id),
                target_node TEXT NOT NULL REFERENCES nodes(id),
                cost REAL NOT NULL CHECK(cost >= 0)
            );
            CREATE TABLE IF NOT EXISTS node_sources (
                node_id TEXT NOT NULL REFERENCES nodes(id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES sources(id),
                ordinal INTEGER NOT NULL,
                PRIMARY KEY(node_id, source_id)
            );
            CREATE TABLE IF NOT EXISTS edge_sources (
                edge_id TEXT NOT NULL REFERENCES edges(id) ON DELETE CASCADE,
                source_id TEXT NOT NULL REFERENCES sources(id),
                ordinal INTEGER NOT NULL,
                PRIMARY KEY(edge_id, source_id)
            );
            CREATE INDEX IF NOT EXISTS edges_source_idx ON edges(source_node, cost, id);
            CREATE INDEX IF NOT EXISTS edges_target_idx ON edges(target_node, cost, id);
            CREATE INDEX IF NOT EXISTS node_sources_source_idx ON node_sources(source_id, node_id);
            CREATE INDEX IF NOT EXISTS edge_sources_source_idx ON edge_sources(source_id, edge_id);
            """
        )

    def ingest_jsonl(
        self,
        nodes_path: str | Path,
        edges_path: str | Path,
        sources_path: str | Path,
    ) -> None:
        """Validate and atomically replace the graph from nodes, edges, sources."""
        with self._lock:
            connection = self._connection
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute("DELETE FROM edge_sources")
                connection.execute("DELETE FROM node_sources")
                connection.execute("DELETE FROM edges")
                connection.execute("DELETE FROM nodes")
                connection.execute("DELETE FROM sources")

                for row_number, row in _read_jsonl(sources_path):
                    try:
                        source_id = _identifier(row, "source")
                        uri = _string(row, ("uri", "url", "path"))
                        title = _string(row, ("title", "name"), default="")
                        locator = _string(row, ("locator", "location"), default="")
                        metadata = _source_metadata(row)
                    except ValueError as error:
                        raise ValueError(f"{sources_path}:{row_number}: {error}") from error
                    try:
                        connection.execute(
                            "INSERT INTO sources VALUES (?, ?, ?, ?, ?)",
                            (source_id, uri, title, locator, _json(metadata)),
                        )
                    except sqlite3.IntegrityError as error:
                        raise ValueError(f"{sources_path}:{row_number}: duplicate source id {source_id!r}") from error

                for row_number, row in _read_jsonl(nodes_path):
                    try:
                        node_id = _identifier(row, "node")
                    except ValueError as error:
                        raise ValueError(f"{nodes_path}:{row_number}: {error}") from error
                    text = row.get("text", row.get("content"))
                    if not isinstance(text, str):
                        raise ValueError(f"{nodes_path}:{row_number}: node text must be a string")
                    try:
                        connection.execute("INSERT INTO nodes VALUES (?, ?)", (node_id, text))
                    except sqlite3.IntegrityError as error:
                        raise ValueError(f"{nodes_path}:{row_number}: duplicate node id {node_id!r}") from error
                    for ordinal, source_id in enumerate(_source_ids(row, nodes_path, row_number)):
                        try:
                            connection.execute(
                                "INSERT INTO node_sources VALUES (?, ?, ?)", (node_id, source_id, ordinal)
                            )
                        except sqlite3.IntegrityError as error:
                            raise ValueError(
                                f"{nodes_path}:{row_number}: unknown provenance source {source_id!r}"
                            ) from error

                for row_number, row in _read_jsonl(edges_path):
                    try:
                        edge_id = _identifier(row, "edge")
                        source_node = _string(row, ("source", "from", "source_node_id"))
                        target_node = _string(row, ("target", "to", "target_node_id"))
                    except ValueError as error:
                        raise ValueError(f"{edges_path}:{row_number}: {error}") from error
                    raw_cost = row.get("cost", row.get("traversal_cost", row.get("weight")))
                    cost = _traversal_cost(raw_cost, edges_path, row_number)
                    try:
                        connection.execute(
                            "INSERT INTO edges VALUES (?, ?, ?, ?)",
                            (edge_id, source_node, target_node, cost),
                        )
                    except sqlite3.IntegrityError as error:
                        raise ValueError(
                            f"{edges_path}:{row_number}: duplicate edge id or unknown endpoint "
                            f"for edge {edge_id!r} ({source_node!r} -> {target_node!r})"
                        ) from error
                    for ordinal, source_id in enumerate(_source_ids(row, edges_path, row_number)):
                        try:
                            connection.execute(
                                "INSERT INTO edge_sources VALUES (?, ?, ?)",
                                (edge_id, source_id, ordinal),
                            )
                        except sqlite3.IntegrityError as error:
                            raise ValueError(
                                f"{edges_path}:{row_number}: unknown provenance source {source_id!r}"
                            ) from error

                connection.commit()
            except Exception:
                connection.rollback()
                raise

    def load_graph(self) -> EvidenceGraph:
        """Materialize the indexed graph in deterministic identifier order."""
        with self._lock:
            connection = self._connection
            sources = {
                row["id"]: Source(
                    id=row["id"],
                    uri=row["uri"],
                    title=row["title"],
                    locator=row["locator"],
                    metadata=json.loads(row["metadata_json"]),
                )
                for row in connection.execute("SELECT * FROM sources ORDER BY id")
            }
            node_sources: dict[str, list[str]] = {}
            for row in connection.execute("SELECT node_id, source_id FROM node_sources ORDER BY node_id, ordinal"):
                node_sources.setdefault(row["node_id"], []).append(row["source_id"])
            nodes = {
                row["id"]: Node(
                    id=row["id"],
                    text=row["text"],
                    source_ids=tuple(node_sources.get(row["id"], ())),
                )
                for row in connection.execute("SELECT * FROM nodes ORDER BY id")
            }
            edge_sources: dict[str, list[str]] = {}
            for row in connection.execute("SELECT edge_id, source_id FROM edge_sources ORDER BY edge_id, ordinal"):
                edge_sources.setdefault(row["edge_id"], []).append(row["source_id"])
            edges = {
                row["id"]: Edge(
                    id=row["id"],
                    source=row["source_node"],
                    target=row["target_node"],
                    cost=row["cost"],
                    source_ids=tuple(edge_sources.get(row["id"], ())),
                )
                for row in connection.execute("SELECT * FROM edges ORDER BY id")
            }
            return EvidenceGraph(nodes=nodes, edges=edges, sources=sources)

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def __enter__(self) -> "SQLiteEvidenceStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()


def _read_jsonl(path: str | Path) -> Iterable[tuple[int, dict[str, Any]]]:
    with Path(path).open("r", encoding="utf-8") as stream:
        for line_number, line in enumerate(stream, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise ValueError(f"{path}:{line_number}: invalid JSON: {error.msg}") from error
            if not isinstance(row, dict):
                raise ValueError(f"{path}:{line_number}: each JSONL row must be an object")
            yield line_number, row


def _identifier(row: dict[str, Any], kind: str) -> str:
    value = row.get("id")
    if value is None:
        digest = hashlib.sha256(_json(row).encode("utf-8")).hexdigest()
        value = f"{kind}:{digest}"
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{kind} id must be a nonempty string")
    return value


def _string(row: dict[str, Any], keys: tuple[str, ...], default: str | None = None) -> str:
    for key in keys:
        if key in row:
            value = row[key]
            if not isinstance(value, str) or not value:
                raise ValueError(f"{key} must be a nonempty string")
            return value
    if default is not None:
        return default
    raise ValueError(f"missing required field {keys[0]!r}")


def _source_ids(row: dict[str, Any], path: str | Path, line_number: int) -> tuple[str, ...]:
    values = row.get("source_ids", row.get("sources", []))
    if not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values):
        raise ValueError(f"{path}:{line_number}: source_ids must be a list of nonempty strings")
    if len(values) != len(set(values)):
        raise ValueError(f"{path}:{line_number}: source_ids must not contain duplicates")
    return tuple(values)


def _source_metadata(row: dict[str, Any]) -> dict[str, Any]:
    supplied = row.get("metadata", {})
    if not isinstance(supplied, dict):
        raise ValueError("metadata must be a JSON object")
    extra = {
        key: value
        for key, value in row.items()
        if key not in {"id", "uri", "url", "path", "title", "name", "locator", "location", "metadata"}
    }
    return {**extra, **supplied}


def _traversal_cost(value: Any, path: str | Path, line_number: int) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{path}:{line_number}: edge cost must be a finite nonnegative number")
    try:
        cost = float(value)
    except OverflowError as error:
        raise ValueError(f"{path}:{line_number}: edge cost must be a finite nonnegative number") from error
    if cost < 0 or not math.isfinite(cost):
        raise ValueError(f"{path}:{line_number}: edge cost must be a finite nonnegative number")
    return cost


def _json(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as error:
        raise ValueError(f"value is not valid JSON data: {error}") from error
