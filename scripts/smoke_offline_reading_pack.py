#!/usr/bin/env python3
"""通过真实导入和下载路由检查离线阅读包 ZIP。"""
from __future__ import annotations

import base64
import json
import re
import sys
import zipfile
from io import BytesIO
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from navigator.main import create_app


FIXTURES = ROOT / "examples" / "offline_reading_pack"
FILES = ("雨水花园的观察记录.md", "社区档案的扫描复核.md")


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_smoke(database: Path | None = None) -> dict:
    """Create a temporary app, use its HTTP routes, and inspect the downloaded ZIP."""
    if database is None:
        with TemporaryDirectory(prefix="offline-reading-pack-") as temporary:
            return run_smoke(Path(temporary) / "knowledge.sqlite3")

    with TestClient(create_app(database)) as client:
        home = client.get("/")
        home.raise_for_status()
        require('id="download-offline-pack"' in home.text, "首页没有离线阅读包下载按钮")

        payload = {"files": [
            {"filename": name, "content_base64": base64.b64encode(
                (FIXTURES / name).read_bytes()).decode("ascii")}
            for name in FILES
        ]}
        imported = client.post("/api/documents/import", json=payload)
        require(imported.status_code == 201, f"示例导入失败：HTTP {imported.status_code} {imported.text}")
        document_ids = [item["id"] for item in imported.json()["imported"]]
        require(len(document_ids) == len(FILES), "没有导入两篇离线阅读示例")

        response = client.post("/api/offline-reading-pack", json={"document_ids": document_ids})
        require(response.status_code == 200,
                f"离线阅读包下载失败：HTTP {response.status_code} {response.text[:300]}")
        require(response.headers.get("content-type", "").startswith("application/zip"),
                "下载路由未返回 ZIP")
        require("attachment" in response.headers.get("content-disposition", ""),
                "下载响应未设置附件文件名")

        empty = client.post("/api/offline-reading-pack", json={"document_ids": []})
        unknown = client.post("/api/offline-reading-pack", json={"document_ids": ["not-a-saved-document"]})
        require(empty.status_code == 422 and unknown.status_code in {403, 404},
                "下载路由没有拒绝空选或未保存的文档 ID")

        with TemporaryDirectory(prefix="offline-reading-pack-unzip-") as temporary:
            unpacked = Path(temporary)
            with zipfile.ZipFile(BytesIO(response.content)) as archive:
                names = archive.namelist()
                require(all(not PurePosixPath(name).is_absolute()
                            and ".." not in PurePosixPath(name).parts for name in names),
                        "ZIP 中包含越界路径")
                archive.extractall(unpacked)

            required = {"index.html", "assets/reader.css", "assets/reader.js"}
            require(required <= set(names), f"ZIP 缺少阅读器或本地资源：{sorted(required - set(names))}")
            index = (unpacked / "index.html").read_text(encoding="utf-8")
            match = re.search(r'<script id="offline-pack-data" type="application/json">(.*?)</script>',
                              index, flags=re.DOTALL)
            require(match is not None, "index.html 未嵌入阅读包资料")
            documents = json.loads(match.group(1))["documents"]
            require([item["id"] for item in documents] == document_ids, "阅读包没有按选中顺序包含资料")
            require(all(item["imported_at"] and item["imported_at"] != "未记录" for item in documents),
                    "阅读包没有保留资料导入时间")
            require(all(item["sections"] for item in documents), "阅读包没有章节导航数据")
            require(all(item["source_url"] == "" for item in documents),
                    "未记录原始来源时不应推断任意正文链接为来源")

            combined_body = "\n".join(item["body_html"] for item in documents)
            require("雨水花园的观察记录" in combined_body and "社区档案的扫描复核" in combined_body,
                    "阅读包未包含两篇资料正文")
            resources = [name for name in names if name.startswith("resources/")]
            attachments = [attachment["path"] for item in documents for attachment in item["attachments"]]
            require(len(resources) == 2 and len(attachments) == 2, "ZIP 未包含两张图片和两份附件")
            require(all(name in combined_body for name in resources + attachments),
                    "已保存的图片和附件没有改为包内相对路径")
            require("data:image/" not in combined_body and "data:text/csv" not in combined_body,
                    "正文仍包含内联 data URI")
            require(any("未保存在应用中" in missing
                        for item in documents for missing in item["missing_resources"]),
                    "远程图片没有生成中文缺失提示")
            require(any("https://example.org/community-garden/photo.jpg" in missing
                        for item in documents for missing in item["missing_resources"]),
                    "缺失提示没有保留远程资源地址")
            for item, filename in zip(documents, FILES, strict=True):
                saved_body = (FIXTURES / filename).read_text(encoding="utf-8")
                image_match = re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", saved_body)
                image_path = re.search(r'<img src="([^"]+)"', item["body_html"]).group(1)
                require((unpacked / image_path).read_bytes() == base64.b64decode(image_match.group(1)),
                        "ZIP 中的 PNG 字节与已保存正文不一致")
                csv_match = re.search(r"data:text/csv;base64,([A-Za-z0-9+/=]+)", saved_body)
                attachment_path = item["attachments"][0]["path"]
                require((unpacked / attachment_path).read_bytes() == base64.b64decode(csv_match.group(1)),
                        "ZIP 中的 CSV 字节与已保存正文不一致")
            require("document-search" in index and "chapter-list" in index,
                    "本地阅读器缺少搜索或章节导航入口")

    return {"document_ids": document_ids, "archive_bytes": len(response.content),
            "entries": sorted(names)}


def main() -> None:
    result = run_smoke()
    print(f"离线阅读包冒烟通过：{len(result['document_ids'])} 篇资料，"
          f"ZIP {result['archive_bytes']} 字节，已验证解包后的阅读器、章节、图片和 CSV。")


if __name__ == "__main__":
    main()
