# Build and maintain a source glossary

The glossary turns unfamiliar words, abbreviations, and project language in selected documents into editable entries. Definitions are grounded in the selected text and carry source passages so you can check them. If the same abbreviation means different things in two projects, keep the meanings as separate senses and review each citation before exporting.

## Manual entry, with no model account

1. Start Knowledge Navigator and import or open the documents you want to annotate. Select **术语表** (Glossary) in the top navigation.
2. Choose **手工新建** (Create manually), enter a title, and select one or more source documents for this glossary. Select **创建空术语表** (Create empty glossary).
3. Choose **＋ 新增术语** (Add term). Enter the term, definition, abbreviations, and aliases. Select one or more supporting passages from the glossary's associated documents, then choose **保存术语** (Save term).
4. Add a separate entry when another source uses the same term differently. Keep each sense linked to its own document and passage instead of combining project-specific meanings into one definition.
5. Use the glossary search to find a term by its name, abbreviation, or alias. The alphabetic list is useful for browsing entries. Edit a definition or source reference and save.
6. Reopen the glossary to check that your correction remains, then export Markdown or CSV with source references. Markdown includes the supporting passage text; CSV includes the source, version, passage offsets, and source URL.

The manual path uses the local application and SQLite database only. You do not need to configure a chat model or provide an API key.

## Generate from the example documents

The two files in [`examples/source_glossary/`](../examples/source_glossary/) are original sample sources. They use **DQI** for different things: *Data Quality Index* in the wetland monitoring notes and *Digitization Queue Item* in the archive migration notes. The examples also introduce aliases such as *quality score* and *scan packet*.

Configure an OpenAI-compatible chat-completions provider in the shell that will start the application. For example, after starting a local Ollama service and downloading a chat model, use its OpenAI-compatible endpoint. A local service can leave the API key empty; a remote service may require one. The application below uses port `8792`; port `11434` is the local model service.

```bash
export MODEL_BASE_URL=http://127.0.0.1:11434/v1
export MODEL_NAME=your-chat-model
export MODEL_API_KEY=
python -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
```

For a remote provider, set `MODEL_API_KEY` to the key required by that provider. The app also accepts `OPENAI_BASE_URL`, `OPENAI_MODEL`, and `OPENAI_API_KEY` as aliases. Set credentials in the process environment and do not put real keys in example files or source documents. Restart the app after changing provider settings. The application reads the process environment directly; it does not automatically load `.env`.

Open <http://127.0.0.1:8792>, import `wetland-monitoring.md` and `digital-archive-operations.md`, and check both in the left-hand source selection. Choose **从已选资料构建术语表** (Build glossary from selected sources), give the glossary a name, and start generation. Generation uses the configured model and selected documents. It does not need unrelated documents from the library.

Review the returned entries before relying on them. In particular, keep the two DQI meanings attached to their own sources. Open each evidence link to read the supporting passage, edit any generated wording that is too broad, and add or correct aliases. Save the glossary, search for **quality score** and **scan packet** to verify alias lookup, and reopen it from **术语表** to confirm it persisted. Markdown exports include evidence text; Markdown and CSV both retain source references.

If no model is configured, use **新增术语** to create the same entries by hand; browsing, editing, evidence links, persistence, and export are available without provider access.
