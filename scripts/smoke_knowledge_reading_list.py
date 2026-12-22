#!/usr/bin/env python3
"""通过正式索引 CLI 验证合成资料的阅读清单、Markdown 导出与原始出处。"""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]


def cli_command(*arguments: str) -> list[str]:
    executable = shutil.which("knowledge-navigator")
    if executable:
        return [executable, *arguments]
    return [sys.executable, "-m", "knowledge_navigator.cli", *arguments]


def run_cli(*arguments: str) -> str:
    environment = os.environ.copy()
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    command = cli_command(*arguments)
    result = subprocess.run(
        command, cwd=ROOT, env=environment, capture_output=True, timeout=30,
    )
    if result.returncode:
        raise RuntimeError(
            f"CLI exited with status {result.returncode}\n"
            f"{' '.join(command)}\n{result.stderr.decode('utf-8', errors='replace')}"
        )
    return result.stdout.decode("utf-8")


def check_entries(markdown: str, hits: list[dict], corpus: Path) -> None:
    sections = re.split(r"(?m)^## ", markdown)[1:]
    assert len(sections) == len(hits), "阅读清单条目数与检索命中数不同"
    for position, (section, hit) in enumerate(zip(sections, hits), 1):
        citation = hit["citation"]
        source_path = corpus / citation["path"]
        source = source_path.resolve().as_uri()
        title = citation["heading"] or citation["path"]
        assert section.startswith(f"{position}. [{title}]({source})\n"), "阅读顺序或来源链接不匹配"
        assert f"- **相关度** {hit['score']:.6g}\n" in section
        assert f"- **来源路径** {citation['path']}\n" in section
        start, end = citation["start_byte"], citation["end_byte"]
        assert f"- **UTF-8 字节范围** [{start}, {end})\n" in section
        assert f"- **片段 ID** {citation['chunk_id']}\n" in section
        assert f"```text\n{hit['text']}\n```" in section, "清单摘要未保留原始摘录"
        with urlopen(source, timeout=5) as response:
            original = response.read()
        assert original == source_path.read_bytes(), "来源链接未打开原始资料"
        assert original[start:end].decode("utf-8") == hit["text"], "字节定位与原文不匹配"


def main() -> None:
    fixtures = {
        "01 观测安排.md": (
            "# 夜温观测安排\n\n"
            "夜温观测 nightwatch 记录采用校准后的传感器，每隔十五分钟采样，保留原始读数。\n\n"
            "夜温观测 nightwatch 复核要求核对设备编号，并把异常标记交给次日巡查人员。\n"
        ),
        "02 巡查笔记.md": (
            "# 场地巡查笔记\n\n"
            "夜温观测 nightwatch 阴影点位靠近榆树，巡查时先记录遮挡变化，再复核温度。\n"
        ),
    }
    with tempfile.TemporaryDirectory(prefix="knowledge-reading-list-") as directory:
        temporary = Path(directory)
        corpus = temporary / "corpus"
        corpus.mkdir()
        for name, text in fixtures.items():
            (corpus / name).write_text(text, encoding="utf-8")
        index = temporary / "index.json"
        changes = json.loads(run_cli("index", str(corpus), str(index)))
        assert set(changes["changed"]) == set(fixtures)

        search = ("search", str(corpus), str(index), "nightwatch")
        hits = json.loads(run_cli(*search, "--top-k", "10"))
        assert len(hits) == 3
        assert len({hit["citation"]["path"] for hit in hits}) == 2
        exported = temporary / "exports" / "reading-list.md"
        markdown = run_cli(
            *search, "--top-k", "3", "--reading-list", "--export-md", str(exported),
        )
        assert markdown.startswith("# 阅读清单\n\n检索词 nightwatch\n")
        assert exported.read_bytes() == markdown.encode("utf-8"), "终端与导出内容不同"
        check_entries(markdown, hits, corpus)

        limited = run_cli(*search, "--top-k", "1", "--reading-list")
        check_entries(limited, hits[:1], corpus)

        empty_path = temporary / "exports" / "empty.md"
        empty = run_cli(
            "search", str(corpus), str(index), "no_matching_reading_fixture",
            "--reading-list", "--export-md", str(empty_path),
        )
        assert "没有匹配的片段。" in empty
        assert not re.search(r"(?m)^## ", empty)
        assert empty_path.read_bytes() == empty.encode("utf-8")

    print("Knowledge Navigator 阅读清单冒烟验证通过，覆盖排序、摘要、原始出处、导出、limit 与无命中。")


if __name__ == "__main__":
    main()
