# Evidence subgraph backend

This package ingests a local graph from JSONL files into indexed SQLite tables
and retrieves a connected, source-attributed subgraph without an LLM, external
search service, or proprietary corpus.

## Input records

Each file contains one JSON object per line. Node records use `id`, `text`, and
optional `source_ids`. Edge records use `id`, `source`, `target`, nonnegative
`cost`, and optional `source_ids`. Source records use `id`, `uri`, optional
`title`, `locator`, and JSON-valued `metadata`. IDs may be omitted and are
derived deterministically from canonical record content. References and edge
endpoints are validated during ingestion. Re-ingestion replaces the database
contents transactionally.

## Retrieval heuristic

The retriever starts with the first supplied anchor whose text and provenance
fit the token budget. It repeatedly runs multi-source Dijkstra from every node
already in the selected subgraph and attaches the pending anchor with the
lowest incremental shortest-path cost that fits both budgets. Ties follow input
anchor order, then node and edge IDs. The sum of selected edge costs is checked
against `max_cost`. A path adds all of its intermediate nodes and edge
provenance, preserving a weakly connected output. Traversal may follow an edge
in either direction, while emitted edges retain their original orientation.

This is a greedy Steiner-subgraph heuristic. It does not guarantee a globally
minimum-cost connection across all anchors. It chooses a cost-shortest path for
each attachment before considering output-token use, so a more expensive path
with shorter text or provenance may fit better. Expansion limits can leave
reachability unresolved. The result reports `incomplete_search` and labels
unresolved anchors accordingly instead of calling them unreachable.

After anchor attachment, deterministic pruning keeps a minimum-cost spanning
tree over the selected subgraph and removes non-anchor leaves. This preserves
connectivity among every included anchor while dropping redundant edges and
branches. Omitted anchors are reported separately with a reason.

`token_count` sums Unicode word and punctuation tokens in canonical JSON for
each selected node, edge, and source record. This includes node text, source
identifiers, edge records, and source provenance. It excludes array and
response-envelope punctuation. The count is stable without a model tokenizer
and is not an estimate for a particular LLM tokenizer.

## CLI and verification

Run `python -m knowledge_backend.evidence_subgraph.cli --help` for local
`generate`, `ingest`, and `retrieve` commands. The verifier creates synthetic
graphs and exercises disconnected, tight-budget, and zero-cost-cycle cases.
For small graphs, `--compare-small-exhaustive` compares the selected edge cost
with an exact Steiner-tree baseline and reports any heuristic gap.

From the repository root:

```sh
python -m compileall -q knowledge_backend/evidence_subgraph
python -m knowledge_backend.evidence_subgraph.verify --seed 731 --graphs 100
python -m knowledge_backend.evidence_subgraph.verify --scenario disconnected --scenario tight-budget --scenario zero-cost-cycle --compare-small-exhaustive
```
