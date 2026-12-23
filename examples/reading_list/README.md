# 阅读清单导出演示

`资料/` 子目录包含三份虚构的 Markdown 资料：两份关于海岸采样，一份关于陶艺窑炉。资料仅用于演示，不含真实或私人数据。检索时只索引该子目录，避免把本说明误当成资料。请从仓库根目录运行以下命令。

先建立或刷新本地索引，再单独搜索一次以查看结果编号：

```bash
python -m knowledge_navigator.indexing index examples/reading_list/资料 .tmp/reading-list-index.json
query='潮汐观测'
python -m knowledge_navigator.indexing search examples/reading_list/资料 .tmp/reading-list-index.json "$query"
```

预览搜索应找到两份相关资料。结果按相关度排序；JSON 数组第 1 条对应编号 1，依此类推。确认编号后，按同一查询选择结果并导出；该命令会重新运行查询，因此编号对应刚才预览的结果：

```bash
query='潮汐观测'
python -m knowledge_navigator.indexing search examples/reading_list/资料 .tmp/reading-list-index.json "$query" --select 1,2 --export-reading-list .tmp/reading-list.md
```

导出的 Markdown 清单包含所选搜索结果及其来源定位。陶艺资料与此主题无关，不会出现在清单中。也可试试无匹配查询：

```bash
query='星际导航'
python -m knowledge_navigator.indexing search examples/reading_list/资料 .tmp/reading-list-index.json "$query" --export-reading-list .tmp/empty-reading-list.md
```

该查询不应返回结果；命令会创建只说明无匹配结果的清单，不会要求选择条目。若再次运行示例，请为导出文件指定一个尚不存在的新路径，工具不会覆盖已有文件。
