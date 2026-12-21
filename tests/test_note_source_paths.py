import base64
import hashlib
import sqlite3
from io import BytesIO
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo

import pytest
from fastapi.testclient import TestClient

from navigator.importing import ImportFile, decode_files, validate_source_path
from navigator.main import create_app
from navigator.store import Store


def encoded(filename, body=b"# Note\n\n[Next](other.md)", source_path=None):
    return ImportFile(filename=filename, content_base64=base64.b64encode(body).decode(),
                      source_path=source_path)


def archive_bytes(members):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for filename, body in members:
            member = ZipInfo(filename)
            member.filename = filename
            archive.writestr(member, body)
    return buffer.getvalue()


def test_directory_and_plain_import_preserve_relative_paths_and_markdown():
    body = "# 知识笔记\n\n[下一篇](../参考/other.md#标题)\n\n![[附件.png]]".encode()
    decoded = decode_files([
        encoded("note.md", body, "知识库/专题/note.md"), encoded("other.md")])
    assert decoded[0] == {"filename": "note.md", "body": body.decode(),
                          "source_path": "知识库/专题/note.md"}
    assert decoded[1]["source_path"] == "other.md"


def test_nested_zip_retains_paths_without_rewriting_content():
    body = "# Note\n\n[Other](../other.md)"
    payload = archive_bytes([("notes/nested/note.md", body), ("notes/other.md", "Other")])
    decoded = decode_files([encoded("notes.zip", payload)])
    assert [item["source_path"] for item in decoded] == ["notes/nested/note.md", "notes/other.md"]
    assert decoded[0]["filename"] == "note.md" and decoded[0]["body"] == body
    nested = decode_files([encoded("notes.zip", payload, "知识库/archives/notes.zip")])
    assert nested[0]["source_path"] == "知识库/archives/notes/nested/note.md"


@pytest.mark.parametrize("source_path", [
    "", "/note.md", "../note.md", "notes/../note.md", "./note.md", "notes//note.md",
    "notes/", "C:/note.md", "notes\\note.md", "notes/note\x00.md", "notes/\x7fnote.md",
    "n" * 1025, 123,
])
def test_source_paths_reject_absolute_traversal_and_control_characters(source_path):
    with pytest.raises(ValueError):
        validate_source_path(source_path)


def test_source_paths_allow_relative_unicode_spaces_and_link_punctuation():
    source_path = "知识库/笔记 文件/100% #1.md"
    assert validate_source_path(source_path) == source_path
    assert validate_source_path(None) is None


@pytest.mark.parametrize("member_path", [
    "../note.md", "/note.md", "notes/../note.md", "notes//note.md", "notes\\note.md",
    "C:/note.md", "notes/\x7fnote.md", "n" * 1020 + "/note.md",
])
def test_zip_paths_reject_unsafe_members(member_path):
    with pytest.raises(ValueError):
        decode_files([encoded("notes.zip", archive_bytes([(member_path, "content")]))])


def test_zip_paths_reject_backslashes_after_windows_normalization():
    payload = archive_bytes([("notes\\note.md", "content")])
    with patch("zipfile.os.sep", "\\"):
        with pytest.raises(ValueError):
            decode_files([encoded("notes.zip", payload)])


def test_upload_rejects_mismatched_source_filename():
    with pytest.raises(ValueError, match="文件名不一致"):
        decode_files([encoded("note.md", source_path="notes/other.md")])


def test_source_paths_survive_restart_edits_and_explicit_clear(tmp_path):
    path = tmp_path / "paths.db"
    store = Store(path)
    store.initialize()
    imported = store.import_documents(decode_files([
        encoded("note.md", source_path="知识库/专题/note.md")]))[0]
    document_id = imported["id"]
    assert imported["source_path"] == "知识库/专题/note.md"
    edited = store.put(document_id, "Renamed", "Updated body", [], expected_version=1)
    assert edited["source_path"] == "知识库/专题/note.md"
    reopened = Store(path)
    reopened.initialize()
    assert reopened.get(document_id) == edited
    assert next(item for item in reopened.documents() if item["id"] == document_id) == edited
    cleared = reopened.put(document_id, "Renamed", "Updated body", [], source_path=None)
    assert cleared["source_path"] is None
    created = reopened.put("manual", "Manual", "Manual body", [], source_path="notes/manual.md")
    assert created["source_path"] == "notes/manual.md"
    assert reopened.put("legacy", "Legacy", "No path", [])["source_path"] is None


def test_duplicate_source_paths_remain_explicit_metadata_not_document_identity(tmp_path):
    store = Store(tmp_path / "duplicates.db")
    store.initialize()
    first_collection = store.save_collection("First")["id"]
    second_collection = store.save_collection("Second")["id"]
    decoded = decode_files([encoded("note.md", source_path="notes/note.md")])
    first = store.import_documents(decoded, first_collection)[0]
    second = store.import_documents(decoded, second_collection)[0]
    duplicate = store.import_documents(decoded, first_collection)[0]
    assert len({first["id"], second["id"], duplicate["id"]}) == 3
    assert {item["source_path"] for item in (first, second, duplicate)} == {"notes/note.md"}


def test_invalid_source_path_rolls_back_import_batch_and_rejects_edits(tmp_path):
    store = Store(tmp_path / "atomic.db")
    store.initialize()
    before = store.documents()
    with pytest.raises(ValueError):
        store.import_documents([
            {"filename": "note.md", "body": "rollbacktoken", "source_path": "notes/note.md"},
            {"filename": "other.md", "body": "rollbacktoken", "source_path": "../other.md"}])
    assert store.documents() == before
    with pytest.raises(ValueError):
        store.put("bad", "Bad", "Invalid", [], source_path="/absolute.md")
    assert store.get("bad") is None


def test_legacy_schema_migration_keeps_no_path_documents_and_is_idempotent(tmp_path):
    path = tmp_path / "legacy.db"
    body = "# Legacy\n\n[Another](another.md)"
    with sqlite3.connect(path) as connection:
        connection.executescript("""CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT);
            INSERT INTO metadata VALUES ('seeded','1');
            CREATE TABLE documents(id TEXT PRIMARY KEY,title TEXT NOT NULL,body TEXT NOT NULL,
                entry_ids TEXT NOT NULL,version INTEGER NOT NULL,digest TEXT NOT NULL,updated_at TEXT NOT NULL);""")
        connection.execute("INSERT INTO documents VALUES (?,?,?,?,?,?,?)", (
            "legacy", "Legacy", body, "[]", 7, hashlib.sha256(body.encode()).hexdigest(), "2026-01-01"))
    store = Store(path)
    store.initialize()
    first = store.get("legacy")
    assert first["source_path"] is None and first["body"] == body and first["version"] == 7
    store.initialize()
    assert store.get("legacy") == first


def test_import_api_exposes_paths_and_bad_paths_are_atomic(tmp_path):
    with TestClient(create_app(tmp_path / "api.db")) as client:
        imported_file = encoded("note.md", source_path="知识库/专题/note.md").model_dump()
        response = client.post("/api/documents/import", json={"files": [imported_file]})
        assert response.status_code == 201
        imported = response.json()["imported"][0]
        assert imported["source_path"] == "知识库/专题/note.md"
        documents = client.get("/api/documents").json()
        saved = next(item for item in documents if item["id"] == imported["id"])
        assert saved["source_path"] == imported["source_path"]
        invalid = {**imported_file, "source_path": "../note.md"}
        response = client.post("/api/documents/import", json={"files": [imported_file, invalid]})
        assert response.status_code == 422
        assert client.get("/api/documents").json() == documents
