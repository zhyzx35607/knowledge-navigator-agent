#!/usr/bin/env python3
"""通过隔离安装的命令行验证检索结果阅读清单导出。"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import venv


ROOT = Path(__file__).resolve().parents[1]
QUERY = "潮汐观测"
SOURCES = {
    "潮汐观测_河口测站.md": (
        "# 潮汐观测\n\n"
        "记录主题：潮汐观测；先核对采样时刻、天气和水尺编号；来源标记甲站。\n"
    ),
    "潮汐观测_盐沼测站.md": (
        "# 潮汐观测\n\n"
        "记录主题：潮汐观测；依次检查采样时刻、天气和水尺编号；来源标记乙站。\n"
    ),
    "陶艺窑炉检查.md": (
        "# 陶艺窑炉检查\n\n"
        "陶艺练习只记录釉色、窑温和晾干时间。\n"
    ),
}


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def run_command(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def check_command(command: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> None:
    result = run_command(command, cwd=cwd, env=env)
    require(
        result.returncode == 0,
        "命令执行失败：{}\n{}{}".format(
            " ".join(command), result.stdout[-4000:], result.stderr[-4000:]
        ),
    )


def source_hashes(corpus: Path) -> dict[str, str]:
    return {
        path.relative_to(corpus).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(corpus.rglob("*"))
        if path.is_file()
    }


def validate_result_offsets(results: list[dict[str, object]], corpus: Path) -> None:
    for result in results:
        citation = result.get("citation")
        require(isinstance(citation, dict), "搜索结果缺少 citation 对象")
        relative_path = citation.get("path")
        heading = citation.get("heading")
        start = citation.get("start_byte")
        end = citation.get("end_byte")
        text = result.get("text")
        require(isinstance(relative_path, str) and relative_path in SOURCES,
                "搜索结果来源路径不是本次合成语料中的相对路径")
        require(heading == "潮汐观测", "搜索结果章节标题与原始 Markdown 标题不一致")
        require(type(start) is int and type(end) is int and 0 <= start < end,
                "搜索结果没有有效的 UTF-8 字节偏移")
        require(isinstance(text, str), "搜索结果摘录不是文本")
        raw = (corpus / relative_path).read_bytes()
        require(end <= len(raw), f"引用偏移超出来源文件：{relative_path}")
        try:
            excerpt = raw[start:end].decode("utf-8")
        except UnicodeDecodeError as error:
            raise RuntimeError(f"引用偏移没有落在 UTF-8 字符边界：{relative_path}") from error
        require(excerpt == text, f"引用偏移没有定位到原始字节摘录：{relative_path}")


def main() -> None:
    temp_root = Path(os.environ.get("TMPDIR") or tempfile.gettempdir()).resolve()
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="knowledge-reading-list-", dir=temp_root) as temporary:
        run_dir = Path(temporary)
        corpus = run_dir / "语料"
        corpus.mkdir()
        for filename, content in SOURCES.items():
            (corpus / filename).write_bytes(content.encode("utf-8"))

        environment_dir = run_dir / "venv"
        venv.EnvBuilder(with_pip=True).create(environment_dir)
        python = environment_dir / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        install_env = os.environ.copy()
        install_env.pop("PYTHONPATH", None)
        install_env.pop("PYTHONHOME", None)
        check_command(
            [str(python), "-m", "pip", "install", "-r", str(ROOT / "requirements.lock")],
            cwd=run_dir,
            env=install_env,
        )
        check_command(
            [str(python), "-m", "pip", "install", "--no-deps", "-e", str(ROOT)],
            cwd=run_dir,
            env=install_env,
        )

        index_path = run_dir / "index.json"
        reading_list = run_dir / "潮汐观测阅读清单.md"
        before_hashes = source_hashes(corpus)
        search_command = [
            str(python), "-m", "knowledge_navigator.indexing", "search",
            str(corpus), str(index_path), QUERY,
            "--top-k", "10", "--select", "1", "--export-reading-list", str(reading_list),
        ]
        exported = run_command(search_command, cwd=run_dir, env=install_env)
        require(
            exported.returncode == 0,
            f"命令行阅读清单导出失败：{exported.stderr[-4000:]}",
        )
        try:
            results = json.loads(exported.stdout)
        except json.JSONDecodeError as error:
            raise RuntimeError("导出模式的标准输出不再是原始 JSON 搜索结果数组") from error
        require(isinstance(results, list) and len(results) == 2,
                "潮汐观测查询应命中两份来源，并保留完整搜索结果数组")
        validate_result_offsets(results, corpus)
        require(reading_list.is_file(), "命令行没有创建阅读清单文件")
        reading_text = reading_list.read_text(encoding="utf-8")
        selected = results[0]
        unselected = results[1]
        selected_citation = selected["citation"]
        unselected_citation = unselected["citation"]
        require(selected["text"] in reading_text, "阅读清单没有逐字保留所选结果摘录")
        require(selected_citation["path"] in reading_text, "阅读清单没有保留所选来源路径")
        require(selected_citation["heading"] in reading_text, "阅读清单没有保留所选章节标题")
        require(
            f"- 引用字节偏移：start_byte={selected_citation['start_byte']}, "
            f"end_byte={selected_citation['end_byte']}" in reading_text,
            "阅读清单没有保留所选引用的准确 UTF-8 字节偏移",
        )
        require(reading_text.count("## 结果 ") == 1, "阅读清单不应包含未选择的排名条目")
        require(unselected["text"] not in reading_text,
                "阅读清单包含了未选择结果的原文摘录")
        require(unselected_citation["path"] not in reading_text,
                "阅读清单包含了未选择结果的来源路径")

        original_export = reading_list.read_bytes()
        overwrite = run_command(search_command, cwd=run_dir, env=install_env)
        require(overwrite.returncode != 0, "已存在的阅读清单输出路径应拒绝覆盖")
        require(reading_list.read_bytes() == original_export, "拒绝覆盖时已有阅读清单内容发生变化")

        empty_command = [
            str(python), "-m", "knowledge_navigator.indexing", "search",
            str(corpus), str(index_path), "星际导航", "--top-k", "10",
            "--export-reading-list", str(run_dir / "无结果阅读清单.md"),
        ]
        empty = run_command(empty_command, cwd=run_dir, env=install_env)
        require(empty.returncode == 0, f"无结果查询不应失败：{empty.stderr[-2000:]}")
        require(json.loads(empty.stdout) == [], "无结果查询应以 JSON 空数组成功返回")
        empty_list = run_dir / "无结果阅读清单.md"
        require(empty_list.is_file(), "无结果查询应成功创建空阅读清单")
        empty_text = empty_list.read_text(encoding="utf-8")
        require("星际导航" in empty_text and "没有匹配结果；阅读清单为空。" in empty_text,
                "空阅读清单没有记录查询语句和无结果状态")
        require("## 结果 " not in empty_text, "空阅读清单不应包含检索结果条目")
        require(source_hashes(corpus) == before_hashes, "搜索或导出意外修改了语料源文件")

    print("知识阅读清单冒烟通过：已隔离安装 CLI，核验两条命中、UTF-8 字节引用、单条选择、拒绝覆盖、无结果查询与源文件完整性。")


if __name__ == "__main__":
    main()
