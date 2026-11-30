"""Section and child spans in Unicode code points. SPDX-License-Identifier: MIT"""
import re

_STRUCTURE = re.compile(r"(?m)^(?: {0,3}#{1,6}[ \t]+[^\n]+| {0,3}```[^\n]*| {0,3}~~~[^\n]*)")


def hierarchy(body):
    boundaries = [0]
    fence = None
    for match in _STRUCTURE.finditer(body):
        marker = match.group().lstrip()[:3]
        if marker in {"```", "~~~"}:
            if fence in (None, marker):
                fence = None if fence else marker
        elif fence is None and match.start():
            boundaries.append(match.start())
    boundaries.append(len(body))
    for start, end in zip(boundaries, boundaries[1:]):
        for paragraph in re.finditer(r"\S.*?(?=\n[ \t\r]*\n|\Z)", body[start:end], re.S):
            left, right = start + paragraph.start(), start + paragraph.end()
            while right > left and body[right - 1].isspace():
                right -= 1
            for offset in range(left, right, 500):
                yield start, end, offset, min(offset + 500, right)
