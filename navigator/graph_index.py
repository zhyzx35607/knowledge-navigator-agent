"""Scoped entity co-occurrence graph. SPDX-License-Identifier: MIT"""
from collections import defaultdict
from itertools import combinations
import re

_ENTITY = re.compile(r"[A-Z][A-Za-z0-9_]*(?: [A-Z][A-Za-z0-9_]*){0,2}|[a-z][a-z0-9]*[_-][a-z0-9_-]+|[\u3400-\u9fff]{2,}")


def entities(text):
    found = {}
    for match in _ENTITY.finditer(text):
        value = match.group().casefold()
        if '\u3400' <= value[0] <= '\u9fff':
            for index in range(len(value) - 1):
                found[value[index:index + 2]] = None
        else:
            found[value] = None
            found.update(dict.fromkeys(value.split()))
    return list(found)


def index_chunk(conn, chunk_id, document_id, quote, heading):
    nodes = entities(heading[:160] + "\n" + quote)[:48]
    conn.executemany("INSERT INTO graph_mentions VALUES (?,?,?)",
                     ((chunk_id, document_id, node) for node in nodes))
    conn.executemany("INSERT INTO graph_edges VALUES (?,?,?,?)",
                     ((chunk_id, document_id, a, b) for a, b in combinations(nodes, 2)))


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
