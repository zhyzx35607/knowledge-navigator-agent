"""Command-line ingestion, retrieval, and synthetic graph generation."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any, Iterable

from .database import SQLiteEvidenceStore
from .models import EvidenceGraph
from .retrieval import retrieve
from .synthetic import make_random_case


def _record(entity: Any) -> dict[str, Any]:
    if is_dataclass(entity) and not isinstance(entity, type):
        return asdict(entity)
    return {
        key: getattr(entity, key)
        for key in ("id", "text", "source", "target", "cost", "source_ids", "uri", "title", "locator", "metadata")
        if hasattr(entity, key)
    }


def _selected_result(result: Any) -> dict[str, Any]:
    return {
        "nodes": [_record(result.nodes[key]) for key in sorted(result.nodes)],
        "edges": [_record(result.edges[key]) for key in sorted(result.edges)],
        "sources": [_record(result.sources[key]) for key in sorted(result.sources)],
        "total_cost": result.total_cost,
        "token_count": result.token_count,
        "omitted_anchors": list(result.omitted_anchors),
        "unreachable_anchors": list(result.unreachable_anchors),
        "omitted_reasons": dict(result.omitted_reasons),
        "incomplete_search": result.incomplete_search,
        "expansions": result.expansions,
        "heuristic": result.heuristic,
        "limitations": list(result.limitations),
    }


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    ingest = commands.add_parser("ingest", help="replace an SQLite evidence index from JSONL files")
    ingest.add_argument("--database", required=True, type=Path)
    ingest.add_argument("--nodes", required=True, type=Path)
    ingest.add_argument("--edges", required=True, type=Path)
    ingest.add_argument("--sources", required=True, type=Path)

    retrieval = commands.add_parser("retrieve", help="select a budgeted evidence subgraph")
    retrieval.add_argument("--database", required=True, type=Path)
    retrieval.add_argument("--nodes", type=Path, help="optional JSONL replacement before retrieval")
    retrieval.add_argument("--edges", type=Path)
    retrieval.add_argument("--sources", type=Path)
    retrieval.add_argument("--anchors", nargs="+", required=True)
    retrieval.add_argument("--max-cost", type=float, required=True)
    retrieval.add_argument("--token-budget", type=int, required=True)
    retrieval.add_argument("--max-expansions", type=int, default=10000)

    generate = commands.add_parser("generate", help="write a deterministic synthetic graph as JSONL")
    generate.add_argument("--seed", type=int, default=731)
    generate.add_argument("--node-count", type=int, default=12)
    generate.add_argument("--anchor-count", type=int, default=3)
    generate.add_argument("--nodes", required=True, type=Path)
    generate.add_argument("--edges", required=True, type=Path)
    generate.add_argument("--sources", required=True, type=Path)
    generate.add_argument("--anchors-output", type=Path, help="optional file containing the anchor ID list")
    return parser


def _write_jsonl(path: Path, records: Iterable[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for record in records:
            row = _record(record)
            # Empty optional source fields have the same meaning as omitted
            # fields and are accepted consistently by JSONL ingestion.
            for key in ("title", "locator"):
                if key in row and row[key] == "":
                    del row[key]
            stream.write(json.dumps(row, ensure_ascii=False, sort_keys=True, allow_nan=False))
            stream.write("\n")


def _run(arguments: argparse.Namespace) -> dict[str, Any]:
    if arguments.command == "generate":
        case = make_random_case(
            arguments.seed,
            node_count=arguments.node_count,
            anchor_count=arguments.anchor_count,
        )
        _write_jsonl(arguments.nodes, case.graph.nodes.values())
        _write_jsonl(arguments.edges, case.graph.edges.values())
        _write_jsonl(arguments.sources, case.graph.sources.values())
        if arguments.anchors_output:
            arguments.anchors_output.parent.mkdir(parents=True, exist_ok=True)
            arguments.anchors_output.write_text(
                json.dumps(list(case.anchors), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        return {"nodes": len(case.graph.nodes), "edges": len(case.graph.edges), "sources": len(case.graph.sources), "anchors": list(case.anchors)}

    with SQLiteEvidenceStore(arguments.database) as store:
        if arguments.command == "ingest":
            store.ingest_jsonl(arguments.nodes, arguments.edges, arguments.sources)
            ingested_graph = store.load_graph()
            return {
                "status": "ingested",
                "database": str(arguments.database),
                "counts": {
                    "nodes": len(ingested_graph.nodes),
                    "edges": len(ingested_graph.edges),
                    "sources": len(ingested_graph.sources),
                },
            }

        input_paths = (arguments.nodes, arguments.edges, arguments.sources)
        if any(path is not None for path in input_paths):
            if not all(path is not None for path in input_paths):
                raise ValueError("--nodes, --edges, and --sources must be supplied together")
            store.ingest_jsonl(arguments.nodes, arguments.edges, arguments.sources)
        graph: EvidenceGraph = store.load_graph()
        result = retrieve(
            graph,
            arguments.anchors,
            max_cost=arguments.max_cost,
            token_budget=arguments.token_budget,
            max_expansions=arguments.max_expansions,
        )
        return _selected_result(result)


def main(argv: list[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    try:
        response = _run(arguments)
    except Exception as error:
        print(f"evidence-subgraph: {error}", file=sys.stderr)
        return 2
    json.dump(response, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
