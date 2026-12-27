#!/usr/bin/env python3
"""用已安装的命令行入口验证中文资料的检索与阅读清单导出。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "examples" / "reading_list"
MATCHING_QUERY = "雨后巡查 积水"
EMPTY_QUERY = "月球电梯的承载系数"


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def snapshot(directory: Path) -> dict[str, str]:
    return {
        path.relative_to(directory).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.rglob("*")) if path.is_file()
    }


def run(command: list[str], *, cwd: Path, environment: dict[str, str],
        expected_status: int = 0) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(command, cwd=cwd, env=environment, text=True,
                            encoding="utf-8", errors="replace", capture_output=True)
    if result.returncode != expected_status:
        details = (result.stderr or result.stdout).strip()
        raise RuntimeError(
            f"命令退出码为 {result.returncode}，预期 {expected_status}："
            f"{' '.join(command)}\n{details}"
        )
    return result


def verify_export(markdown: str, result: dict, corpus: Path) -> None:
    citation = result.get("citation")
    require(isinstance(citation, dict), "检索结果没有来源定位")
    relative_path = citation.get("path")
    require(isinstance(relative_path, str) and relative_path,
            "检索结果没有语料相对路径")
    require(relative_path in markdown, "导出清单没有保留中文来源路径")
    require(citation.get("heading") == "观察内容", "导出清单没有返回预期章节定位")
    require("观察内容" in markdown, "导出清单没有保留章节定位")

    start, end = citation.get("start_byte"), citation.get("end_byte")
    require(type(start) is int and type(end) is int and 0 <= start < end,
            "检索结果的字节定位无效")
    source = (corpus / relative_path).read_bytes()
    require(end <= len(source), "检索结果的字节定位超过源文件长度")
    excerpt = source[start:end].decode("utf-8")
    require(excerpt == result.get("text"), "字节定位没有精确指向返回摘录")
    require(excerpt in markdown, "导出清单没有逐字保留源文摘录")
    require(f"{start}" in markdown and f"{end}" in markdown,
            "导出清单没有保留摘录的字节范围")


def run_smoke() -> None:
    require(FIXTURES.is_dir(), f"示例语料目录不存在：{FIXTURES}")
    fixture_paths = sorted((FIXTURES / "资料").glob("*.md"))
    require(len(fixture_paths) >= 2, "示例语料至少需要两份 Markdown 文件")
    fixture_snapshot = snapshot(FIXTURES)

    with tempfile.TemporaryDirectory(prefix="知识阅读清单冒烟-") as directory:
        temporary = Path(directory)
        environment_root = temporary / "隔离虚拟环境"
        work_directory = temporary / "运行目录"
        corpus = temporary / "输入资料"
        index_path = temporary / "索引" / "知识索引.json"
        export_directory = temporary / "导出文件"
        work_directory.mkdir()
        corpus.mkdir()
        export_directory.mkdir()

        for path in fixture_paths:
            (corpus / path.name).write_bytes(path.read_bytes())
        source_snapshot = snapshot(corpus)
        require(source_snapshot, "临时中文语料目录为空")

        run([sys.executable, "-m", "venv", str(environment_root)],
            cwd=work_directory, environment=os.environ.copy())
        python = (environment_root / "Scripts" / "python.exe" if os.name == "nt"
                  else environment_root / "bin" / "python")
        require(python.is_file(), "没有创建临时虚拟环境的 Python")
        install_environment = os.environ.copy()
        install_environment.pop("PYTHONPATH", None)
        install_environment["PYTHONDONTWRITEBYTECODE"] = "1"
        install_environment["PIP_DISABLE_PIP_VERSION_CHECK"] = "1"
        install_environment["PIP_NO_INPUT"] = "1"
        run([str(python), "-m", "pip", "install", "--no-deps", "-e", str(ROOT)],
            cwd=work_directory, environment=install_environment)

        module_path = run([
            str(python), "-c",
            "import knowledge_navigator.indexing.__main__ as cli; print(cli.__file__)",
        ], cwd=work_directory, environment=install_environment).stdout.strip()
        require(Path(module_path).resolve().is_relative_to(ROOT.resolve()),
                "CLI 模块没有通过项目安装包加载")

        index_result = run([
            str(python), "-m", "knowledge_navigator.indexing", "index",
            str(corpus), str(index_path),
        ], cwd=work_directory, environment=install_environment)
        imported = json.loads(index_result.stdout)
        require(set(imported.get("changed", [])) == set(source_snapshot),
                "CLI 没有导入全部中文示例文件")
        require(index_path.is_file(), "CLI 没有创建临时索引文件")

        search_result = run([
            str(python), "-m", "knowledge_navigator.indexing", "search",
            str(corpus), str(index_path), MATCHING_QUERY,
            "--top-k", "10",
        ], cwd=work_directory, environment=install_environment)
        matches = json.loads(search_result.stdout)
        require(isinstance(matches, list) and len(matches) == 2,
                "真实查询应恰好命中两份示例资料")
        match_paths = [match.get("citation", {}).get("path") for match in matches]
        require(set(match_paths) == {path.name for path in fixture_paths},
                "真实查询没有分别命中两份中文示例资料")
        selected_match = matches[1]
        unselected_match = matches[0]

        export_path = export_directory / "雨后巡查阅读清单.md"
        run([
            str(python), "-m", "knowledge_navigator.indexing", "search",
            str(corpus), str(index_path), MATCHING_QUERY,
            "--top-k", "10", "--select", "2", "--export", str(export_path),
        ], cwd=work_directory, environment=install_environment)
        require(export_path.is_file(), "CLI 没有导出阅读清单")
        markdown = export_path.read_bytes().decode("utf-8")
        verify_export(markdown, selected_match, corpus)
        selected_path = selected_match["citation"]["path"]
        unselected_path = unselected_match["citation"]["path"]
        require(selected_path in markdown, "编号 2 对应来源没有出现在导出清单")
        require(unselected_path not in markdown, "未选择的编号 1 来源出现在导出清单")
        require(markdown.count("- 来源：") == 1,
                "导出清单没有严格只包含编号 2 的一项")

        original_export = export_path.read_bytes()
        overwrite = run([
            str(python), "-m", "knowledge_navigator.indexing", "search",
            str(corpus), str(index_path), MATCHING_QUERY,
            "--top-k", "10", "--select", "2", "--export", str(export_path),
        ], cwd=work_directory, environment=install_environment, expected_status=2)
        require("未覆盖" in overwrite.stderr, "已有导出文件被拒绝时没有说明未覆盖")
        require(export_path.read_bytes() == original_export,
                "导出覆盖保护改变了已有阅读清单")

        empty_export_path = export_directory / "无匹配阅读清单.md"
        empty_result = run([
            str(python), "-m", "knowledge_navigator.indexing", "search",
            str(corpus), str(index_path), EMPTY_QUERY,
            "--top-k", "10", "--export", str(empty_export_path),
        ], cwd=work_directory, environment=install_environment)
        require(empty_export_path.is_file(), "空结果没有导出无命中阅读清单")
        empty_markdown = empty_export_path.read_bytes().decode("utf-8")
        require("没有匹配结果" in empty_markdown, "空结果清单没有说明无匹配")
        require("雨水花园雨后巡查.md" not in empty_markdown
                and "街区树池雨后观察.md" not in empty_markdown,
                "空结果清单残留了其他查询的来源")
        require("已导出 0 条结果" in empty_result.stderr,
                "CLI 没有报告空结果清单的导出状态")

        require(snapshot(corpus) == source_snapshot,
                "索引或导出修改了临时输入资料")
        require(snapshot(FIXTURES) == fixture_snapshot,
                "冒烟流程修改了仓库中的示例资料")

    print("知识阅读清单 CLI 冒烟验证通过：隔离安装、中文资料导入、检索编号选择、"
          "原文摘录与字节定位、空结果及不覆盖均已检查。")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    run_smoke()
