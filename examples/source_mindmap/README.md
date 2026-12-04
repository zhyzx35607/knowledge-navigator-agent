# Explore sources as a topic map

Both Markdown articles in this folder are original educational examples dedicated to the public domain under [CC0 1.0 Universal](https://creativecommons.org/publicdomain/zero/1.0/). They cover soil moisture, surface cover, and keeping garden observations.

Use the app's configured OpenAI-compatible provider. The smoke reads `MODEL_BASE_URL` / `MODEL_API_KEY` or `OPENAI_BASE_URL` / `OPENAI_API_KEY`. If neither `MODEL_NAME` nor `OPENAI_MODEL` is set, it discovers a chat model from the provider's `/models` endpoint. The base URL includes `/v1` when the provider requires it. Python commands read the process environment. Set a model name as well when starting the app manually.

```bash
python scripts/smoke-source-mindmap.py --no-browser
```

The walkthrough starts an isolated app, imports both articles, makes a real provider request, follows a generated node's passage link, edits the map, restarts the app, and checks the reopened map and both exports. Exported files are saved to `artifacts/source-mindmap/map.svg` and `artifacts/source-mindmap/map.md`. Pass `--output-dir` to choose a different destination.

For an interactive walkthrough, start the app with the same provider settings.

```bash
KNOWLEDGE_DB=.tmp/source-mindmap-demo.sqlite3 python -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
```

1. Open the app at `http://127.0.0.1:8792` and import `soil-and-water.md` and `garden-observation.md` from this folder.
2. Select both saved sources in the library and open **来源主题图**. Enter a topic such as “Understanding garden moisture” and generate the map.
3. Select a generated node to read its supporting excerpts. Open an excerpt's source passage to inspect the exact text and location.
4. Expand and collapse branches, pan and zoom, rename a node, change sibling order, and add a child node. The added node is labeled as unsupported by source excerpts.
5. Close and reopen the saved map, then restart the app with the same database. Check that the manual edits and branch state persist.
6. Download the SVG and Markdown exports. The outline retains the hierarchy and passage citations. The SVG includes the edited labels and source links.

The hierarchy represents suggested topic organization. Its branches carry that status in the app and exports. Supporting excerpts remain available for checking each generated label against the selected sources.
