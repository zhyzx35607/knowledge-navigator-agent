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

The predeclared pass rule is in [golden-100-protocol.md](golden-100-protocol.md): three-way RRF must beat each single route by at least 5 percentage points in Hit@6 and pass paired one-sided exact McNemar tests with Holm correction (family-wise alpha 0.05), with zero scope leaks and refusal precision at least 0.95. We do not tune on the scored set.

A fixed-query BM25 measurement on this dataset scores Hit@6 **1.000 (80/80)**, MRR@6 0.99375, zero scope leaks, and refusal precision 1.000. The existing production graph measurement scores Hit@6 0.375, with 15 false refusals; the existing BM25+graph RRF measurement scores Hit@6 1.000 and MRR@6 0.676875, zero leaks, and refusal precision 1.000. Therefore the three-way improvement gate cannot be met on this set: a route cannot exceed BM25's perfect Hit@6. The RRF result also fails the five-point improvement requirement.

These numbers are not a valid final comparison: the environment has no configured dense model or endpoint, so no dense-only or genuine three-way result was measured. The recorded offline bm25_graph route has an empty dense leg and is included only as a diagnostic. The required dense evaluation remains open; no synthetic vectors are substituted. The evaluator's cross-document chain check also fails on unassisted original queries (0/15 chains cited). The previous scorer appended labeled source titles and bodies to those queries; that is label leakage and has been removed from the measurement procedure. Consequently, the workflow's --check-golden gate remains red pending a defensible benchmark redesign and real dense comparison.

The scored corpus has a structural ceiling: each answerable prompt currently retrieves at least one relevant document in BM25's top six. To demonstrate material gain, create and freeze a revised, independently-authored, more discriminating set before another comparison, with held-out tuning data and no evidence text injected into prompts. Preserve the current Golden 100 as an audit fixture and document any versioned benchmark change.

## Reproducibility

- Dataset SHA-256: `b21ec63a40f399eca32c5cac20515e1972acaf1e5fcfcba52c508510b6935092`
- Implementation SHA-256: `49b89ded6ce1637adcb9b36311ae29162bff538f7b9fcf4e32ebd58883820134`
- Source revision during measurement: `d0e2ca8188cda062a178b14e92268398738bd2a6` (working tree dirty: `true`)
- Runtime: Python `3.12.3` on `Linux-6.8.0-147-generic-x86_64-with-glibc2.39`
- The output JSON contains every case's expected and retrieved IDs, effective scope leak count, refusal outcome, route diagnostics, citation freshness, conflict detection, and latency.
