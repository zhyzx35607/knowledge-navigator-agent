"""Stable paragraph IDs shared by reading progress and reader features."""
from __future__ import annotations

import re


def split_paragraphs(body: str) -> list[dict[str, str]]:
    """Split blank-line-delimited paragraphs and assign stable IDs in source order."""
    parts = re.split(r"\r?\n(?:[ \t]*\r?\n)+", body)
    return [
        {"id": f"p{index:04d}", "original": part}
        for index, part in enumerate((part for part in parts if part.strip()), start=1)
    ]
