"""Run the knowledge navigator application with ``python -m navigator``.

The command deliberately delegates option parsing to Uvicorn.  This keeps the
module entry point in sync with the existing ``uvicorn navigator.main:app``
entry point and exposes the usual ``--host`` and ``--port`` options without
duplicating Uvicorn's CLI configuration here.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence

import uvicorn


def main(argv: Sequence[str] | None = None) -> int:
    """Start the ASGI application and return Uvicorn's exit status.

    ``argv`` is injectable for callers and tests.  Uvicorn expects the ASGI
    application import string as its positional argument, so prepend the
    project's application target before forwarding command-line options.
    """

    arguments = ["navigator.main:app", *(sys.argv[1:] if argv is None else argv)]
    result = uvicorn.main.main(
        args=arguments,
        prog_name="python -m navigator",
        standalone_mode=False,
    )
    return int(result or 0)


if __name__ == "__main__":
    raise SystemExit(main())
