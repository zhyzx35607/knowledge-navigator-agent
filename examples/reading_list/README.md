# 阅读清单导出示例

`资料/` 中的两份 Markdown 是虚构的中文演示资料，不含真实人员、地点或私密信息。下面的命令会为资料建立本地索引，输出 JSON 检索结果，再将两条命中结果导出为带出处的 Markdown 阅读清单。

```bash
python -m knowledge_navigator.indexing index examples/reading_list/资料 .tmp/reading-list-index.json
python -m knowledge_navigator.indexing search examples/reading_list/资料 .tmp/reading-list-index.json "雨后巡查 积水"
python -m knowledge_navigator.indexing search examples/reading_list/资料 .tmp/reading-list-index.json "雨后巡查 积水" --select 1 2 --export .tmp/reading-list.md
```

检索命令默认打印 JSON，结果编号从 1 开始。此示例把查询词用空格隔开，索引器按连续 Unicode 字母数字片段匹配。`--select` 指定导出的命中编号，生成的清单会保留来源相对路径、章节、原文位置和未经改写的原文摘录。

来源路径相对于本例的 `资料/` 目录；字节范围从 0 开始，包含起点、不包含终点。章节只使用源文件已有的标题，不推测行号。导出时保持语料、检索词和 `--top-k` 与查看结果时一致，编号才对应同一组检索结果。

以下查询在示例资料中没有匹配项，可直接导出无匹配结果清单，不需要 `--select`：

```bash
python -m knowledge_navigator.indexing search examples/reading_list/资料 .tmp/reading-list-index.json "月球电梯 承载系数" --export .tmp/reading-list-empty.md
```

阅读清单是带出处的原文摘录，不会总结或改写来源。索引和清单输出写入 `.tmp/`，不会编辑源资料。若导出目标文件已经存在，命令会报错并保留已有文件；请为每次导出选择新的文件名。
