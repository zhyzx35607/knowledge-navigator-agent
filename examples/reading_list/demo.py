#!/usr/bin/env python3
"""用内置合成资料演示索引、检索、阅读清单和 Markdown 导出。"""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
SOURCES = Path(__file__).with_name("sources")


def cli_command(*arguments: str) -> list[str]:
    executable = shutil.which("knowledge-navigator")
    if executable:
        return [executable, *arguments]
    return [sys.executable, "-m", "knowledge_navigator.cli", *arguments]


def run_cli(*arguments: str) -> str:
    command = cli_command(*arguments)
    result = subprocess.run(
        command,
        cwd=ROOT,
        capture_output=True,
        encoding="utf-8",
        check=False,
    )
    if result.returncode:
        raise RuntimeError(
            f"命令失败（状态码 {result.returncode}）\n"
            f"{' '.join(command)}\n{result.stderr}"
        )
    return result.stdout


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="reading-list-example-") as directory:
        temporary = Path(directory)
        index = temporary / "reading-list-index.json"
        exported = temporary / "reading-list.md"

        print("=== 1. 建立或更新索引 ===")
        print(json.dumps(
            json.loads(run_cli("index", str(SOURCES), str(index))),
            ensure_ascii=False,
            indent=2,
        ))

        print("\n=== 2. 检索 JSON 结果（夜风） ===")
        print(run_cli("search", str(SOURCES), str(index), "夜风", "--top-k", "5"), end="")

        print("\n=== 3. 查看 Markdown 阅读清单 ===")
        markdown = run_cli(
            "search",
            str(SOURCES),
            str(index),
            "夜风",
            "--top-k",
            "5",
            "--reading-list",
        )
        print(markdown, end="")

        print("\n=== 4. 导出并查看文件内容 ===")
        exported_terminal = run_cli(
            "search",
            str(SOURCES),
            str(index),
            "夜风",
            "--top-k",
            "5",
            "--reading-list",
            "--export-md",
            str(exported),
        )
        exported_contents = exported.read_text(encoding="utf-8")
        if exported_terminal != markdown or exported_contents != markdown:
            raise RuntimeError("终端阅读清单与导出文件内容不一致")
        print(f"导出文件：{exported}")
        print(exported_contents, end="")


if __name__ == "__main__":
    main()
