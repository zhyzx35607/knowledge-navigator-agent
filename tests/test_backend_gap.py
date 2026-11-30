"""Regression coverage for graph structure and citation anchors. SPDX-License-Identifier: MIT"""
from navigator.chunking import hierarchy
from navigator.store import Store
from navigator.verification import verify_citation


def test_long_code_fence_requires_matching_closer():
    section = "# First\n\n````markdown\n```\n# Example\n```markdown\n````\n\n"
    body = section + "# Second\n\nActual heading."
    assert {body[start:end] for start, end, _, _ in hierarchy(body)} == {section, body[len(section):]}


def test_title_and_code_are_graph_entities(tmp_path):
    store = Store(tmp_path / "graph.db")
    store.initialize()
    store.put("guide", "Corundum", "# Setup\n\n```python\n"
              + "# " + "x" * 590 + "\n"
              + "acquire()\n```\n\nThen use `release`.", [])
    assert store.graph_chunks("Corundum", ["guide"])
    assert any("acquire()" in row["quote"] for row in store.graph_chunks("acquire", ["guide"]))
    assert any("`release`" in row["quote"] for row in store.graph_chunks("release", ["guide"]))


def test_graph_edges_use_cooccurrence_window(tmp_path):
    store = Store(tmp_path / "graph.db")
    store.initialize()
    store.put("separated", "notes", "Aster. " + "quiet " * 32 + "Birch.", [])
    store.put("neighbor", "notes", "Birch forwards to Cedar.", [])
    assert {item["document_id"] for item in store.graph_chunks("Aster", ["separated", "neighbor"])} == {
        "separated"
    }


def test_relocated_duplicate_quote_prefers_original_context():
    quote = "Limit = 12."
    original = quote + "\n\nSection notes.\n\n" + quote
    body = "Introduction.\n\n" + original
    citation = {"quote": quote, "digest": "old", "version": 1, "start": original.rindex(quote),
                "parent_quote": original, "parent_start": 0}
    result = verify_citation(citation, {"body": body, "digest": "new", "version": 2})
    assert result["freshness"] == "relocated"
    assert result["current_start"] == body.rindex(quote)
