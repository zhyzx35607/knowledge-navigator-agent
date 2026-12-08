"""通过 HTTP 验证引文板的导入、搜索、保存、整理和导出流程。

先启动使用隔离数据库的应用，例如：
    KNOWLEDGE_DB=.tmp/quote-board-smoke.sqlite3 python -m uvicorn navigator.main:app --port 8792
然后运行：
    python scripts/quote_board_smoke.py
脚本会通过 HTTP 打开应用首页，导入两份示例资料，分别保存并整理一条引文，
最后将 Markdown 学习包写入仓库的 .tmp/quote-board-study-pack.md。
"""
from __future__ import annotations

import argparse
import base64
import os
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "quote-board"
SOURCES = (
    ("field-observation.md", "save exact sentence source heading paragraph"),
    ("study-review.md", "compare quotation full source passage page heading"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__, add_help=False)
    options = parser.add_argument_group("选项")
    options.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    options.add_argument("--url", default=os.getenv("NAVIGATOR_URL", "http://127.0.0.1:8792"),
                         metavar="地址", help="正在运行的应用地址（也可通过 NAVIGATOR_URL 设置）")
    options.add_argument("--output", default=None, metavar="路径",
                         help="Markdown 学习包的导出路径（默认：仓库目录下 .tmp/quote-board-study-pack.md）")
    args = parser.parse_args()
    base_url = args.url.rstrip("/")

    with httpx.Client(base_url=base_url, timeout=15) as client:
        homepage = client.get("/")
        homepage.raise_for_status()
        if not all(marker in homepage.text for marker in (
            'id="quote-boards-nav"',
            '<button type="submit" class="primary">创建引文板</button>',
            '<button type="submit" class="primary">保存引文</button>',
        )):
            raise RuntimeError("当前应用未提供引文板界面，请先启动支持引文板的版本")

        files = []
        for filename, _ in SOURCES:
            content = (FIXTURES / filename).read_bytes()
            files.append({"filename": filename, "content_base64": base64.b64encode(content).decode("ascii")})
        imported = client.post("/api/documents/import", json={"files": files})
        imported.raise_for_status()
        document_ids = {item["title"]: item["id"] for item in imported.json()["imported"]}

        board_response = client.post("/api/quote-boards", json={"title": "示例资料学习包"})
        board_response.raise_for_status()
        board_id = board_response.json()["id"]
        saved = []
        for filename, query in SOURCES:
            result = client.post("/api/search", json={"query": query, "document_ids": [document_ids[filename]]})
            result.raise_for_status()
            citations = result.json().get("citations", [])
            citation = next(item for item in citations if item["document_id"] == document_ids[filename])
            response = client.post(f"/api/quote-boards/{board_id}/quotes", json={
                "citation_id": citation["citation_id"],
                "document_id": citation["document_id"],
                "annotation": f"请结合《{filename}》的完整上下文核对这条证据。",
                "tags": ["学习", "来源核对"],
            })
            response.raise_for_status()
            saved.append(response.json()["quote"])

        duplicate = client.post(f"/api/quote-boards/{board_id}/quotes", json={
            "citation_id": saved[0]["citation_id"], "document_id": saved[0]["document_id"],
        })
        duplicate.raise_for_status()
        if not duplicate.json()["duplicate"]:
            raise RuntimeError("重复保存同一条来源引文时未能识别重复项")

        for quote, position in zip(saved, (1, 0)):
            updated = client.patch(f"/api/quote-boards/{board_id}/quotes/{quote['quote_id']}", json={
                "annotation": f"请结合《{quote['title']}》的完整内容阅读。",
                "tags": ["学习", quote["title"]], "position": position,
            })
            updated.raise_for_status()

        board = client.get(f"/api/quote-boards/{board_id}")
        board.raise_for_status()
        if len(board.json()["quotes"]) != 2:
            raise RuntimeError("资料夹中应当有两条不同的引文")
        exported = client.get(f"/api/quote-boards/{board_id}/export.md")
        exported.raise_for_status()

    if args.output is None:
        output = ROOT / ".tmp" / "quote-board-study-pack.md"
        display_path = ".tmp/quote-board-study-pack.md"
    else:
        output = Path(args.output)
        display_path = str(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(exported.text, encoding="utf-8")
    print(f"已将两条示例引文保存到资料夹 {board_id}；Markdown 学习包已导出至：{display_path}")


if __name__ == "__main__":
    main()
