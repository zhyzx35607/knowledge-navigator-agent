import io
import json
import re
import zipfile

from navigator.offline_reading_pack import build_offline_reading_pack
from scripts.smoke_offline_reading_pack import run_smoke


def test_source_url_requires_explicit_markdown_label():
    documents = [
        {"body": "[原文](https://example.org/article)\n\n[查看照片](https://example.org/photo.jpg)\n\nraw <img src=\"https://tracker.example/pixel\">"},
        {"body": "```markdown\n[原文](https://example.org/code)\n```\n\n[查看照片](https://example.org/photo.jpg)\n\n![损坏图片](http://[bad)"},
    ]
    with zipfile.ZipFile(io.BytesIO(build_offline_reading_pack(documents))) as archive:
        page = archive.read("index.html").decode("utf-8")
    data = re.search(r'<script id="offline-pack-data" type="application/json">(.*?)</script>',
                     page, flags=re.DOTALL)
    assert data is not None
    packaged_documents = json.loads(data.group(1))["documents"]
    assert packaged_documents[0]["source_url"] == "https://example.org/article"
    assert packaged_documents[1]["source_url"] == ""
    assert 'href="https://example.org/photo.jpg"' in packaged_documents[0]["body_html"]
    assert '&lt;img src=&quot;https://tracker.example/pixel&quot;&gt;' in packaged_documents[0]["body_html"]
    assert '<img src="https://tracker.example/pixel">' not in packaged_documents[0]["body_html"]


def test_import_download_and_unpack_saved_resources(tmp_path):
    result = run_smoke(tmp_path / "offline.db")
    assert len(result["document_ids"]) == 2
    assert result["archive_bytes"] > 0
