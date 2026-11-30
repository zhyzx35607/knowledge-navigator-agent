# Golden 100 offline evaluation

Dataset: `benchmarks/golden_100/dataset.json`. The corpus is synthetic and committed with the source. The runner uses the production scoped retrieval API with an isolated SQLite database and no model or embedding endpoint.

Run with `python -m navigator.evaluate --dataset benchmarks/golden_100/dataset.json --mode bm25 --output evals/results/golden-100-offline.json`.

The dataset includes 30 single-hop, 15 cross-document, 15 numeric/date, 12 scope-attack, 3 stale-citation, and 25 unanswerable prompts. The stale-citation cases query synthetic sources whose current-version verification is covered by the dedicated versioned-document tests. Scope-attack cases constrain API requests to a document/collection intersection. Every response was checked against that intersection.

Offline BM25 report results: Hit@6 0.667, MRR@6 0.667, section recall 0.889, scope leaks 0, unanswerable abstention 1.0, refusal precision 0.714, request errors 0. These are deterministic local retrieval results, not external-model accuracy. No dense result is reported without a real embedding service. Configure one and run `--mode all` to record live dense comparisons.

The full report records dataset and implementation hashes, runtime, every case outcome, scope leaks, and latency.
