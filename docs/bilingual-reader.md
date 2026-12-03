# Bilingual reading quickstart

Set `MODEL_BASE_URL`, `MODEL_NAME`, and any required `MODEL_API_KEY` for an OpenAI-compatible chat-completions service, then start Knowledge Navigator as usual. The bilingual reader sends source paragraphs to that configured model and reports provider failures directly.

1. Import [the sample article](../examples/bilingual_reader/attention-and-the-shape-of-a-day.md) from the knowledge-library sidebar.
2. Choose **双语阅读** on its source row, then select a target language and translate the article. Original and translated paragraphs retain matching paragraph identifiers and scroll together.
3. Select a paragraph to translate only that passage. Edit its translated text and save the correction. The source paragraph stays read-only.
4. Use **Export bilingual Markdown** to download a reading copy with paragraph identifiers and a link back to the saved source.

Run the provider-backed smoke workflow with the same model environment configured:

```bash
python scripts/smoke-bilingual-reader.py
```

The script starts the actual app with an isolated SQLite database inside the repository, imports the sample, calls the configured provider, saves a translation correction, restarts the app, and checks the reopened data and Markdown export. It opens the source in the default browser when available. Use `--no-browser` to run the checks without opening a tab.
