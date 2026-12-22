# 阅读清单演练

`sources/` 中的四篇原创合成资料围绕虚构的青岚街区夜间降温观察展开，前三篇涵盖观察方案、模拟记录和维护问题，第四篇补充夜风与湿度复测记录。地点、测量值和记录均为虚构内容。

在仓库根目录运行以下命令。第一条命令建立索引，第二条命令检索“降温”。索引和 Markdown 文件都写入临时目录，检索同时把阅读清单显示在终端。

```bash
reading_list_tmpdir=$(mktemp -d "${TMPDIR:-/tmp}/reading-list.XXXXXX")
knowledge-navigator index examples/reading_list/sources \
  "$reading_list_tmpdir/reading-list-index.json"
knowledge-navigator search examples/reading_list/sources \
  "$reading_list_tmpdir/reading-list-index.json" 降温 \
  --top-k 5 --reading-list --export-md "$reading_list_tmpdir/reading-list.md"
```

如果尚未安装 `knowledge-navigator` console script，也可以将两条命令中的 `knowledge-navigator` 替换为 `python -m knowledge_navigator.indexing`，参数和输出保持兼容。

终端中的 Markdown 与导出文件内容一致。下面摘录本次运行中的四条结果，分别来自三篇资料；`{source-root}` 代表命令运行机器上的仓库路径。

````markdown
## 1. [读前问题](file://{source-root}/examples/reading_list/sources/01-observation-plan.md)
- **相关度** 2.50928
- **来源路径** 01-observation-plan.md
- **UTF-8 字节范围** [1357, 1501)
- **片段 ID** 09d4a9c22368c753be3c5530464fb231a058ba24a1f812eadd1f5763c2328077

```text
比较“降温”之前，先检查三个测点的仪器高度和测量时长。当天气突然变化时，保留该晚记录并单独标注。
```

## 2. [演练背景](file://{source-root}/examples/reading_list/sources/01-observation-plan.md)
- **相关度** 2.37887
- **来源路径** 01-observation-plan.md
- **UTF-8 字节范围** [57, 243)
- **片段 ID** a67df4cc01bd38593f1d02debf152fa82f823471066747997c2809d3dc5920ee

```text
青岚街区是虚构的沿河街区。本方案用“降温”指相对日落时的气温下降量。观察问题是：日落后两小时内，不同路段的气温变化是否相似？
```

## 3. [把观察转成可检查的行动](file://{source-root}/examples/reading_list/sources/03-maintenance-questions.md)
- **相关度** 2.37887
- **来源路径** 03-maintenance-questions.md
- **UTF-8 字节范围** [1212, 1437)
- **片段 ID** 0461feba9e2be0bb1eec1f8413b9eba5ad81d43718ec610ede8a22242a984ec8

```text
提出改善“降温”的维护措施之前，先补齐测点位置和仪器编号，再增加不同天气下的重复记录。下一轮可调查铺装广场的高读数是否随风速、地面温度和树荫覆盖变化。
```

## 4. [记录说明](file://{source-root}/examples/reading_list/sources/02-simulated-observations.md)
- **相关度** 1.68027
- **来源路径** 02-simulated-observations.md
- **UTF-8 字节范围** [1532, 1705)
- **片段 ID** 457f8aa9c31769edb7a5fef649297271c80e1450e75ec8b3468933ed2070c103

```text
以第一晚的河岸步道为例，“降温”为 27.1 − 24.9 = 2.2 摄氏度。第三晚同一测点的降温值是 1.3 摄氏度，现场备注记录了云量增加。
```
````
