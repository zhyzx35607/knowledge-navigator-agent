# Golden 100 offline evaluation

Reproduce the committed deterministic corpus with `python -m navigator.evaluate --dataset benchmarks/golden_100/dataset.json --mode offline --check-golden --output evals/results/golden-100-offline.json`. The command runs the production API and isolated SQLite store. No external model or embedding endpoint is used. Any dense or live-embedding score requires `--mode live` and a configured real embedding service. Unconfigured dense and three-way fusion routes are skipped. The offline `bm25_graph` comparator combines BM25 with the graph channel and has an empty dense leg.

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

Hit@6 is measured over 80 answerable prompts. Refusal precision is correct no-answer abstentions divided by all abstentions across all 100 prompts. Scope leakage counts returned documents outside the effective document/collection intersection.

| Route | Hit@6 | MRR@6 | Scope leaks | Refusal precision | No-answer abstention | Full hop chains | Citation version checks |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| bm25 | 1.000 | 1.000 | 0 | 1.000 | 1.000 | 15/15 | 15/15 |
| graph | 0.562 | 0.562 | 0 | 0.571 | 1.000 | 5/15 | 15/15 |
| bm25_graph | 1.000 | 0.819 | 0 | 1.000 | 1.000 | 15/15 | 15/15 |

Graph-only retrieval has lower Hit@6 than BM25 on this synthetic benchmark. Combining graph and BM25 did not improve Hit@6 over the BM25 single-route baseline, so the material-improvement criterion remains open. This offline benchmark has no Dense route score and makes no semantic-embedding accuracy claim. The offline bm25_graph route is a two-route comparator, not three-way RRF. A real embedding service is required to measure three-way fusion.

## Reproducibility

- Dataset SHA-256: `b21ec63a40f399eca32c5cac20515e1972acaf1e5fcfcba52c508510b6935092`
- Implementation SHA-256: `44534996f15c4efe2dd1ea714b0042245ab413135b099eb93913511c76da437e`
- Source revision during measurement: `411c2369d9a7f9a31f30d576aaf9a4e9095c441c` (working tree dirty: `true`)
- Runtime: Python `3.12.3` on `Linux-6.8.0-147-generic-x86_64-with-glibc2.39`
- The output JSON contains every case's expected and retrieved IDs, effective scope leak count, refusal outcome, route diagnostics, citation freshness, conflict detection, and latency.
