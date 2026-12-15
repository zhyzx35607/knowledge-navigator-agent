"""Compatibility exports for the source-aligned bilingual reader."""
from knowledge_navigator_agent.bilingual_reader import (
    BilingualReader,
    TranslationFailure,
    split_paragraphs,
)

__all__ = ["BilingualReader", "TranslationFailure", "split_paragraphs"]
