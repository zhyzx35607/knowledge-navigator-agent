"""SQLite storage and deterministic Chinese/English FTS5 retrieval (MIT)."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from .chunking import code_blocks, hierarchy
from .graph_index import index_chunk, ranking
from .verification import verify_citation

UNCHANGED = object()


def terms(text: str) -> list[str]:
    result = []
    for run in re.findall(r"[\u3400-\u9fff]+|[a-zA-Z0-9_]+", text.lower()):
        if re.fullmatch(r"[\u3400-\u9fff]+", run):
            result.extend(run[i:i + 2] for i in range(max(1, len(run) - 1)))
        else:
            result.append(run)
    return list(dict.fromkeys(result))


def chunks(body: str) -> list[str]:
    return [part[i:i + 500] for part in re.split(r"\n\s*\n", body.strip())
            if part.strip() for i in range(0, len(part), 500)]


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    @contextmanager
    def connection(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def initialize(self):
        with self.connection() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS entries (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, path TEXT NOT NULL UNIQUE,
                    description TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, body TEXT NOT NULL,
                    entry_ids TEXT NOT NULL, version INTEGER NOT NULL, imported_at TEXT,
                    digest TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents(id)
                    ON DELETE CASCADE, quote TEXT NOT NULL);
                CREATE VIRTUAL TABLE IF NOT EXISTS search_index USING fts5(
                    chunk_id UNINDEXED, document_id UNINDEXED, tokens);
                CREATE TABLE IF NOT EXISTS collections (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS research_records (
                    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, query TEXT NOT NULL,
                    mode TEXT NOT NULL, status TEXT NOT NULL, snapshot TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS topic_packs (
                    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE,
                    created_at TEXT NOT NULL, snapshot TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS embedding_vectors (
                    cache_key TEXT PRIMARY KEY,
                    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
                    vector TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS reading_progress (
                    document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
                    current_paragraph_id TEXT,
                    read_paragraph_ids TEXT NOT NULL DEFAULT '[]',
                    updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS source_favorites (
                    document_id TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL);
            """)
            columns = {row[1] for row in conn.execute("PRAGMA table_info(documents)")}
            if "collection_id" not in columns:
                conn.execute("ALTER TABLE documents ADD COLUMN collection_id TEXT REFERENCES collections(id) ON DELETE SET NULL")
            if "imported_at" not in columns:
                conn.execute("ALTER TABLE documents ADD COLUMN imported_at TEXT")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS document_versions (
                    document_id TEXT, version INTEGER, title TEXT, body TEXT, digest TEXT,
                    updated_at TEXT, PRIMARY KEY(document_id,version));
                CREATE TABLE IF NOT EXISTS chunk_spans (
                    chunk_id TEXT PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
                    parent_start INTEGER, parent_end INTEGER, start INTEGER, end INTEGER);
                CREATE TABLE IF NOT EXISTS graph_mentions (
                    chunk_id TEXT REFERENCES chunks(id) ON DELETE CASCADE,
                    document_id TEXT, entity TEXT, PRIMARY KEY(chunk_id,entity));
                CREATE TABLE IF NOT EXISTS graph_edges (
                    chunk_id TEXT REFERENCES chunks(id) ON DELETE CASCADE,
                    document_id TEXT, source TEXT, target TEXT, PRIMARY KEY(chunk_id,source,target));
                CREATE INDEX IF NOT EXISTS graph_mentions_scope ON graph_mentions(document_id);
                CREATE INDEX IF NOT EXISTS graph_edges_scope ON graph_edges(document_id);
            """)
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM metadata WHERE key='schema_version' AND value='4'").fetchone():
                conn.execute("""INSERT OR IGNORE INTO document_versions
                    SELECT id,version,title,body,digest,updated_at FROM documents""")
                for document in conn.execute("SELECT id,title,body,version FROM documents").fetchall():
                    self._index(conn, *document)
                conn.execute("INSERT OR REPLACE INTO metadata VALUES ('schema_version','4')")
            conn.execute("""UPDATE documents SET imported_at=(
                SELECT updated_at FROM document_versions
                WHERE document_versions.document_id=documents.id AND version=1)
                WHERE imported_at IS NULL AND EXISTS (
                    SELECT 1 FROM document_versions
                    WHERE document_versions.document_id=documents.id AND version=1)""")
            # Seed once, even when the user subsequently deletes every document.
            if not conn.execute("SELECT 1 FROM metadata WHERE key='seeded'").fetchone():
                demo = json.loads(Path(__file__).with_name("demo.json").read_text("utf-8"))
                for entry in demo["entries"]:
                    conn.execute("INSERT INTO entries VALUES (:id,:title,:path,:description)", entry)
                for document in demo["documents"]:
                    self._put(conn, **document)
                conn.execute("INSERT INTO metadata VALUES ('seeded','1')")

    def entries(self) -> list[dict]:
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("SELECT * FROM entries ORDER BY id")]

    def documents(self) -> list[dict]:
        with self.connection() as conn:
            return [self._document(row) for row in conn.execute("SELECT * FROM documents ORDER BY title")]

    @staticmethod
    def _document(row):
        return {**dict(row), "entry_ids": json.loads(row["entry_ids"])}

    def get(self, document_id: str):
        with self.connection() as conn:
            row = conn.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
            return self._document(row) if row else None

    def favorites(self):
        with self.connection() as conn:
            rows = conn.execute("""SELECT f.document_id,d.title,f.created_at
                FROM source_favorites f JOIN documents d ON d.id=f.document_id
                ORDER BY f.created_at DESC,d.title COLLATE NOCASE""").fetchall()
        return [{**dict(row), "source_url": f"/?document_id={quote(row['document_id'], safe='')}&read=1"}
                for row in rows]

    def favorite(self, document_id: str):
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM documents WHERE id=?", (document_id,)).fetchone():
                return None
            conn.execute("INSERT OR IGNORE INTO source_favorites VALUES (?,?)",
                         (document_id, datetime.now(timezone.utc).isoformat()))
            row = conn.execute("""SELECT f.document_id,d.title,f.created_at
                FROM source_favorites f JOIN documents d ON d.id=f.document_id
                WHERE f.document_id=?""", (document_id,)).fetchone()
        return {**dict(row), "source_url": f"/?document_id={quote(document_id, safe='')}&read=1"}

    def unfavorite(self, document_id: str) -> bool:
        with self.connection() as conn:
            return conn.execute("DELETE FROM source_favorites WHERE document_id=?",
                                (document_id,)).rowcount > 0

    def reading_progress(self, document_id: str, paragraph_ids: list[str]):
        with self.connection() as conn:
            if not conn.execute("SELECT 1 FROM documents WHERE id=?", (document_id,)).fetchone():
                return None
            row = conn.execute("""SELECT current_paragraph_id,read_paragraph_ids,updated_at
                FROM reading_progress WHERE document_id=?""", (document_id,)).fetchone()
        return self._reading_progress_result(document_id, paragraph_ids, row)

    def reading_progresses(self, paragraph_ids_by_document: dict[str, list[str]]):
        with self.connection() as conn:
            rows = {
                row["document_id"]: row
                for row in conn.execute("""SELECT document_id,current_paragraph_id,
                    read_paragraph_ids,updated_at FROM reading_progress""")
            }
        return [
            self._reading_progress_result(document_id, paragraph_ids, rows.get(document_id))
            for document_id, paragraph_ids in paragraph_ids_by_document.items()
        ]

    @staticmethod
    def _reading_progress_result(document_id, paragraph_ids, row):
        known_ids = set(paragraph_ids)
        current = row["current_paragraph_id"] if row else None
        read_ids = json.loads(row["read_paragraph_ids"]) if row else []
        read_set = set(read_ids) & known_ids
        return {
            "document_id": document_id,
            "current_paragraph_id": current if current in known_ids else None,
            "read_paragraph_ids": [item for item in paragraph_ids if item in read_set],
            "paragraph_count": len(paragraph_ids),
            "progress_percent": round(len(read_set) * 100 / len(paragraph_ids)) if paragraph_ids else 0,
            "updated_at": row["updated_at"] if row else None,
        }

    def save_reading_progress(self, document_id: str, paragraph_ids: list[str], changes: dict):
        known_ids = set(paragraph_ids)
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if not conn.execute("SELECT 1 FROM documents WHERE id=?", (document_id,)).fetchone():
                return None
            row = conn.execute("""SELECT current_paragraph_id,read_paragraph_ids
                FROM reading_progress WHERE document_id=?""", (document_id,)).fetchone()
            current = row["current_paragraph_id"] if row else None
            read_ids = json.loads(row["read_paragraph_ids"]) if row else []
            if "current_paragraph_id" in changes:
                current = changes["current_paragraph_id"]
            if "read_paragraph_ids" in changes:
                read_ids = changes["read_paragraph_ids"]
            current = current if current in known_ids else None
            read_set = set(read_ids) & known_ids
            read_ids = [item for item in paragraph_ids if item in read_set]
            updated_at = datetime.now(timezone.utc).isoformat()
            conn.execute("""INSERT INTO reading_progress
                (document_id,current_paragraph_id,read_paragraph_ids,updated_at)
                VALUES (?,?,?,?) ON CONFLICT(document_id) DO UPDATE SET
                current_paragraph_id=excluded.current_paragraph_id,
                read_paragraph_ids=excluded.read_paragraph_ids,
                updated_at=excluded.updated_at""", (
                document_id, current, json.dumps(read_ids), updated_at))
        return self.reading_progress(document_id, paragraph_ids)

    def put(self, id: str, title: str, body: str, entry_ids: list[str], expected_version=None,
            collection_id=UNCHANGED):
        with self.connection() as conn:
            # Lock before checking the version so another writer cannot pass
            # the same optimistic-lock check before this update commits.
            conn.execute("BEGIN IMMEDIATE")
            old = conn.execute("SELECT version FROM documents WHERE id=?", (id,)).fetchone()
            actual = old["version"] if old else 0
            if expected_version is not None and expected_version != actual:
                raise ValueError("文档版本已变化，请刷新后再保存")
            known = {row[0] for row in conn.execute("SELECT id FROM entries")}
            if not set(entry_ids) <= known:
                raise PermissionError("文档绑定了白名单外的入口")
            if collection_id is not UNCHANGED:
                self._check_collection(conn, collection_id)
            self._put(conn, id, title, body, entry_ids)
            if collection_id is not UNCHANGED:
                conn.execute("UPDATE documents SET collection_id=? WHERE id=?", (collection_id, id))
            return self._document(conn.execute("SELECT * FROM documents WHERE id=?", (id,)).fetchone())

    def _put(self, conn, id, title, body, entry_ids):
        old = conn.execute("SELECT version FROM documents WHERE id=?", (id,)).fetchone()
        version = (old[0] if old else conn.execute(
            "SELECT COALESCE(MAX(version),0) FROM document_versions WHERE document_id=?", (id,)).fetchone()[0]) + 1
        digest = hashlib.sha256(body.encode()).hexdigest()
        now = datetime.now(timezone.utc).isoformat()
        conn.execute("""INSERT INTO documents (id,title,body,entry_ids,version,imported_at,digest,updated_at)
            VALUES (?,?,?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET title=excluded.title,body=excluded.body,
            entry_ids=excluded.entry_ids,version=excluded.version,digest=excluded.digest,
            updated_at=excluded.updated_at""", (id, title, body, json.dumps(sorted(set(entry_ids))),
            version, now, digest, now))
        conn.execute("""INSERT OR REPLACE INTO document_versions
            SELECT id,version,title,body,digest,updated_at FROM documents WHERE id=?""", (id,))
        self._index(conn, id, title, body, version)

    @staticmethod
    def _index(conn, document_id, title, body, version):
        conn.execute("DELETE FROM search_index WHERE document_id=?", (document_id,))
        conn.execute("DELETE FROM chunks WHERE document_id=?", (document_id,))
        blocks = code_blocks(body)
        block_starts = [start for start, _ in blocks]
        block_ends = [end for _, end in blocks]
        for number, (parent_start, parent_end, start, end) in enumerate(hierarchy(body)):
            quote = body[start:end]
            chunk_id = f"{document_id}:v{version}:{number}"
            conn.execute("INSERT INTO chunks VALUES (?,?,?)", (chunk_id, document_id, quote))
            conn.execute("INSERT INTO chunk_spans VALUES (?,?,?,?,?)",
                         (chunk_id, parent_start, parent_end, start, end))
            conn.execute("INSERT INTO search_index VALUES (?,?,?)",
                         (chunk_id, document_id, " ".join(terms((title + " " if number == 0 else "") + quote))))
            heading = body[parent_start:parent_end].split("\n", 1)[0]
            overlapping = blocks[bisect_right(block_ends, start):bisect_left(block_starts, end)]
            code_ranges = [(max(left, start) - start, min(right, end) - start) for left, right in overlapping]
            index_chunk(conn, chunk_id, document_id, quote,
                        heading if heading.lstrip().startswith("#") else "", title, code_ranges)

    def versions(self, document_id):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("""SELECT version,title,digest,updated_at
                FROM document_versions WHERE document_id=? ORDER BY version DESC""", (document_id,))]

    def get_version(self, document_id, version):
        with self.connection() as conn:
            row = conn.execute("""SELECT document_id,title,body,digest,version,updated_at
                FROM document_versions WHERE document_id=? AND version=?""",
                (document_id, version)).fetchone()
            return dict(row) if row else None

    def version_diff(self, document_id, before, after):
        from difflib import unified_diff

        with self.connection() as conn:
            versions = dict(conn.execute("""SELECT version,body FROM document_versions
                WHERE document_id=? AND version IN (?,?)""", (document_id, before, after)).fetchall())
        if before not in versions or after not in versions:
            return None
        return list(unified_diff(versions[before].splitlines(), versions[after].splitlines(),
                                 fromfile=f"v{before}", tofile=f"v{after}", lineterm=""))

    def graph_chunks(self, query, scope, limit=30):
        with self.connection() as conn:
            ids = ranking(conn, query, scope, limit)
        return self.read_chunks(ids, scope)

    def plan_graph_query(self, intent):
        from .query_planner import plan_query

        with self.connection() as conn:
            return plan_query(conn, intent)

    def delete(self, document_id: str) -> bool:
        with self.connection() as conn:
            conn.execute("DELETE FROM search_index WHERE document_id=?", (document_id,))
            return conn.execute("DELETE FROM documents WHERE id=?", (document_id,)).rowcount > 0

    def retrieve(self, query: str, scope: list[str], limit: int = 6) -> list[dict]:
        tokens = terms(query)[:60]
        if not tokens or not scope:
            return []
        match = " OR ".join('"' + token.replace('"', '""') + '"' for token in tokens)
        placeholders = ",".join("?" for _ in scope)
        with self.connection() as conn:
            rows = conn.execute(f"""SELECT c.id AS citation_id,c.document_id,c.quote,
                d.title,d.version,d.digest,d.entry_ids,s.start,s.end,s.parent_start,s.parent_end,
                substr(d.body,s.parent_start+1,s.parent_end-s.parent_start) AS parent_quote,bm25(search_index) AS rank
                FROM search_index JOIN chunks c ON c.id=search_index.chunk_id
                JOIN documents d ON d.id=c.document_id JOIN chunk_spans s ON s.chunk_id=c.id
                WHERE search_index MATCH ? AND c.document_id IN ({placeholders})
                ORDER BY rank,c.id LIMIT ?""", [match, *scope, limit]).fetchall()
            return [{**dict(row), "entry_ids": json.loads(row["entry_ids"])} for row in rows]

    def read_chunks(self, chunk_ids: list[str], scope: list[str]) -> list[dict]:
        """Read current full chunks, filtering again by the original request scope."""
        if not chunk_ids or not scope:
            return []
        ids_sql = ",".join("?" for _ in chunk_ids)
        scope_sql = ",".join("?" for _ in scope)
        with self.connection() as conn:
            rows = conn.execute(f"""SELECT c.id AS citation_id,c.document_id,c.quote,
                d.title,d.version,d.digest,d.entry_ids,s.start,s.end,s.parent_start,s.parent_end,
                substr(d.body,s.parent_start+1,s.parent_end-s.parent_start) AS parent_quote
                FROM chunks c JOIN documents d ON d.id=c.document_id JOIN chunk_spans s ON s.chunk_id=c.id
                WHERE c.id IN ({ids_sql}) AND c.document_id IN ({scope_sql})""",
                [*chunk_ids, *scope]).fetchall()
            found = {row["citation_id"]: {**dict(row), "entry_ids": json.loads(row["entry_ids"])} for row in rows}
            return [found[chunk_id] for chunk_id in chunk_ids if chunk_id in found]

    @staticmethod
    def _check_collection(conn, collection_id):
        if collection_id is not None and not conn.execute(
                "SELECT 1 FROM collections WHERE id=?", (collection_id,)).fetchone():
            raise ValueError("知识集合不存在，请刷新后重试")

    def collections(self):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("""SELECT c.*,COUNT(d.id) AS document_count
                FROM collections c LEFT JOIN documents d ON d.collection_id=c.id
                GROUP BY c.id ORDER BY c.name,c.id""")]

    def save_collection(self, name, collection_id=None):
        creating = collection_id is None
        collection_id = collection_id or uuid.uuid4().hex
        with self.connection() as conn:
            try:
                if creating:
                    conn.execute("INSERT INTO collections VALUES (?,?,?)", (collection_id, name, datetime.now(timezone.utc).isoformat()))
                elif not conn.execute("UPDATE collections SET name=? WHERE id=?", (name, collection_id)).rowcount:
                    raise LookupError("集合不存在")
            except sqlite3.IntegrityError as exc:
                raise ValueError("已存在同名集合") from exc
            row = conn.execute("SELECT * FROM collections WHERE id=?", (collection_id,)).fetchone()
            count = conn.execute("SELECT COUNT(*) FROM documents WHERE collection_id=?", (collection_id,)).fetchone()[0]
            return {**dict(row), "document_count": count}

    def delete_collection(self, collection_id):
        with self.connection() as conn:
            return conn.execute("DELETE FROM collections WHERE id=?", (collection_id,)).rowcount > 0

    def import_documents(self, items, collection_id=None, entry_ids=()):
        imported = []
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            self._check_collection(conn, collection_id)
            known = {row[0] for row in conn.execute("SELECT id FROM entries")}
            if not set(entry_ids) <= known:
                raise PermissionError("文档绑定了白名单外的入口")
            for item in items:
                document_id = uuid.uuid4().hex
                self._put(conn, document_id, item["filename"], item["body"], list(entry_ids))
                conn.execute("UPDATE documents SET collection_id=? WHERE id=?", (collection_id, document_id))
                imported.append({"id": document_id, "title": item["filename"]})
        return imported

    def save_research(self, result):
        """Only the server search flow calls this with a completed result or safe failure."""
        record_id, created_at = uuid.uuid4().hex, datetime.now(timezone.utc).isoformat()
        snapshot = {key: result[key] for key in (
            "query", "mode", "status", "answer", "scope_document_ids", "scope_collection_ids",
            "scope_entry_ids", "citations", "entries", "trace", "model_called", "model_calls", "code", "message",
            "retrieval", "parent_research_id", "continuation_context", "conflicts", "research_depth")
            if key in result}
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            parent = snapshot.get("parent_research_id")
            if parent is not None and not conn.execute(
                    "SELECT 1 FROM research_records WHERE id=?", (parent,)).fetchone():
                raise LookupError("父研究记录已删除")
            conn.execute("INSERT INTO research_records VALUES (?,?,?,?,?,?)", (
                record_id, created_at, result["query"], result["mode"], result["status"],
                json.dumps(snapshot, ensure_ascii=False)))
        return {"research_id": record_id, "recorded_at": created_at}

    def research_records(self):
        with self.connection() as conn:
            return [dict(row) for row in conn.execute("""SELECT id,created_at,query,mode,status,
                json_extract(snapshot,'$.parent_research_id') AS parent_research_id
                FROM research_records ORDER BY created_at DESC,id DESC""")]

    def research(self, record_id):
        with self.connection() as conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT * FROM research_records WHERE id=?", (record_id,)).fetchone()
            if not row:
                return None
            result = {**json.loads(row["snapshot"]), "research_id": row["id"], "recorded_at": row["created_at"]}
            return self._verify_snapshot(conn, result)

    @staticmethod
    def _verify_snapshot(conn, result):
        stale_count = 0
        for citation in result.get("citations", []):
            current = conn.execute("SELECT version,digest,body FROM documents WHERE id=?",
                                   (citation["document_id"],)).fetchone()
            citation.update(verify_citation(citation, current))
            stale_count += int(citation["stale"])
        result["stale_citation_count"] = stale_count
        result["evidence_status"] = ("stale" if stale_count else "current"
                                     if result.get("citations") else "none")
        result["checked_at"] = datetime.now(timezone.utc).isoformat()
        return result

    def research_depth(self, record_id):
        parents = {row["id"]: row["parent_research_id"] for row in self.research_records()}
        depth = 0
        while parents.get(record_id) is not None and depth < 4:
            depth += 1
            record_id = parents[record_id]
        return depth

    def research_tree(self, record_id):
        rows = self.research_records()
        parents = {row["id"]: row["parent_research_id"] for row in rows}
        if record_id not in parents:
            return None
        root = record_id
        while parents.get(parents[root], None) is not None or parents[root] in parents:
            root = parents[root]
        children = {}
        for row in reversed(rows):
            children.setdefault(row["parent_research_id"], []).append(row["id"])

        def build(node):
            record = self.research(node)
            if record is None:
                return None
            return {"record": record, "children": [child for key in children.get(node, [])
                                                  if (child := build(key)) is not None]}

        return build(root)

    def delete_research(self, record_id):
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("""SELECT 1 FROM research_records
                    WHERE json_extract(snapshot,'$.parent_research_id')=?""", (record_id,)).fetchone():
                raise ValueError("请先删除该节点的分支")
            return conn.execute("DELETE FROM research_records WHERE id=?", (record_id,)).rowcount > 0

    def create_topic_pack(self, name, research_id):
        if not isinstance(name, str) or not name.strip() or len(name.strip()) > 120:
            raise ValueError("主题包名称不能为空且不能超过120个字符")
        if not isinstance(research_id, str) or not research_id.strip():
            raise ValueError("研究记录标识不能为空")
        name = name.strip()
        pack_id, created_at = uuid.uuid4().hex, datetime.now(timezone.utc).isoformat()
        with self.connection() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM research_records WHERE id=?", (research_id,)).fetchone()
            if not row:
                raise LookupError("研究记录不存在")
            snapshot = {**json.loads(row["snapshot"]), "research_id": row["id"], "recorded_at": row["created_at"]}
            if not snapshot.get("citations"):
                raise ValueError("研究记录没有可保存的引用证据")
            try:
                conn.execute("INSERT INTO topic_packs VALUES (?,?,?,?)", (
                    pack_id, name, created_at, json.dumps(snapshot, ensure_ascii=False)))
            except sqlite3.IntegrityError as exc:
                raise FileExistsError("已存在同名主题包，请使用其他名称") from exc
            result = {**snapshot, "id": pack_id, "name": name, "created_at": created_at}
            return self._verify_snapshot(conn, result)

    def topic_packs(self, name=None):
        with self.connection() as conn:
            query = """SELECT id,name,created_at,json_extract(snapshot,'$.query') AS query,
                json_array_length(snapshot,'$.citations') AS citation_count,
                json_extract(snapshot,'$.research_id') AS research_id FROM topic_packs"""
            if name is not None:
                query += " WHERE name=?"
            query += " ORDER BY created_at DESC,id DESC"
            return [dict(row) for row in conn.execute(query, (name,) if name is not None else ())]

    def topic_pack(self, pack_id):
        with self.connection() as conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT * FROM topic_packs WHERE id=?", (pack_id,)).fetchone()
            if not row:
                return None
            result = {**json.loads(row["snapshot"]), "id": row["id"],
                      "name": row["name"], "created_at": row["created_at"]}
            return self._verify_snapshot(conn, result)

    def scoped_chunks(self, scope):
        if not scope:
            return []
        with self.connection() as conn:
            placeholders = ",".join("?" for _ in scope)
            rows = conn.execute(f"""SELECT c.id AS citation_id,c.document_id,c.quote,
                d.title,d.version,d.digest,d.entry_ids,s.start,s.end,s.parent_start,s.parent_end,
                substr(d.body,s.parent_start+1,s.parent_end-s.parent_start) AS parent_quote FROM chunks c JOIN documents d ON d.id=c.document_id JOIN chunk_spans s ON s.chunk_id=c.id
                WHERE c.document_id IN ({placeholders}) ORDER BY c.id LIMIT 2001""", scope).fetchall()
            return [{**dict(row), "entry_ids": json.loads(row["entry_ids"])} for row in rows]

    def cached_vectors(self, keys):
        if not keys:
            return {}
        with self.connection() as conn:
            # Bound SQL variables even when the corpus has many chunks.
            found = {}
            for start in range(0, len(keys), 400):
                batch = keys[start:start + 400]
                rows = conn.execute(f"SELECT cache_key,vector FROM embedding_vectors WHERE cache_key IN ({','.join('?' for _ in batch)})", batch)
                found.update({row["cache_key"]: json.loads(row["vector"]) for row in rows})
            return found

    def cache_vectors(self, values):
        with self.connection() as conn:
            for cache_key, chunk_id, digest, vector in values:
                conn.execute("""INSERT OR REPLACE INTO embedding_vectors(cache_key,chunk_id,vector)
                    SELECT ?,c.id,? FROM chunks c JOIN documents d ON d.id=c.document_id JOIN chunk_spans s ON s.chunk_id=c.id
                    WHERE c.id=? AND d.digest=?""", (cache_key, json.dumps(vector), chunk_id, digest))
