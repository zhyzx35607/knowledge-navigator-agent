from __future__ import annotations

import hashlib
import json
import math
import re
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator

WORD = re.compile(r"[\w]+", re.UNICODE)


@dataclass(frozen=True)
class IndexChunk:
    id: str
    path: str
    heading: str
    start: int
    end: int
    text: str
    fingerprint: str

    def citation(self) -> dict[str, object]:
        return {"path": self.path, "heading": self.heading, "start_byte": self.start,
                "end_byte": self.end, "chunk_id": self.id}


def _fingerprint(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _paragraphs(path: Path, block_size: int = 65536) -> Iterator[tuple[int, int, str, str]]:
    """Yield bounded UTF-8-safe line records with current Markdown heading."""
    heading = ""
    pending = bytearray()
    position = 0
    for block_start in range(0, path.stat().st_size, block_size):
        with path.open("rb") as stream:
            stream.seek(block_start)
            block = stream.read(block_size)
        pending.extend(block)
        while b"\n" in pending:
            line, _, rest = pending.partition(b"\n")
            pending = bytearray(rest)
            # Keep byte positions relative to the source while excluding the
            # carriage return that belongs to a Windows CRLF line ending.
            content = line[:-1] if line.endswith(b"\r") else line
            start, end = position, position + len(content)
            position += len(line) + 1
            try:
                decoded = content.decode("utf-8")
            except UnicodeDecodeError:
                decoded = content.decode("utf-8", errors="replace")
            match = re.match(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$", decoded)
            if match:
                heading = match.group(2)
                continue
            if decoded.strip():
                yield start, end, heading, decoded
    if pending:
        start, end = position, position + len(pending)
        decoded = pending.decode("utf-8", errors="replace")
        match = re.match(r"^ {0,3}(#{1,6})\s+(.+?)\s*#*\s*$", decoded)
        if match:
            heading = match.group(2)
        elif decoded.strip():
            yield start, end, heading, decoded


def parse_file(path: Path, max_chars: int = 900) -> Iterator[tuple[int, int, str, str]]:
    if max_chars < 1:
        raise ValueError("max_chars must be positive")
    for start, end, heading, line in _paragraphs(path):
        if len(line) <= max_chars:
            yield start, end, heading, line
            continue
        char_offset = 0
        byte_offset = 0
        while char_offset < len(line):
            text = line[char_offset:char_offset + max_chars]
            encoded = text.encode("utf-8")
            yield start + byte_offset, start + byte_offset + len(encoded), heading, text
            char_offset += len(text)
            byte_offset += len(encoded)


class DocumentIndex:
    """Incremental deterministic index persisted as a compact JSON document."""

    def __init__(self, index_path: str | Path, *, chunk_chars: int = 900):
        if chunk_chars < 1:
            raise ValueError("chunk_chars must be positive")
        self.path = Path(index_path)
        self.chunk_chars = chunk_chars
        self.documents: dict[str, dict[str, object]] = {}
        self.chunks: list[IndexChunk] = []
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        data = json.loads(self.path.read_text(encoding="utf-8"))
        self.documents = data.get("documents", {})
        self.chunks = [IndexChunk(**entry) for entry in data.get("chunks", [])]

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        temp.write_text(json.dumps({"documents": self.documents,
                                    "chunks": [asdict(chunk) for chunk in self.chunks]},
                                   ensure_ascii=False, sort_keys=True, separators=(",", ":")), encoding="utf-8")
        temp.replace(self.path)

    def refresh(self, corpus: str | Path) -> dict[str, list[str]]:
        root = Path(corpus).resolve()
        paths = sorted(p for p in root.rglob("*") if p.is_file() and p.suffix.lower() in {".txt", ".md", ".markdown"})
        current = {p.relative_to(root).as_posix(): p for p in paths}
        previous = {key: value for key, value in self.documents.items() if key in current}
        reused = set()
        rebuilt: list[IndexChunk] = []
        changed, removed = [], sorted(set(self.documents) - set(current))
        existing_by_path: dict[str, list[IndexChunk]] = defaultdict(list)
        for chunk in self.chunks:
            existing_by_path[chunk.path].append(chunk)
        docs: dict[str, dict[str, object]] = {}
        for rel, file_path in current.items():
            raw = file_path.read_bytes()
            digest = _fingerprint(raw)
            old = previous.get(rel)
            docs[rel] = {"fingerprint": digest, "size": len(raw), "chunk_chars": self.chunk_chars}
            if old and old.get("fingerprint") == digest and int(old.get("chunk_chars", self.chunk_chars)) == self.chunk_chars:
                reused.add(rel)
                rebuilt.extend(existing_by_path[rel])
                continue
            changed.append(rel)
            for start, end, heading, text in parse_file(file_path, self.chunk_chars):
                fingerprint = _fingerprint(text.encode("utf-8"))
                identity = _fingerprint(json.dumps([rel, start, end, heading, fingerprint], ensure_ascii=False).encode())
                rebuilt.append(IndexChunk(identity, rel, heading, start, end, text, fingerprint))
            docs[rel]["chunk_chars"] = self.chunk_chars
        self.documents, self.chunks = docs, sorted(rebuilt, key=lambda item: (item.path, item.start, item.id))
        self._save()
        return {"changed": changed, "removed": removed, "reused": sorted(reused)}

    def search(self, query: str, limit: int = 10) -> list[dict[str, object]]:
        if limit < 0 or limit > 1000:
            raise ValueError("limit must be between 0 and 1000")
        terms = [term.casefold() for term in WORD.findall(query)]
        if not terms or not limit:
            return []
        n = len(self.chunks)
        documents = [Counter(t.casefold() for t in WORD.findall(c.text)) for c in self.chunks]
        df = Counter(term for term in set(terms) for doc in documents if doc[term])
        average = sum(sum(doc.values()) for doc in documents) / n if n else 0
        ranked = []
        for chunk, frequencies in zip(self.chunks, documents):
            length = sum(frequencies.values())
            score = 0.0
            for term in terms:
                frequency = frequencies[term]
                if not frequency:
                    continue
                idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
                denominator = frequency + 1.2 * (0.25 + 0.75 * length / (average or 1))
                boost = 1.6 if term in WORD.findall(chunk.heading.casefold()) else 1.0
                score += idf * frequency * 2.2 / denominator * boost
            if score:
                ranked.append({"score": score, "text": chunk.text, "citation": chunk.citation()})
        return sorted(ranked, key=lambda item: (-float(item["score"]), str(item["citation"]["path"]),
                                                 int(item["citation"]["start_byte"])))[:limit]
