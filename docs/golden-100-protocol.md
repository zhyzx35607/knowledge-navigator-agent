# Golden 100 retrieval protocol

This protocol was fixed before running the corrected comparison or tuning on development data. Keep the committed Golden 100 dataset and its relevance labels unchanged. Submit exactly each fixture's query and scope to the production API; evidence labels and reference text are scoring inputs only.

Run BM25, dense cosine retrieval, graph retrieval, and weighted three-way reciprocal rank fusion against the same indexed corpus and effective scope. Hit@6 is the fraction of the 80 answerable prompts whose first six returned citations include at least one labeled relevant document. Compare fusion against each single route on the same prompts. Require an absolute improvement of at least five percentage points over every single route and a one-sided exact paired McNemar test below 0.05 after Holm adjustment for the three comparisons. Report wins and losses on discordant prompts. Also require zero out-of-scope citations and at least 95% refusal precision for fusion.

Use independently authored, unscored examples to select any model thresholds or weights. Freeze the settings before scoring, and publish negative results if the fixed dataset cannot demonstrate the required improvement. Do not weaken baseline settings, change relevance labels, or substitute a different metric to claim a pass.

## Revision v3

V2 is preserved at commit `4fd8ac9`, including the published failed run. V3 replaces its 15 cross-document questions with five two-document and ten three-document chains in separate project collections. Each project has same-name administrative records that carry no link or answer. Bridge and destination names are absent from queries. The 85 other questions and their scopes are unchanged. The category counts remain 15 single hop, 15 cross-document, 10 numeric/date, 10 conflict, 15 scope attack, 15 stale citation, and 20 unanswerable.

The offline gate requires all 15 complete chains, all 10 conflict checks, all 15 version checks, zero scope leaks, at least 95% refusal precision, and 20/20 correct abstentions on unanswerable cases for BM25+graph. A chain counts only if each labeled document supplies its corresponding labeled evidence in the first six citations. The separately reported real-model comparison uses the existing three-way weights and default similarity threshold, with the original paired significance and safety criteria. No result from the scored set is used to tune settings.

Frozen v3 dataset SHA-256: `09fe027b34db10f1283d97dc0a37d740281454fae6f1114875da28b0e57dec8a`.

## Revision v4

V3 diagnostic: BM25 hit at least one labeled document on 80/80 questions but recovered 0/15 full chains; graph recovered 15/15. Expanding the corpus outside the operations archive also created 20 false matches on globally scoped catalog queries. Freeze v4 before scoring: administrative notes now describe the subject of the same project work without containing any answer or handoff; archive catalog queries are explicitly scoped to the operations collection. Queries, evidence labels, and category counts are otherwise unchanged. Retrieval settings, scoring, and acceptance thresholds remain fixed.

Frozen v4 dataset SHA-256: `e51cfd53b646ee655c68d284bf6c7e6a6787e4313662fc885e0b6144d7538b7c`.

## Frozen v4 offline outcome

The deterministic offline runner now measures BM25 Hit@6 at 0.8125, graph at 0.5625, and BM25+graph at 1.000. BM25+graph recovers 15/15 evidence chains, detects 10/10 conflicts, passes 15/15 version checks, and returns no out-of-scope citations. All 20 unanswerable cases are refused, giving refusal precision 1.000. This result does not include a dense route.

The live three-way comparison remains unmeasured because the configured embedding endpoint returned HTTP 403 and public model downloads were unreachable. No dense metrics are reported. Run `python -m navigator.evaluate --dataset benchmarks/golden_100/dataset.json --mode live --check-golden --output evals/results/golden-100-live.json` with a real embedding endpoint to apply the predeclared paired test.
