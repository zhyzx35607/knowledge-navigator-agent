"""Source-linked highlights grouped into topic notebooks."""

from knowledge_navigator_agent.evidence_collections import (
    EvidenceCollections as HighlightNotebooks,
)
from knowledge_navigator_agent.evidence_collections import create_router as _create_router


def create_router(store, notebooks):
    """Create the highlight notebook API using the shared collection storage."""
    return _create_router(store, notebooks, api_base="/api/highlight-notebooks")


__all__ = ["HighlightNotebooks", "create_router"]
