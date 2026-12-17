#!/usr/bin/env python3
"""Exercise cross-source lookup against explicitly supplied local files."""
from __future__ import annotations

import argparse
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024
MAX_DOCUMENTS = 20


def request(base_url: str, path: str, method: str = "GET",
            payload: dict | None = None) -> tuple[bytes, str]:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    call = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(call, timeout=15) as response:
            return response.read(), response.headers.get_content_type()
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        suffix = f": {detail}" if detail else ""
        raise RuntimeError(
            f"{method} {urllib.parse.urlsplit(path).path} returned HTTP {error.code}{suffix}"
        ) from None


def json_request(base_url: str, path: str, method: str = "GET",
                 payload: dict | None = None) -> dict:
    body, _ = request(base_url, path, method, payload)
    return json.loads(body)


def available_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def start_app(database: Path, port: int) -> subprocess.Popen:
    env = os.environ.copy()
    env["KNOWLEDGE_DB"] = str(database)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Uvicorn exited before its health check passed")
        try:
            health = json_request(base_url, "/api/health")
            if health.get("status") == "ok":
                return process
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.2)
    stop_app(process)
    raise RuntimeError("Timed out waiting for the application health check (60 seconds)")


def stop_app(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def load_sources(paths: list[Path], query: str) -> list[dict]:
    if len(paths) < 2:
        raise RuntimeError("Pass at least two local Markdown or TXT files; the first is current")
    if len(paths) > MAX_DOCUMENTS:
        raise RuntimeError(f"At most {MAX_DOCUMENTS} source files can be imported")
    if not query.strip() or len(query) > 200:
        raise RuntimeError("The query must contain 1–200 characters")

    sources = []
    seen_paths = set()
    seen_filenames = set()
    total_bytes = 0
    for path in paths:
        resolved = path.expanduser().resolve()
        if resolved in seen_paths:
            raise RuntimeError(f"Duplicate source path: {path}")
        seen_paths.add(resolved)
        if resolved.suffix.lower() not in {".md", ".txt"}:
            raise RuntimeError(f"Source must be a Markdown or TXT file: {path}")
        if not resolved.is_file():
            raise RuntimeError(f"Source file does not exist: {path}")
        filename = resolved.name
        if len(filename) > 120:
            raise RuntimeError(f"Filename exceeds 120 characters: {filename}")
        if filename.casefold() in seen_filenames:
            raise RuntimeError(f"Source filenames must be unique: {filename}")
        seen_filenames.add(filename.casefold())
        content = resolved.read_bytes()
        if len(content) > MAX_FILE_BYTES:
            raise RuntimeError(f"Source exceeds the 256 KiB import limit: {path}")
        total_bytes += len(content)
        if total_bytes > MAX_TOTAL_BYTES:
            raise RuntimeError("Sources exceed the 2 MiB total import limit")
        try:
            body = content.decode("utf-8-sig").strip()
        except UnicodeDecodeError:
            raise RuntimeError(f"Source is not UTF-8 text: {path}") from None
        if not body or len(body) > 80000 or "\0" in body:
            raise RuntimeError(f"Source must contain 1–80,000 non-NUL characters: {path}")
        sources.append({"path": resolved, "filename": filename, "content": content,
                        "body": body})

    if query not in sources[0]["body"]:
        raise RuntimeError(f"Query does not occur in current source: {sources[0]['path']}")
    if not any(query in source["body"] for source in sources[1:]):
        raise RuntimeError("Query must also occur in at least one other source")
    return sources


def import_sources(base_url: str, sources: list[dict]) -> list[dict]:
    result = json_request(base_url, "/api/documents/import", "POST", {
        "files": [{
            "filename": source["filename"],
            "content_base64": base64.b64encode(source["content"]).decode("ascii"),
        } for source in sources],
    })
    imported = result.get("imported", [])
    if result.get("count") != len(sources) or len(imported) != len(sources):
        raise RuntimeError("The application did not import every supplied source")
    for source, document in zip(sources, imported):
        source["document"] = document
    return imported


def verify_matches(base_url: str, result: dict, sources: list[dict], query: str) -> int:
    matches = result.get("exact_matches")
    if not isinstance(matches, list) or not matches:
        raise RuntimeError("Cross-source lookup returned no exact matches")
    current_id = sources[0]["document"]["id"]
    by_id = {source["document"]["id"]: source for source in sources}
    matched_ids = set()
    for match in matches:
        document_id = match.get("document_id")
        source = by_id.get(document_id)
        if source is None:
            raise RuntimeError("Lookup returned a document outside this isolated import")
        if document_id == current_id:
            raise RuntimeError("Cross-source lookup unexpectedly returned the current source")
        matched_ids.add(document_id)
        body = source["body"]
        start, end = match["start"], match["end"]
        if (not isinstance(start, int) or not isinstance(end, int) or
                body[start:end] != query or match.get("quote") != query):
            raise RuntimeError(f"Match offsets do not point to the source text: {source['filename']}")
        left, right = max(0, start - 90), min(len(body), end + 90)
        if (match.get("before") != body[left:start] or
                match.get("after") != body[end:right] or
                match.get("context") != body[left:right]):
            raise RuntimeError(f"Match context differs from source text: {source['filename']}")
        document = source["document"]
        if match.get("title") != document["title"] or match.get("match_type") != "exact":
            raise RuntimeError("Lookup result title or match type is incorrect")

        parsed = urllib.parse.urlsplit(match["source_url"])
        params = urllib.parse.parse_qs(parsed.query)
        expected = {
            "document_id": document_id,
            "read": "1",
            "version": str(match["version"]),
            "start": str(start),
            "end": str(end),
        }
        if parsed.path != "/" or any(params.get(key) != [value]
                                      for key, value in expected.items()):
            raise RuntimeError("Source link does not carry reader, version, and offset parameters")

        version = json_request(
            base_url, f"/api/documents/{document_id}/versions/{match['version']}"
        )
        if (version.get("body") != body or version.get("title") != document["title"] or
                version["body"][start:end] != query):
            raise RuntimeError("Source link points to an incorrect saved version or offset")
        page, content_type = request(base_url, match["source_url"])
        if content_type != "text/html" or b'id="reading-body"' not in page:
            raise RuntimeError("Source link did not open the reader page")

    expected_other_ids = {
        source["document"]["id"] for source in sources[1:] if query in source["body"]
    }
    if not matched_ids & expected_other_ids:
        raise RuntimeError("No matching result came from a non-current source containing the query")
    return len(matches)


def run(paths: list[Path], query: str) -> tuple[int, int]:
    sources = load_sources(paths, query)
    port = available_port()
    base_url = f"http://127.0.0.1:{port}"
    process = None
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).expanduser()
    if not temp_root.is_dir():
        raise RuntimeError(f"TMPDIR is not an existing directory: {temp_root}")
    with tempfile.TemporaryDirectory(prefix="knowledge-navigator-ci-recovery-",
                                     dir=temp_root) as run_dir:
        database = Path(run_dir) / "knowledge.sqlite3"
        try:
            process = start_app(database, port)
            import_sources(base_url, sources)
            result = json_request(base_url, "/api/cross-source-lookup", "POST", {
                "query": query,
                "current_document_id": sources[0]["document"]["id"],
                "scope": "all",
            })
            checked = verify_matches(base_url, result, sources, query)
        finally:
            stop_app(process)
    return len(sources), checked


def main() -> int:
    parser = argparse.ArgumentParser(
        description=("Import explicitly supplied local Markdown/TXT files into an isolated "
                     "database and smoke-test cross-source lookup.")
    )
    parser.add_argument("--query", required=True, help="Exact phrase present in current and another source")
    parser.add_argument("sources", nargs="+", type=Path,
                        help="Local Markdown/TXT files; the first file is the current source")
    try:
        args = parser.parse_args()
        source_count, match_count = run(args.sources, args.query)
    except (OSError, RuntimeError, ValueError, KeyError, IndexError, TypeError) as error:
        print(f"Current-head CI recovery smoke failed: {error}", file=sys.stderr)
        return 1
    print(f"Current-head CI recovery smoke passed: imported {source_count} local sources, "
          f"verified {match_count} exact matches, source versions, reader links, and offsets.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
