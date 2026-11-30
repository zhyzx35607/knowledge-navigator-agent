"""Section and child spans in Unicode code points. SPDX-License-Identifier: MIT"""
import re

_STRUCTURE = re.compile(
    r"(?m)^ {0,3}(?:#{1,6}[ \t]+[^\n]+|(?P<fence>`{3,}|~{3,})(?P<info>[^\n]*))"
)


def _structure(body):
    boundaries = [0]
    code = []
    fence = None
    for match in _STRUCTURE.finditer(body):
        marker = match["fence"]
        if marker:
            info = match["info"]
            if fence is None and (marker[0] != "`" or "`" not in info):
                fence, code_start = marker, match.end()
            elif fence and marker[0] == fence[0] and len(marker) >= len(fence) and not info.strip():
                code.append((code_start, match.start()))
                fence = None
        elif fence is None and match.start():
            boundaries.append(match.start())
    if fence:
        code.append((code_start, len(body)))
    boundaries.append(len(body))
    return boundaries, code


def hierarchy(body):
    boundaries, _ = _structure(body)
    for start, end in zip(boundaries, boundaries[1:]):
        for paragraph in re.finditer(r"\S.*?(?=\n[ \t\r]*\n|\Z)", body[start:end], re.S):
            left, right = start + paragraph.start(), start + paragraph.end()
            while right > left and body[right - 1].isspace():
                right -= 1
            for offset in range(left, right, 500):
                yield start, end, offset, min(offset + 500, right)


def code_blocks(body):
    _, code = _structure(body)
    return code
