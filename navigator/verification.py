"""Deterministic sentence anchors and explicit fact conflicts. SPDX-License-Identifier: MIT"""
from difflib import SequenceMatcher, unified_diff
import re
import unicodedata

_SENTENCE = re.compile(r"[^\n。！？!?]+?(?:[。！？!?]+|\.(?!\d)(?=\s|$)|(?=\n|$))")
_FACT = re.compile(
    r"^(?P<subject>[\w][\w .()/+-]{0,100}?)\s*(?:=|:|：|\bis\b|\bwas\b|为|是)\s*"
    r"(?P<value>\d{4}[-/]\d{1,2}[-/]\d{1,2}|[-+]?\d+(?:\.\d+)?|enabled|disabled|true|false|"
    r"supported|unsupported|approved|rejected|可用|不可用|支持|不支持|通过|拒绝)"
    r"(?:\s*(?P<unit>%|ms|s|kg|kb|mb|gb|days?|hours?|users?|units?|天|小时|个))?[.。!！]?$", re.I)


def sentences(text):
    for match in _SENTENCE.finditer(text):
        clean = match.group().strip()
        if clean:
            yield match.start() + len(match.group()) - len(match.group().lstrip()), clean


def normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).split())


def verify_citation(citation, current):
    original = citation["quote"]
    if current is None:
        state, reason, start, replacement = "deleted", "文档已删除", -1, ""
    elif current["digest"] == citation["digest"] and current["version"] == citation["version"] and original in current["body"]:
        return {"freshness": "current", "stale": False, "stale_reason": None}
    else:
        body = current["body"]
        start = body.find(original)
        replacement = original
        if start < 0:
            target = normalized(original)
            options = list(sentences(body))
            anchors = list(sentences(original))
            if len(anchors) > 1:
                options = [(offset, body[offset:options[i + len(anchors) - 1][0] +
                                         len(options[i + len(anchors) - 1][1])])
                           for i, (offset, _) in enumerate(options) if i + len(anchors) <= len(options)]
            matches = ((SequenceMatcher(None, target, normalized(candidate), autojunk=False).ratio(),
                        -abs(offset - citation.get("start", 0)), offset, candidate)
                       for offset, candidate in options if .5 * len(target) <= len(candidate) <= 2 * len(target))
            score, _, start, replacement = max(matches, default=(0, 0, -1, ""))
            if score < .45:
                start, replacement = -1, ""
        if start >= 0 and normalized(replacement) == normalized(original):
            return {"freshness": "relocated", "stale": False, "stale_reason": None,
                    "current_start": start, "current_end": start + len(replacement),
                    "current_version": current["version"], "current_quote": replacement}
        state, reason = ("changed" if replacement else "missing"), "文档已更新，引文已修改或删除"
    return {"freshness": state, "stale": True, "stale_reason": reason, "current_start": start,
            "current_end": start + len(replacement) if start >= 0 else None,
            "current_version": current["version"] if current else None, "current_quote": replacement,
            "diff": list(unified_diff(original.splitlines(), replacement.splitlines(),
                                      fromfile="original", tofile="current", lineterm=""))}


def conflicts(evidence):
    claims = {}
    pairs = []
    for item in evidence:
        for offset, sentence in sentences(item["quote"]):
            match = _FACT.fullmatch(normalized(sentence))
            if not match:
                continue
            subject, value, unit = (match["subject"].casefold().strip(), match["value"].casefold(),
                                    (match["unit"] or "").casefold())
            if re.fullmatch(r"[-+]?\d+(?:\.\d+)?", value):
                from decimal import Decimal

                value = Decimal(value)
            elif re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}", value):
                value = tuple(map(int, re.split(r"[-/]", value)))
            reference = {key: item[key] for key in ("citation_id", "document_id", "version", "title", "digest")}
            start = item.get("start", 0) + offset
            reference.update(quote=sentence, start=start, end=start + len(sentence))
            key = (subject, unit, type(value))
            for other_value, other in claims.get(key, []):
                if value != other_value and reference["document_id"] != other["document_id"]:
                    pairs.append({"subject": subject, "left": other, "right": reference})
                    if len(pairs) == 30:
                        return pairs
            claims.setdefault(key, []).append((value, reference))
    return pairs
