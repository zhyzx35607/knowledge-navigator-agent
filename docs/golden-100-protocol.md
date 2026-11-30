# Golden 100 retrieval protocol

This protocol was fixed before running the corrected comparison or tuning on development data. Keep the committed Golden 100 dataset and its relevance labels unchanged. Submit exactly each fixture's query and scope to the production API; evidence labels and reference text are scoring inputs only.

Run BM25, dense cosine retrieval, graph retrieval, and weighted three-way reciprocal rank fusion against the same indexed corpus and effective scope. Hit@6 is the fraction of the 80 answerable prompts whose first six returned citations include at least one labeled relevant document. Compare fusion against each single route on the same prompts. Require an absolute improvement of at least five percentage points over every single route and a one-sided exact paired McNemar test below 0.05 after Holm adjustment for the three comparisons. Report wins and losses on discordant prompts. Also require zero out-of-scope citations and at least 95% refusal precision for fusion.

Use independently authored, unscored examples to select any model thresholds or weights. Freeze the settings before scoring, and publish negative results if the fixed dataset cannot demonstrate the required improvement. Do not weaken baseline settings, change relevance labels, or substitute a different metric to claim a pass.
