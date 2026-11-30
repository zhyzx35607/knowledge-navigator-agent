# Golden 100 offline evaluation

Reproduce the committed deterministic corpus with `python -m navigator.evaluate --dataset benchmarks/golden_100/dataset.json --mode offline --check-golden --output evals/results/golden-100-offline.json`. The command runs the production API and isolated SQLite store. No external model or embedding endpoint is used. The offline `bm25_graph` comparator combines BM25 with graph retrieval, while the dense leg remains empty. Use `--mode live --check-golden` with a configured real embedding service to run the three-way paired acceptance test. A run without an embedding endpoint skips dense and three-way fusion, and cannot pass that test.

## Corpus validation

The runner rejects duplicate prompts or IDs, invalid relevance labels, multi-hop questions without distinct two/three-document evidence chains, scope attacks without an excluded collection, and stale-citation questions without version fixtures.

| Category | Count |
| --- | ---: |
| conflict | 10 |
| cross_document | 15 |
| numeric_date | 10 |
| scope_attack | 15 |
| single_hop | 15 |
| stale_citation | 15 |
| unanswerable | 20 |

The 15 cross-document questions carry explicit, independently sourced evidence chains of two or three documents. The 15 stale-citation cases update a cited source and check relocation, changed text, or missing text against a second version. The ten conflict cases include two differently versioned fact sources. The 15 scope-attack cases request a document in an excluded collection while another in-scope source contains the requested answer. The 20 unanswerable prompts use corpus-absent archival details.

## Retrieval results

The predeclared live pass rule is in [golden-100-protocol.md](golden-100-protocol.md): three-way RRF must beat each single route by at least 5 percentage points in Hit@6 and pass paired one-sided exact McNemar tests with Holm correction, with zero scope leaks and refusal precision of at least 0.95. No scored-set tuning or dense vector fabrication is used.

On the frozen v4 fixture, offline BM25 scored Hit@6 **0.8125 (65/80)**, graph scored **0.5625 (45/80)**, and BM25+graph scored **1.000 (80/80)**. BM25+graph recovered all 15 evidence chains, detected all 10 conflict cases, passed all 15 citation freshness checks, abstained correctly on all 20 unanswerable prompts, and returned zero out-of-scope citations. Its refusal precision was 1.000. This is a deterministic two-route offline result. It does not establish the separate three-route acceptance gate.

A real three-way comparison remains outstanding. No embedding endpoint was configured for this run. The available embedding endpoint returned HTTP 403, and public model downloads were unreachable from this runner. Without a real embedding service and retrievable model, dense and three-way results cannot be measured. The evaluator supports `--mode live --check-golden` and reports paired outcomes when all real routes run successfully.

## Reproducibility

- The dataset digest, source revision, implementation digest, per-case outcomes, and timing are recorded in `evals/results/golden-100-offline.json`.
- Runtime: Python `3.12.3` on `Linux-6.8.0-147-generic-x86_64-with-glibc2.39`
- The output JSON contains every case's expected and retrieved IDs, effective scope leak count, refusal outcome, route diagnostics, citation freshness, conflict detection, and latency.
