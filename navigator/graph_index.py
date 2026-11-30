"""Scoped entity co-occurrence graph. SPDX-License-Identifier: MIT"""
from collections import defaultdict
from itertools import combinations
import re

_ENTITY = re.compile(r"[A-Z][A-Za-z0-9_]*(?: [A-Z][A-Za-z0-9_]*){0,2}|[a-z][a-z0-9]*[_-][a-z0-9_-]+|[\u3400-\u9fff]{2,}")
_CODE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
_INLINE_CODE = re.compile(r"`([^`\n]+)`")
_WINDOW = 160


def _occurrences(text):
    for match in _ENTITY.finditer(text):
        value = match.group().casefold()
        if '\u3400' <= value[0] <= '\u9fff':
            for index in range(len(value) - 1):
                yield match.start() + index, value[index:index + 2]
        else:
            yield match.start(), value
            offset = match.start()
            for word in value.split():
                yield offset, word
                offset += len(word) + 1


def entities(text):
    return list(dict.fromkeys(entity for _, entity in _occurrences(text)))


def index_chunk(conn, chunk_id, document_id, quote, heading, title, code_ranges):
    context = list(dict.fromkeys(entities(title) + entities(heading)))[:16]
    positions = defaultdict(list)
    for node in context:
        positions[node].append(0)
    occurrences = list(_occurrences(quote))
    code_ranges = [*code_ranges, *(match.span(1) for match in _INLINE_CODE.finditer(quote))]
    for start, end in code_ranges:
        occurrences.extend((match.start(), match.group().casefold()) for match in _CODE.finditer(quote, start, end))
    for offset, node in sorted(occurrences):
        if node in positions or len(positions) < 48:
            positions[node].append(offset)
    conn.executemany("INSERT INTO graph_mentions VALUES (?,?,?)",
                     ((chunk_id, document_id, node) for node in positions))
    conn.executemany("INSERT INTO graph_edges VALUES (?,?,?,?)",
                     ((chunk_id, document_id, a, b) for a, b in combinations(sorted(positions), 2)
                      if any(abs(left - right) <= _WINDOW for left in positions[a] for right in positions[b])))


def ranking(conn, query, scope, limit):
    if not scope:
        return []
    marks = ",".join("?" for _ in scope)
    words = set(re.findall(r"[a-z0-9_-]+", query.casefold())) | set(entities(query))
    if not words:
        return []
    mentions = defaultdict(list)
    for chunk, node in conn.execute(f"""SELECT chunk_id,entity FROM graph_mentions
            WHERE document_id IN ({marks}) ORDER BY chunk_id,entity""", scope):
        mentions[node].append(chunk)
    seeds = words & mentions.keys()
    if not seeds:
        return []
    adjacency = defaultdict(lambda: defaultdict(int))
    for a, b in conn.execute(f"""SELECT source,target FROM graph_edges
            WHERE document_id IN ({marks}) ORDER BY chunk_id,source,target""", scope):
        adjacency[a][b] += 1
        adjacency[b][a] += 1
    restart = dict.fromkeys(sorted(seeds), 1 / len(seeds))
    scores = restart
    for _ in range(2):
        updated = defaultdict(float, {node: score * .2 for node, score in restart.items()})
        for node, score in scores.items():
            neighbors = adjacency[node]
            total = sum(neighbors.values())
            if total:
                for neighbor, weight in neighbors.items():
                    updated[neighbor] += .8 * score * weight / total
            else:
                updated[node] += .8 * score
        scores = updated
    ranked = defaultdict(float)
    for node, score in scores.items():
        for chunk in mentions[node]:
            ranked[chunk] += score / len(mentions[node])
    return sorted(ranked, key=lambda chunk: (-ranked[chunk], chunk))[:limit]
