"""通过运行中的应用验证选文、资料夹整理、原文定位与 Markdown 导出。

先用隔离数据库启动应用：
    KNOWLEDGE_DB=.tmp/evidence-collections-smoke.sqlite3 python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
再运行：
    python3 scripts/smoke_evidence_collections.py

脚本从两份原创资料各选取一段原文，保存到同一资料夹，重排并修改笔记，
重新读取确认结果后检查原文定位链接和 Markdown 学习包。
"""
from __future__ import annotations

import argparse
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "evidence_collections"
SOURCES = (
    ("雨水花园观察.md", "雨水花园在暴雨前后的作用", "积水消失得快"),
    ("阅读摘录与写作.md", "原句、出处和读者的解释", "原文回答"),
)


class ChineseHelpFormatter(argparse.HelpFormatter):
    def add_usage(self, usage, actions, groups, prefix=None):
        return super().add_usage(usage, actions, groups, prefix="用法：")

    def start_section(self, heading):
        if heading in {"options", "optional arguments"}:
            heading = "选项"
        super().start_section(heading)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, add_help=False, formatter_class=ChineseHelpFormatter,
    )
    parser.add_argument("-h", "--help", action="help", help="显示此帮助信息并退出")
    parser.add_argument("--url", metavar="地址", default="http://127.0.0.1:8792", help="正在运行的应用地址")
    parser.add_argument("--output", metavar="文件", default=".tmp/evidence-collection-pack.md",
                        help="导出 Markdown 的保存位置")
    args = parser.parse_args()

    with httpx.Client(base_url=args.url.rstrip("/"), timeout=20) as client:
        homepage = client.get("/")
        homepage.raise_for_status()
        # 主界面必须实际提供资料夹入口和阅读器选文操作。
        require('id="evidence-collections-nav"' in homepage.text
                and 'id="evidence-collections-screen"' in homepage.text
                and 'id="reading-dialog"' in homepage.text
                and 'id="save-selected-excerpt"' in homepage.text
                and 'id="save-excerpt-form"' in homepage.text,
                "首页未提供资料夹入口或阅读器选文收藏操作")
        reader_script = client.get("/static/app.js")
        reader_script.raise_for_status()
        require("function selectionIn(root)" in reader_script.text
                and "function openDocumentReader(documentId, evidence = null)" in reader_script.text
                and "body.append(mark" in reader_script.text
                and "$('#save-selected-excerpt').onclick" in reader_script.text,
                "阅读器尚未接通选文收藏或原文高亮逻辑")

        documents = {}
        for filename, _, _ in SOURCES:
            created = client.post("/api/documents", json={
                "title": filename,
                "body": (FIXTURES / filename).read_text(encoding="utf-8"),
            })
            created.raise_for_status()
            documents[filename] = created.json()

        created = client.post("/api/evidence-collections", json={"name": "从摘录到写作"})
        created.raise_for_status()
        collection = created.json()
        collection_id = collection["id"]
        saved = []

        for filename, query, anchor in SOURCES:
            document = documents[filename]
            response = client.post("/api/search", json={
                "query": query,
                "document_ids": [document["id"]],
            })
            response.raise_for_status()
            citation = next((item for item in response.json().get("citations", [])
                             if item["document_id"] == document["id"] and anchor in item["quote"]), None)
            require(citation is not None, f"检索未返回 {filename} 中预期的原文段落")
            # 以选文坐标提交，覆盖阅读器选中文字后的真实保存协议。
            response = client.post(f"/api/evidence-collections/{collection_id}/excerpts", json={
                "document_id": document["id"],
                "version": citation["version"],
                "start": citation["start"],
                "end": citation["end"],
                "quote": citation["quote"],
                "note": "待补充个人理解。",
            })
            response.raise_for_status()
            saved.append(response.json()["excerpt"])

        # 改写个人笔记并把第二条摘录移到第一位。
        notes = {
            SOURCES[0][0]: "这提醒我先记录可比较的指标，再讨论雨水花园是否有效。",
            SOURCES[1][0]: "写作时要把材料的说法与我的推论分别呈现。",
        }
        for excerpt, (filename, _, _) in zip(saved, SOURCES, strict=True):
            response = client.patch(
                f"/api/evidence-collections/{collection_id}/excerpts/{excerpt['id']}",
                json={"note": notes[filename], "position": 1 if filename == SOURCES[0][0] else 0},
            )
            response.raise_for_status()

        # 重新请求详情，等同于刷新资料夹视图，并验证来源过滤。
        detail_response = client.get(f"/api/evidence-collections/{collection_id}")
        detail_response.raise_for_status()
        detail = detail_response.json()
        excerpts = detail["excerpts"]
        require(len(excerpts) == 2, "刷新后没有保留两条摘录")
        require([item["source_title"] for item in excerpts] == [SOURCES[1][0], SOURCES[0][0]],
                "摘录顺序未按指定位置保存")
        for item in excerpts:
            require(item["note"] == notes[item["source_title"]],
                    f"{item['source_title']} 的个人笔记未持久化")
            require(bool(item["context"]),
                    f"{item['source_title']} 未保留原文上下文")

            filtered = client.get(f"/api/evidence-collections/{collection_id}",
                                  params={"source_document_id": item["source_document_id"]})
            filtered.raise_for_status()
            require(len(filtered.json()["excerpts"]) == 1,
                    f"按来源筛选 {item['source_title']} 失败")

            # 打开摘录链接，并到已保存版本复核 Unicode 字符位置对应的原文。
            source_url = item["source_url"]
            parsed = urlsplit(source_url)
            query = parse_qs(parsed.query)
            require(query.get("document_id") == [item["source_document_id"]], "摘录来源链接缺少文档定位")
            require(query.get("version") == [str(item["version"])]
                    and query.get("start") == [str(item["start"])]
                    and query.get("end") == [str(item["end"])], "摘录来源链接缺少精确字符位置")
            opened = client.get(parsed.path or "/", params=query)
            opened.raise_for_status()
            require("source-reader-dialog" in opened.text or "reading-dialog" in opened.text,
                    "来源链接未打开阅读器原文定位视图")
            # 阅读器中的摘录链接增加 read=1，在正文中标出并滚动到原句。
            reading_query = {**query, "read": ["1"]}
            reading_page = client.get(parsed.path or "/", params=reading_query)
            reading_page.raise_for_status()
            require('id="reading-dialog"' in reading_page.text,
                    "摘录链接未能回到阅读器")
            version = client.get(
                f"/api/documents/{item['source_document_id']}/versions/{item['version']}"
            )
            version.raise_for_status()
            body = version.json()["body"]
            require("".join(list(body)[item["start"]:item["end"]]) == item["quote"],
                    f"{item['source_title']} 的摘录坐标没有指向原文")

        exported = client.get(f"/api/evidence-collections/{collection_id}/export.md")
        exported.raise_for_status()
        markdown = exported.text
        require("**原文摘录**" in markdown and "**个人笔记**" in markdown,
                "Markdown 未区分原文摘录和个人笔记")
        for item in excerpts:
            require(item["quote"] in markdown and item["note"] in markdown,
                    f"Markdown 缺少 {item['source_title']} 的原文或个人笔记")
            require(item["source_url"] in markdown, f"Markdown 缺少 {item['source_title']} 的原文链接")

    output = Path(args.output)
    if not output.is_absolute():
        output = ROOT / output
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(markdown, encoding="utf-8")
    print(f"已验证两份来源、摘录排序与笔记持久化、原文定位和 Markdown 导出：{output}")


if __name__ == "__main__":
    main()
