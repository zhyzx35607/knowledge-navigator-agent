#!/usr/bin/env python3
"""Run the source mind-map workflow against the configured real model provider.

The script starts an isolated app and removes its database after the run.
Exports are kept in artifacts/source-mindmap unless --output-dir is supplied.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "source_mindmap"
DIRECT_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
sys.path.insert(0, str(ROOT))

from navigator.model import ModelConfig


SOURCE_FILES = ("soil-and-water.md", "garden-observation.md")


def request(base_url: str, route: str, method: str = "GET", payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    call = urllib.request.Request(base_url + route, data=data, headers=headers, method=method)
    try:
        with DIRECT_OPENER.open(call, timeout=150) as response:
            return response.read(), response.headers.get_content_type()
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        suffix = f": {detail}" if isinstance(detail, str) and detail else ""
        raise RuntimeError(f"{method} {urllib.parse.urlsplit(route).path} returned HTTP {error.code}{suffix}") from None


def json_request(base_url: str, route: str, method: str = "GET", payload=None):
    body, _ = request(base_url, route, method, payload)
    return json.loads(body)


def available_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def provider_environment() -> tuple[dict[str, str], str]:
    environment = os.environ.copy()
    base_url = environment.get("MODEL_BASE_URL") or environment.get("OPENAI_BASE_URL", "")
    api_key = environment.get("MODEL_API_KEY") or environment.get("OPENAI_API_KEY", "")
    model_name = environment.get("MODEL_NAME") or environment.get("OPENAI_MODEL", "")
    environment.setdefault("MODEL_TIMEOUT", "120")
    if not base_url:
        raise RuntimeError("Set the existing provider's MODEL_BASE_URL or OPENAI_BASE_URL")
    if not model_name:
        headers = {"Authorization": "Bearer " + api_key} if api_key else {}
        try:
            response = httpx.get(base_url.rstrip("/") + "/models", headers=headers,
                                 timeout=20, follow_redirects=False, trust_env=False)
            response.raise_for_status()
            models = response.json().get("data", [])
        except (httpx.HTTPError, ValueError):
            raise RuntimeError("The configured provider model could not be discovered from its /models endpoint") from None
        available = [item.get("id") for item in models if isinstance(item, dict) and item.get("id")]
        if not available:
            raise RuntimeError("The configured provider /models endpoint returned no model IDs")
        model_name = next((name for name in ("gpt-6-luna", "gpt-6.2-sol") if name in available), available[0])
    environment.update(MODEL_BASE_URL=base_url, MODEL_NAME=model_name, MODEL_API_KEY=api_key)
    config = ModelConfig(base_url, model_name, api_key,
                         float(environment.get("MODEL_TIMEOUT", "30")),
                         int(environment.get("MODEL_MAX_STEPS", "6")))
    if not config.configured:
        raise RuntimeError("The configured provider URL or model name is invalid")
    return environment, model_name


def start_app(database: Path, port: int, environment: dict[str, str]) -> subprocess.Popen:
    environment["KNOWLEDGE_DB"] = str(database)
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=environment, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 45
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("The app stopped before its health endpoint became available")
        try:
            health = json_request(base_url, "/api/health")
            if health.get("status") == "ok":
                return process
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.25)
    stop_app(process)
    raise RuntimeError("The app health endpoint did not become available")


def stop_app(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)


def edit(base_url: str, map_id: str, data: dict, action: str, **fields) -> dict:
    return json_request(base_url, f"/api/source-mindmaps/{map_id}", "PATCH", {
        "expected_revision": data["revision"], "action": action, **fields,
    })


def verify_passages(base_url: str, data: dict) -> list[dict]:
    passages = []
    citations = set()
    documents = {item["id"]: item for item in json_request(base_url, "/api/documents")}
    for node in data["nodes"]:
        if node["origin"] == "user":
            if node["evidence"]:
                raise RuntimeError("A user-added node unexpectedly has source evidence")
            continue
        if not node["evidence"]:
            raise RuntimeError(f"Generated node {node['label']!r} has no supporting excerpt")
        for evidence in node["evidence"]:
            if evidence["citation_id"] in citations:
                continue
            citations.add(evidence["citation_id"])
            document = documents.get(evidence["document_id"])
            if document is None or document["version"] != evidence["version"]:
                raise RuntimeError("A cited passage does not resolve to the current saved source version")
            body = document["body"]
            if body[evidence["start"]:evidence["end"]] != evidence["quote"]:
                raise RuntimeError("A cited excerpt does not match the saved source character offsets")
            saved_version = json_request(base_url, f"/api/documents/{urllib.parse.quote(evidence['document_id'])}"
                                         f"/versions/{evidence['version']}")
            if saved_version["body"][evidence["start"]:evidence["end"]] != evidence["quote"]:
                raise RuntimeError("The passage link does not resolve to the saved source version")
            source_url = urllib.parse.urlsplit(evidence["source_url"])
            query = urllib.parse.parse_qs(source_url.query)
            if (query.get("document_id") != [evidence["document_id"]]
                    or query.get("version") != [str(evidence["version"])]
                    or query.get("start") != [str(evidence["start"])]
                    or query.get("end") != [str(evidence["end"])]
                    or query.get("citation_id") != [evidence["citation_id"]]):
                raise RuntimeError("A citation source link does not identify its saved source version")
            page, _ = request(base_url, source_url.path + "?" + source_url.query)
            if b"/static/app.js" not in page:
                raise RuntimeError("The passage source link did not open the Navigator reader")
            passages.append(evidence)
    if not passages:
        raise RuntimeError("The generated topic map has no resolvable supporting excerpts")
    return passages


def run(output_dir: Path, open_browser: bool) -> None:
    environment, model_name = provider_environment()

    temporary_root = ROOT / ".tmp"
    temporary_root.mkdir(exist_ok=True)
    run_dir = Path(tempfile.mkdtemp(prefix="source-mindmap-", dir=temporary_root))
    database = run_dir / "knowledge.sqlite3"
    environment.pop("KNOWLEDGE_DB", None)
    port, process = available_port(), None
    base_url = f"http://127.0.0.1:{port}"
    output_dir.mkdir(parents=True, exist_ok=True)
    try:
        process = start_app(database, port, environment)
        health = json_request(base_url, "/api/health")
        if not health.get("model_configured"):
            raise RuntimeError("The running app does not report a configured model provider")
        page, _ = request(base_url, "/")
        if b"source-mindmap.js" not in page:
            raise RuntimeError("The source mind-map interface is not present in the running app")

        files = [{"filename": filename,
                  "content_base64": base64.b64encode((EXAMPLES / filename).read_bytes()).decode("ascii")}
                 for filename in SOURCE_FILES]
        imported = json_request(base_url, "/api/documents/import", "POST", {"files": files})
        by_title = {item["title"]: item["id"] for item in imported.get("imported", [])}
        if len(by_title) != len(SOURCE_FILES):
            raise RuntimeError("The openly licensed example sources were not imported")

        selected = [by_title[name] for name in SOURCE_FILES]
        data = json_request(base_url, "/api/source-mindmaps", "POST", {
            "title": "Understanding garden moisture", "document_ids": selected,
        })
        map_id = data["id"]
        passages = verify_passages(base_url, data)

        generated = [item for item in data["nodes"] if item["origin"] == "generated"]
        if not 3 <= len(generated) <= 12:
            raise RuntimeError("The provider-generated topic hierarchy is not deliberately small")
        root = next((item for item in generated if item["parent_id"] is None), None)
        if root is None:
            raise RuntimeError("The generated topic map has no root node")

        renamed = edit(base_url, map_id, data, "rename_node", node_id=root["id"],
                       label="Garden moisture and observation")
        unsupported = edit(base_url, map_id, renamed, "add_node", parent_id=root["id"],
                            label="Follow-up question without source support")
        unsupported_node = next(item for item in unsupported["nodes"]
                                if item["origin"] == "user" and item["label"] == "Follow-up question without source support")
        scratch = edit(base_url, map_id, unsupported, "add_node", parent_id=unsupported_node["id"],
                       label="Temporary node for delete check")
        temp_node = next(item for item in scratch["nodes"]
                         if item["origin"] == "user" and item["label"] == "Temporary node for delete check")
        collapsed = edit(base_url, map_id, scratch, "toggle_node", node_id=root["id"], collapsed=True)
        reopened_branch = edit(base_url, map_id, collapsed, "toggle_node", node_id=root["id"], collapsed=False)
        view = edit(base_url, map_id, reopened_branch, "set_view", x=18, y=24, zoom=1.2)
        removed = edit(base_url, map_id, view, "delete_node", node_id=temp_node["id"])
        if any(item["id"] == temp_node["id"] for item in removed["nodes"]):
            raise RuntimeError("Deleting a node did not remove it from the edited map")

        siblings = {}
        generated_nodes = [item for item in removed["nodes"] if item["origin"] == "generated"]
        for item in generated_nodes:
            siblings.setdefault(item["parent_id"], []).append(item)
        sibling_group = next((items for items in siblings.values() if len(items) > 1), None)
        if sibling_group:
            reordered = sibling_group[-1]
            new_parent = reordered["parent_id"]
        else:
            parents = {item["id"]: item["parent_id"] for item in generated_nodes}

            def depth(item):
                result, parent_id = 0, item["parent_id"]
                while parent_id is not None:
                    result += 1
                    parent_id = parents[parent_id]
                return result

            reordered = max((item for item in generated_nodes if item["parent_id"] is not None), key=depth)
            new_parent = root["id"]
        removed = edit(base_url, map_id, removed, "move_node", node_id=reordered["id"],
                       parent_id=new_parent, position=0)
        reordered_id = reordered["id"]
        reordered_node = next(item for item in removed["nodes"] if item["id"] == reordered_id)
        if reordered_node["parent_id"] != new_parent or reordered_node["position"] != 0:
            raise RuntimeError("Reordering a topic did not update its parent and sibling position")

        stop_app(process)
        process = start_app(database, port, environment)
        reopened_map = json_request(base_url, f"/api/source-mindmaps/{map_id}")
        labels = {item["label"] for item in reopened_map["nodes"]}
        if "Garden moisture and observation" not in labels:
            raise RuntimeError("Renaming the generated node did not survive app restart")
        if "Follow-up question without source support" not in labels:
            raise RuntimeError("The user-added unsupported node did not survive app restart")
        saved_user_node = next(item for item in reopened_map["nodes"] if item["origin"] == "user")
        if saved_user_node["evidence"]:
            raise RuntimeError("The reopened unsupported node is presented with fabricated evidence")
        reopened_order = next(item for item in reopened_map["nodes"] if item["id"] == reordered_id)
        if reopened_order["parent_id"] != new_parent or reopened_order["position"] != 0:
            raise RuntimeError("The reordered topic did not survive app restart")
        if reopened_map["viewport"] != {"x": 18, "y": 24, "zoom": 1.2}:
            raise RuntimeError("The saved map view did not survive app restart")

        md_bytes, _ = request(base_url, f"/api/source-mindmaps/{map_id}/export.md")
        svg_bytes, content_type = request(base_url, f"/api/source-mindmaps/{map_id}/export.svg")
        markdown = md_bytes.decode("utf-8")
        svg = ET.fromstring(svg_bytes)
        if not markdown.startswith("# Garden moisture and observation"):
            raise RuntimeError("The Markdown export does not contain the renamed topic title")
        if "Garden moisture and observation" not in markdown:
            raise RuntimeError("The Markdown export does not contain the edited topic label")
        if "Follow-up question without source support" not in markdown or "unsupported" not in markdown.lower():
            raise RuntimeError("The Markdown export does not label the unsupported user node")
        if not any(item["citation_id"] in markdown and item["source_url"] in markdown for item in passages):
            raise RuntimeError("The Markdown export is missing citation identifiers or source links")
        if not any(item["quote"] in markdown for item in passages):
            raise RuntimeError("The Markdown export is missing its supporting excerpt")
        if not svg.tag.endswith("svg") or "svg" not in content_type:
            raise RuntimeError("The SVG export is not a valid SVG document")
        svg_text = ET.tostring(svg, encoding="unicode")
        if "Follow-up question without source support" not in svg_text or "unsupported" not in svg_text.lower():
            raise RuntimeError("The SVG export does not distinguish the unsupported user node")
        svg_titles = [child.text or "" for element in svg.iter() for child in element
                      if child.tag.endswith("title")]
        if not any(item["quote"] in title for item in passages for title in svg_titles):
            raise RuntimeError("The SVG export is missing supporting excerpt details")
        svg_links = [item.get("href") for item in svg.iter() if item.tag.endswith("a")]
        if not any(item["source_url"] in svg_links for item in passages):
            raise RuntimeError("The SVG export is missing a clickable citation passage link")

        (output_dir / "map.md").write_text(markdown, encoding="utf-8")
        (output_dir / "map.svg").write_bytes(svg_bytes)
        if open_browser:
            import webbrowser

            url = base_url + passages[0]["source_url"]
            if not webbrowser.open_new_tab(url):
                print(f"Open the cited passage at {url} to inspect the edited map {map_id}.")
            else:
                print(f"Opened a cited passage. Inspect saved map {map_id} in the Navigator browser.")
            try:
                input("Press Enter to stop the isolated app after browsing. ")
            except EOFError:
                pass
        print(f"Provider-backed source mind map passed with {len(generated)} generated topics and {len(passages)} exact passages.")
        print(f"Provider model: {model_name}")
        print(f"Edited map {map_id} survived restart. SVG and Markdown exports: {output_dir}")
    finally:
        if process is not None:
            stop_app(process)
        shutil.rmtree(run_dir, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-browser", action="store_true", help="skip opening the default browser")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "artifacts" / "source-mindmap",
                        help="directory for the SVG and Markdown exports")
    args = parser.parse_args()
    try:
        run(args.output_dir.resolve(), open_browser=not args.no_browser)
    except (OSError, RuntimeError, ValueError, KeyError, IndexError) as error:
        print(f"Source mind-map smoke failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
