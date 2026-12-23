# 知径知识导航器

[![自动化测试](https://github.com/zhyzx35607/knowledge-navigator-agent/actions/workflows/tests.yml/badge.svg)](https://github.com/zhyzx35607/knowledge-navigator-agent/actions/workflows/tests.yml)

知径将个人资料保存在本机，帮助读者检索、阅读和核对来源。阅读时可以选中原文，写下个人批注并归入主题笔记；稍后可集中整理不同来源的摘录、调整顺序，点击摘录回到原文位置，也可下载带出处的 Markdown。选中术语或短句还可查找其他资料中的原文及上下文，点击结果即可定位并高亮；检索结果始终指向已收录资料，不会把片段改写成模型结论。

## 功能亮点

- 导入 TXT、Markdown、HTML、JSON、CSV 与可选 PDF 资料，按知识集合和项目入口限定检索范围，并以 BM25 与实体共现图谱查找相关内容。
- 从阅读器跨资料查找选中的词句，查看精确原文和可选关键词结果，在来源之间跳转后返回原位置继续阅读。
- 阅读长文时自动保存段落位置，可标记已读或加入稍后阅读；来源列表显示阅读百分比和最近位置，并可筛选未读资料。
- 将两份资料并排阅读，各自选取原文段落，在同一条对照笔记中记录共同点、差异和个人判断。笔记保留两侧出处，之后可分别跳回原文位置。
- 按最近阅读日期和资料来源筛选记录，并导出包含资料标题、可点击来源链接、阅读进度及个人笔记的 Markdown 学习记录。
- 收藏常用资料来源，在个人收藏页搜索、移除并直接回到原来源继续阅读；收藏仅保存来源标识，不会复制资料正文。
- 从已保存资料中多选来源建立对照表，自定义结论、数据、优点、风险等维度；单元格可写自己的摘要或引用高亮摘录，并保留回到原资料位置的链接。
- 阅读来源时可选中原文创建问题、答案、标签并归入卡片集；卡片保留来源标题、链接、版本和字符位置，可在复习时回到原文核对。
- 在复习页按到期日期或卡片集自测，选择“掌握 / 需要再看”记录掌握状态；可只复习尚未掌握的卡片，卡片、来源定位和复习安排保存在本机。
- 在资料阅读页选取一段或多段原文即可生成带出处的小测验；逐题作答后立即查看答案解析、得分和错题，点击出处可回到原文定位复习。
- 阅读时可从选区创建个人术语卡，保存自己的解释或主动请求模型生成可修改的初稿；术语表支持搜索、编辑、按来源资料筛选，并可跳回原文片段和位置。
- 勾选已导入资料即可下载离线阅读包，包内目录支持标题搜索、章节跳转和资料切换，并保留来源链接、导入时间及已保存的本地资源。
- 将主题笔记、读书笔记、阅读路径、引文板和其他摘录保存在本机，随时回看原文并导出带出处的 Markdown。
- 保存带版本核验引用的研究记录，并在最多四层的研究树中追问和导出报告。可配置真实向量嵌入与模型服务；未配置时不生成模拟向量。

技术栈：Python 3.11+、FastAPI、SQLite、原生 HTML/CSS/JavaScript。新增代码 MIT，来源协议适配文件保留 Mulan PSL v2。


## 从阅读资料整理术语

在资料阅读页选中不熟悉的词语，选择“创建术语”并确认术语名称。你可以直接填写自己的解释并保存；术语卡会同时保存选中的原文片段、来源资料和字符位置，供之后回看上下文。

如果希望先获得解释草稿，请在创建时主动选择“生成解释”。应用会调用已配置的模型生成初稿，初稿会出现在可编辑的解释栏中；检查并修改后再保存。模型解释不会在阅读过程中自动生成，也不会绕过你的确认直接写入术语表。

保存后打开术语表，可以按名称或解释搜索、编辑术语、按来源资料筛选，并通过来源链接跳回原文位置核对语境。使用模型初稿前，需按下文模型服务配置说明设置服务地址和模型名称；手动填写解释不依赖模型服务。

## 安装与运行

Windows 10/11 需要已安装 Python 3.12 和 `py` 启动器（首次安装需要网络）。项目的 Windows 安装脚本固定使用 Python 3.12；Node.js 不会由项目自动安装，Node.js 22 只用于下文的可选 UI 检查。

```powershell
Set-Location 'C:\path\to\knowledge-navigator-agent'
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1
```

`setup.ps1` 会在仓库根目录创建 `.venv`，安装 `requirements.lock`，再以可编辑方式安装项目。`start.ps1` 要求先完成 setup，只启动 `uvicorn`，不会再次安装依赖。打开 http://127.0.0.1:8792；端口冲突可传 `-Port 8794`：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\start.ps1 -Port 8794
```

首次运行会创建 `data\knowledge.sqlite3` 和 4 份合成笔记；已有 v0.1 数据库会自动增加集合、研究记录和向量缓存表，保留文档、版本、索引及历史，不重新播种已清空的库。迁移前可自行复制 SQLite 文件做备份。`.env` 可配置数据库、模型和 embedding 服务；启动脚本只读取白名单变量，不执行任意内容。

Linux/macOS：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
python -m venv "$TMPDIR/venv"
source "$TMPDIR/venv/bin/activate"
python -m pip install -r requirements.lock
python -m pip install --no-deps -e .
python -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
```

## 三分钟实际操作

1. 启动应用并打开 http://127.0.0.1:8792，在左侧“管理”创建“研究方法”集合并选中它。
2. 点“导入 TXT / MD”，选择 `examples/研究方法.md` 和 `examples/验收清单.txt`；也可以拖到左侧导入区域。确认整批文件与目标集合后导入。
3. 选择“本地检索”和“关键词 BM25”，搜索“研究闭环”。本地 BM25 直接检索已收录原文，不调用模型。检索范围可按知识集合或项目入口限制；查看真实原文、版本、SHA256、引用定位和动作耗时，研究记录自动保存。
4. 点“继续这次研究”，输入“有哪些步骤”。本地模式使用上一轮问题补全关键词；智能体模式会收到有界公开上下文。后端将文档和入口范围与上一轮取交集。Agent 和真实 embedding 都是可选配置。
5. 编辑“研究方法.md”并保存。旧研究仍保留原文，重新打开显示“文档已更新 / 引用已过期”；过期父记录不能继续注入旧证据。
6. 导出 Markdown 或 JSON；导出会再次复核引用。按原范围重新检索生成新记录，旧记录不会被覆盖。可以单独删除研究记录。
7. 首次启动自带四份合成示例文档（周复盘、学习卡片、周末项目、知识检索），无需先导入资料。选择“本地检索”和“关键词 BM25”，搜索“每周复盘 学习 知识卡片 RAG 检索 验收”，在结果中点“保存到阅读路径”，给路径命名、调整资料顺序，为每一步写下问题和可选阅读笔记。
8. 打开“阅读路径”，完成第一步后重启应用。再次打开该路径，点“继续阅读”会打开下一份未完成文档。点“导出 Markdown”可下载包含步骤、完成状态、问题、笔记和原文链接的阅读包。
9. 打开“来源阅读器”，在“原文阅读”中选中一段文字并点“制作复习卡”。填写一个便于回忆的问题；答案框会带入选中的原文，可改写成自己的答案。选择已有卡片集，或点“新建卡片集”命名后归入该集；再按需填写逗号分隔的标签并保存。卡片会记录来源标题、版本、段落 ID、字符位置和原文摘录。
10. 在检索结果的“原文证据”里点“保存到引文板”，选择或新建主题，并添加注释和标签。引文板支持调整顺序、识别重复引文，并导出带原文位置、上下文、来源链接和来源索引的 Markdown 学习包；该 Markdown 可直接打印为 PDF。
11. 点资料旁的“阅读”，选中一段文字后点“保存摘录”，选择已有主题或点“新建主题笔记”，写下个人批注并保存。打开“主题笔记”可整理不同来源的摘录、编辑批注、调整顺序；点摘录可回到保存版本中的原文位置。导出的 Markdown 会保留来源名称、版本、字符位置和链接。`examples/highlight_notebook/` 提供两份原创示例资料。
12. 在左侧勾选资料并点“从已选资料绘制主题脑图”。点主题核对支持原文，展开或收起子主题，并编辑、排序和删除节点；手动添加的主题会标记为“无来源支持”。脑图与视图会自动保存，可重新打开，并导出带引文的 Markdown 或 SVG。`examples/source_mindmap/` 提供 CC0 示例资料。

## 阅读重点制卡与卡片集复习

闪卡功能从顶部“闪卡复习”进入。可以在“来源阅读器”选中原文后制作复习卡，也可以在闪卡页右侧填写问题、答案、原文摘录和来源资料手动建卡；阅读路径关联及路径问题也可在此选择。阅读页选文建卡时，应用会自动保存所选资料、版本和字符范围，复习时可点来源链接回到对应原文位置。

新建卡片时，在“所属卡片集”中选择目标卡片集。点“新建卡片集”可创建新的名称；默认卡片集始终可用。闪卡页上方的卡片集筛选器会限制卡片列表、到期数量和“浏览全部卡片”的范围。选择“全部卡片集”可回到整个卡片库。新建卡片集和筛选不改变原文资料。

自测时先回忆问题，再点“显示答案”。检查答案和原文摘录后，选择“掌握”或“需要再看”；掌握状态和下次复习时间会保存，应用据此安排到期复习。可以点“只复习未掌握”集中练习尚未掌握的卡片，也可点“复习所有到期卡片”按日期复习。复习卡片中的来源链接会打开记录的资料及原文位置，必要时可核对上下文。

卡片、卡片集、自评结果、复习安排及来源定位保存在本机 SQLite 数据库。刷新页面或重启应用后，再打开“闪卡复习”，即可继续筛选和自测；从卡片点来源链接应回到原先选中的资料位置。迁移或换机前请按平常方式备份数据库文件。

## 从资料创建小测验

小测验适合在读完一段资料后立即检查理解。启动应用并打开要学习的资料，在原文中拖选一段或多段内容，点击“生成小测验”。在创建面板中确认测验名称和题目数量，再点击“创建并开始”；系统会根据选段生成题目和选项，并为每题保存资料版本、段落和字符范围。

创建后每次显示一道题。选择答案并点击“确认答案”后，可看到对错、正确答案、解析和所引用的原文；点击“定位到原文出处”会打开资料并高亮对应范围。点击“下一题”继续作答，完成最后一题后会自动提交，结果页显示得分和错题。错题卡片包含你的答案、正确答案、解析和原文出处，点击出处即可回到资料复习。

测验和作答结果保存在本机 SQLite 数据库。出处链接包含原资料版本及字符范围；资料更新后仍指向测验创建时引用的内容位置，便于核对原文。

在一个终端用工作区内的 SQLite 文件启动应用：

```bash
mkdir -p .tmp
KNOWLEDGE_DB="$PWD/.tmp/reading-quiz.sqlite3" python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8795
```

保持应用运行，在另一个终端执行示例资料的真实 HTTP 冒烟流程：

```bash
python3 scripts/smoke-reading-quiz.py --url http://127.0.0.1:8795
```

脚本会导入 `examples/研究方法.md`，创建小测验、提交一题正确答案和一题错误答案，并检查得分、错题及可打开的精确原文出处。应用使用 `.tmp/reading-quiz.sqlite3`，不会修改默认个人资料库；完成后可在启动应用的终端按 `Ctrl+C` 停止。

## 离线阅读包

启动应用后打开 http://127.0.0.1:8792，按以下步骤实际下载并打开阅读包。

1. 点击侧栏“导入文件”，选择 `examples/offline_reading_pack/` 中的“雨水花园的观察记录.md”和“社区档案的扫描复核.md”，在导入对话框中确认后导入。
2. 在资料列表勾选要带走的资料，点击“打包已选资料”。浏览器会下载 `离线阅读包.zip`。
3. 解压 ZIP，用浏览器打开解压目录中的 `index.html`。目录可搜索标题、切换资料和按章节跳转。每篇资料显示导入时间；正文中以 `[原文](https://...)`、`[来源](https://...)`、`[原文链接](https://...)` 或 `[来源链接](https://...)` 明确标注的地址会显示为来源链接，未记录时显示“来源地址未记录”。正文中保存的链接会保留，已保存在知识库中的图片与附件会随 ZIP 一并提供。

运行下面的端到端冒烟命令后，脚本会用临时 SQLite 数据库创建应用，通过实际 HTTP 路由导入示例资料并下载阅读包，解压后检查离线阅读器及资源。

```bash
python3 scripts/smoke_offline_reading_pack.py
```

雨水花园示例引用的现场照片未保存在知识库，阅读器会用中文说明该资源未包含，并保留正文中的图片链接以便联网访问。离线打包只读取已保存且当前用户有权使用的正文、本地图片和附件；不会联网抓取未保存资源，也不会绕过登录或付费限制。

## 阅读队列与进度

打开来源阅读器并向下阅读时，应用会自动保存当前段落位置。来源列表和阅读队列卡片会显示阅读进度；刷新页面或重新打开资料后，可从上次保存的位置继续。用“未读”筛选可集中查看尚未读完的资料，“标记本段已读”会更新已读进度。

要安排后续阅读，可在已保存资料旁选择“加入队列”，或在来源阅读器中点“加入稍后阅读”。打开顶部“阅读队列”查看个人清单；用条目上的“上移”和“下移”调整学习顺序，也可随时将不再需要的资料移出队列。点击资料标题或“继续阅读”，会在来源阅读器中打开该资料并定位到保存的段落，阅读进度会继续更新。

可以导入仓库示例 `examples/reading_notes/community-rainfall.md` 体验完整流程：打开资料并滚动到中间段落，确认进度更新后将资料加入队列；在队列中调整顺序，点“继续阅读”确认回到保存位置，再标记当前段落已读并查看进度变化。

可运行真实浏览器冒烟，脚本会通过浏览器将两份测试资料加入队列、调整顺序，从队列打开来源阅读器并保存位置，再次继续阅读确认恢复，同时检查队列中的阅读进度。以下命令将 Playwright Core、Chromium 和隔离数据库保存在 `$TMPDIR`，不会写入仓库目录。

```bash
export TMPDIR="${TMPDIR:-/tmp}"
npm install --prefix "$TMPDIR/reading-queue-browser" playwright-core
PLAYWRIGHT_BROWSERS_PATH="$TMPDIR/reading-queue-browser/browsers" node "$TMPDIR/reading-queue-browser/node_modules/playwright-core/cli.js" install chromium
```

在一个终端启动使用独立数据库的应用：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
KNOWLEDGE_DB="$TMPDIR/reading-queue-smoke.sqlite3" python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
```

在另一个终端运行浏览器冒烟：

```bash
export TMPDIR="${TMPDIR:-/tmp}"
PLAYWRIGHT_MODULE="$TMPDIR/reading-queue-browser/node_modules/playwright-core" PLAYWRIGHT_BROWSERS_PATH="$TMPDIR/reading-queue-browser/browsers" BASE_URL=http://127.0.0.1:8792 node scripts/smoke-reading-queue-browser.cjs
```

浏览器冒烟会操作真实阅读器，不需要模型服务。

首页的“最近阅读”会按最近打开时间列出资料，并显示最后阅读时间和保存位置。点击“继续阅读”可直接打开对应来源并定位到上次阅读段落；不再需要的条目可从最近阅读中移除，移除记录不会删除资料。打开任意资料并滚动一段距离后返回首页，即可看到它出现在列表顶部；重启应用后，最近阅读记录和继续位置仍会保存在本机数据库中。阅读队列用于安排之后要读的资料，最近阅读用于找回已经打开过的资料，两者可以分别使用。

真实浏览器冒烟会导入上述示例，检查打开、滚动、保存进度、重新打开后的定位恢复，以及来源搜索、下载和术语表入口。先安装 Playwright Core 和 Chromium，文件保存在仓库的 `.tmp/` 目录：

```bash
npm install --prefix .tmp/reading-progress-browser playwright-core
PLAYWRIGHT_BROWSERS_PATH=.tmp/reading-progress-browser/browsers node .tmp/reading-progress-browser/node_modules/playwright-core/cli.js install chromium
```

在一个终端启动使用独立数据库的应用，再在另一个终端运行浏览器冒烟。将 Playwright Core 路径和 Chromium 浏览器目录传给脚本，并使用对应的服务地址：

```bash
KNOWLEDGE_DB=.tmp/reading-progress-smoke.sqlite3 python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
```

```bash
PLAYWRIGHT_MODULE=./.tmp/reading-progress-browser/node_modules/playwright-core PLAYWRIGHT_BROWSERS_PATH=.tmp/reading-progress-browser/browsers BASE_URL=http://127.0.0.1:8792 node scripts/smoke-reading-progress-browser.cjs
```

浏览器冒烟会操作真实阅读器，不需要模型服务。

最近阅读的重启恢复与历史移除也可通过真实 Chromium 验证。该脚本会自行使用临时 SQLite 数据库启动应用，不需要另行启动服务。安装 Playwright Core 和 Chromium 后运行：

```bash
npm install --prefix .tmp/reading-history-browser playwright-core
PLAYWRIGHT_BROWSERS_PATH=.tmp/reading-history-browser/browsers node .tmp/reading-history-browser/node_modules/playwright-core/cli.js install chromium
PLAYWRIGHT_MODULE=./.tmp/reading-history-browser/node_modules/playwright-core PLAYWRIGHT_BROWSERS_PATH=.tmp/reading-history-browser/browsers node scripts/smoke-reading-history-browser.cjs
```

## 导出阅读学习记录

先打开资料阅读，使它出现在首页“最近阅读”中。可选填开始日期和结束日期，按最后阅读日期筛选，日期范围包含首尾两天；来源下拉框可保留“全部来源”，也可选一份资料。日期留空表示不限制该端。点击“导出 Markdown”后，浏览器会下载符合当前筛选条件的学习记录文件。

每条记录包含资料标题、可点击的资料链接、阅读进度和该资料关联的个人笔记。阅读进度依据已读段落计算，保存的阅读位置也会显示在记录中；点击资料链接可回到来源阅读器继续阅读。没有符合筛选条件的记录时，下载文件会说明当前无匹配记录。

## 收藏常用资料来源

在来源列表或打开资料阅读器后，点击“收藏来源”即可将资料加入个人收藏；再次点击可取消收藏。打开顶部“个人收藏”查看已收藏的资料，在“搜索收藏”框中按标题或来源 ID 查找，点击资料标题即可打开原始来源并继续阅读，或点击“移除”取消收藏。收藏数据保存在本机个人资料数据库中，只记录来源 ID，不会创建或复制来源正文；移除收藏也不会删除来源。

可以导入 `examples/研究方法.md`，在来源列表点击“收藏来源”，刷新应用后打开顶部“个人收藏”，搜索“研究方法”并点击结果，确认阅读器打开同一份来源。回到收藏页移除该条目后，搜索结果中不再显示它，而来源仍保留在资料列表中。也可以直接在来源阅读器中收藏或取消收藏。

真实浏览器冒烟会通过 HTTP API 在当前应用中创建临时资料，再操作来源列表和阅读器：收藏、刷新、搜索、从收藏页打开原文，并移除收藏。先按上一节安装 Playwright Core 与 Chromium；在一个终端启动使用独立数据库的应用，在另一个终端运行脚本：

```bash
KNOWLEDGE_DB=.tmp/source-favorites-smoke.sqlite3 python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
```

```bash
PLAYWRIGHT_MODULE=./.tmp/reading-progress-browser/node_modules/playwright-core PLAYWRIGHT_BROWSERS_PATH=.tmp/reading-progress-browser/browsers BASE_URL=http://127.0.0.1:8792 node scripts/smoke-source-favorites-browser.cjs
```

脚本会清理它创建的临时资料；冒烟不需要模型服务。

真实浏览器冒烟会创建临时资料，在知识导航页收藏，刷新应用后从个人收藏搜索并打开原始来源详情。先安装 Playwright Core 和 Chromium。

```bash
npm install --prefix .tmp/source-favorites-browser playwright-core
PLAYWRIGHT_BROWSERS_PATH=.tmp/source-favorites-browser/browsers node .tmp/source-favorites-browser/node_modules/playwright-core/cli.js install chromium
```

在一个终端启动使用独立数据库的应用，再在另一个终端运行浏览器冒烟。

```bash
KNOWLEDGE_DB=.tmp/source-favorites-smoke.sqlite3 python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8794
```

```bash
PLAYWRIGHT_BROWSERS_PATH=.tmp/source-favorites-browser/browsers PLAYWRIGHT_MODULE=./.tmp/source-favorites-browser/node_modules/playwright-core BASE_URL=http://127.0.0.1:8794 node scripts/smoke-source-favorites-browser.cjs
```

冒烟结束后会删除创建的临时资料和收藏。

使用配置的真实模型服务完整演练主题脑图，包括核对来源链接、保存后重开和检查 SVG / Markdown 导出：

```bash
python3 scripts/smoke-source-mindmap.py --no-browser
```

冒烟脚本会在隔离数据库中导入两个 CC0 来源，调用已配置的 OpenAI 兼容服务生成脑图，重启应用验证编辑持久化，并将两个导出文件写入 `artifacts/source-mindmap/`。需要模型地址和模型名称；支持 `MODEL_BASE_URL` / `MODEL_NAME` / `MODEL_API_KEY`，也支持 `OPENAI_BASE_URL` / `OPENAI_MODEL` / `OPENAI_API_KEY`。

## 双语阅读快速开始

双语阅读会保留已保存资料的原文，并按段落并排显示译文。先按上面的说明配置真实模型服务，再启动应用：

```bash
python -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
```

在侧栏导入 `examples/bilingual_reader/attention-and-the-shape-of-a-day.md`，打开这份资料并选择“双语阅读”。选择目标语言后可翻译全部段落，也可只勾选一段翻译；直接编辑译文并保存不会修改原文。用“导出 Markdown”下载带原文链接和段落编号的双语副本。若想实际检查模型调用、单段翻译、改译持久化和重启恢复，可运行：

```bash
python scripts/smoke-bilingual-reader.py
```

冒烟脚本在临时数据库启动真实应用，打开示例阅读页，调用已配置的 OpenAI 兼容模型，修改一段译文后重启并核对原文、来源链接和已保存译文。它会打开浏览器；无图形桌面的环境可加 `--no-browser`。支持 `MODEL_BASE_URL` / `MODEL_NAME` / `MODEL_API_KEY`，也支持 `OPENAI_BASE_URL` / `OPENAI_MODEL` / `OPENAI_API_KEY`。脚本需要可用的模型服务，不会使用模拟响应。

用隔离数据库演练这条流程（Linux/macOS，依赖安装完成后）：

```bash
KNOWLEDGE_DB=./data/knowledge-trails-demo.sqlite3 python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
```

打开 http://127.0.0.1:8792，按第 7–8 步用合成示例资料创建一条路径并记录问题、笔记。打开“闪卡复习”，从路径生成卡片并编辑答案；停止服务后用同一命令重启，确认卡片和来源链接仍在，复习到期卡片并评分，再下载 Markdown 或 CSV。重新启动后，评分、复习次数和下次到期时间仍保存在该数据库中。该库会自动播种上述四份合成示例文档。

![研究续问与引用过期提示](docs/screenshots/v02-research.jpg)

## 导入、集合与研究记录

- 导入只接受严格 UTF-8（允许 BOM）的 `.txt` / `.md`，每批 1–20 个、单文件 256 KiB、整批 2 MiB、正文最多 80000 字符；HTTP 请求最多 3 MiB。文件名不能包含路径分隔符、盘符或控制字符，且只作为数据库标题，永不写成磁盘路径。
- 整批先解码和校验，再在一个 SQLite 事务里写文档、分块及 FTS。任一校验或写入失败，整批不落库。同名文件创建独立文档，不覆盖已有内容。
- 集合支持创建、改名、删除；文档可在编辑器里移动集合。删除集合仅将资料归入“未归档”。集合与单独勾选的文档范围取交集，空范围始终为空。
- 搜索命中、未命中、模型/向量服务失败都保存服务器实际结果；客户端不能直接伪造研究快照。历史保存 query、实际 scope、引用、回答及公开动作摘要，不保存模型隐藏思维、API Key 或原始上游错误。
- 读取和导出历史时，在当前数据库快照中比对版本、哈希与原文。历史回答不会自动更新；任何旧引用都逐项标记过期。文档删除不删除研究记录。

主要接口：`/api/documents/import`、`/api/collections`、`/api/search`、`/api/research`、`/api/research/{id}/export?format=md|json`、`/api/trails`、`/api/trails/{id}/export.md`、`/api/flashcards`、`/api/flashcards/from-trail/{trail_id}`、`/api/flashcards/due`、`/api/flashcards/export.md|.csv`、`/api/quote-boards`、`/api/quote-boards/{id}/quotes`、`/api/quote-boards/{id}/export.md`、`/api/highlight-notebooks`、`/api/highlight-notebooks/{id}/excerpts`、`/api/highlight-notebooks/{id}/export.md`、`/api/source-mindmaps`、`/api/source-mindmaps/{id}/export.svg|export.md`。启动后的 `/docs` 可查看其余 API；批量导入的 JSON 结构是 `files: [{filename, content_base64}]`，可附 `collection_id`、`entry_ids`。

## 阅读时整理主题笔记

阅读来源时选中文字，点“保存摘录”，选择已有主题或“新建主题笔记”，写下个人批注并保存。可以把不同来源的段落归入同一主题。打开“主题笔记”后，可编辑批注、调整摘录顺序，点摘录回到保存版本中的原文位置，并下载 Markdown。笔记会保留来源名称、版本、字符位置和回源链接；重新打开来源时，已有摘录仍可查看，阅读进度也会继续从原位置恢复。

可用 `examples/highlight_notebook/` 中的两份原创资料体验完整流程。分别打开“社区树荫步行记录.md”和“街区树木养护交接.md”，各选中一段文字并保存到同一主题，填写不同批注。进入“主题笔记”调整两条摘录的先后顺序，点击每条摘录核对回源位置，再编辑批注、刷新页面检查保存结果，最后下载 Markdown 并核对摘录文字、来源和顺序。

运行下面的真实应用 HTTP 冒烟脚本，可在隔离数据库中启动应用并导入上述两份资料。脚本会检查摘录、批注、顺序、精确原文位置、Markdown 来源信息，以及保存笔记前后的阅读进度：

```bash
python3 scripts/smoke_highlight_notebook.py
```

## 多资料对照表

先在真实资料列表中勾选同一主题的两篇或更多资料，再打开“资料对照”创建表格。为表格命名后，可新增维度、重命名维度并调整顺序，例如用“结论”“数据”“优点”“风险”逐项比较。单元格可填写自己的摘要，也可从已保存的高亮摘录中选取内容；每条内容保留可点击的来源出处，点击后会打开对应资料并定位到原文位置。表格、单元格内容和维度顺序会保存，之后可再次打开继续整理。

实际体验时，将 `examples/cross_source_lookup/` 中的“湿地样点与数据复核.md”“档案扫描与版本溯源.md”“软件变更与测试记录.md”导入知识库，在资料列表中勾选这三篇并创建对照表。添加“结论”“证据”“风险”三个维度；分别打开资料并高亮相关原文，再回到表格将高亮加入对应单元格并补充摘要。点击每条出处，核对阅读器是否回到正确资料和引用位置；调整维度顺序后刷新页面，确认更改已保存。

运行下面的实跑冒烟脚本，可在隔离数据库中启动真实应用、导入三篇示例资料、从高亮摘录填充对照单元格，并检查维度排序、摘要保存和每条出处对应的资料版本与原文位置：

```bash
python3 scripts/smoke_source_comparison.py
```

## 并排阅读并保存对照笔记

打开“并排阅读”后，在左右两侧分别选择资料，再点击各自的原文段落。页面会分别保留左右摘录和出处。填写共同点、差异和个人判断后，可保存为一条对照笔记。笔记列表支持关键词检索、编辑和删除，每条笔记都提供左右两侧的原文定位链接。资料未变更时，应用重启后会按资料组合恢复两栏各自的阅读位置。

可以导入 `examples/comparison_reading/` 中的“项目组资料共享规则.md”和“平台资料访问规则.md”练习。选择两侧资料后，分别点击“撤销访问后的处理”相关段落。例如，共同点可写两份规则都要求撤销后停止未经授权的使用。差异可写项目组要求在 2 个工作日内删除本地副本并在下一次每日同步时清除缓存，平台则要求在 5 个工作日内删除本地副本并保留加密备份 30 日。个人判断可记录需要另行跟进本地副本的删除确认和备份到期清理。保存后可编辑或删除笔记，也可按关键词检索。点击笔记下的左右来源链接，分别检查资料标题和原文定位是否正确。刷新或重启应用后，可再次打开“并排阅读”并检索已保存的笔记。

真实浏览器冒烟会在隔离数据库中通过应用入口导入两份原创资料并创建三条对照笔记，核对每条笔记的双侧摘录及出处。重启后检索笔记、分别跳回两侧原文，并检查两栏的阅读位置恢复。运行以下命令启动冒烟验证。

```bash
python3 scripts/smoke_parallel_reading_browser.py
```

## 独立读书笔记

读书笔记用于逐条记录阅读想法。阅读时选中原文并点“写读书笔记”，补充旁注后保存。进入“读书笔记”页后，可按来源筛选、搜索摘录或旁注、编辑记录、删除记录，并从摘录返回原文位置；Markdown 导出会保留引用和来源信息。删除笔记会同时删除摘录与旁注。来源内容更新后，笔记仍会保留，若旧位置无法核实，页面会提示定位失效，不会跳到其他段落。主题笔记用于把多份资料中的摘录集中整理，读书笔记则按来源逐条回看。

可导入 `examples/reading_notes/` 中的两份原创资料体验：分别选中一段文字并保存不同旁注，在“读书笔记”页按来源筛选，再搜索旁注关键词；点击摘录回看原文，编辑一条旁注并刷新页面确认保存。删除另一条笔记后下载 Markdown，检查引用、个人想法与出处，并确认已删除记录未进入导出文件。

工作流测试会检查来源和关键词筛选、摘录与旁注编辑及重开、原文位置链接、来源变化后的摘录保留，以及删除记录不会进入 Markdown：

```bash
python3 -m pytest -q tests/test_reading_notes_workflow.py
```

## 阅读笔记主题摘要

在主导航打开“读书笔记”，勾选要整理的多条笔记，输入主题名并点“整理为学习摘要”。打开同级导航“学习摘要”可查看摘要；编辑摘要正文时，笔记摘录和旁注仍会保留各自的“打开原文”链接，点击即可返回对应资料。点“下载 Markdown”可导出带回源链接的摘要，便于分享和归档。

需要验证真实阅读器交互时，可用 Chromium 冒烟脚本实际检查选文、保存、筛选、搜索、原文定位、编辑、刷新、删除和 Markdown 导出。首次运行时将 Playwright 与 Chromium 保存在仓库的 `.tmp/` 目录：

```bash
npm install --prefix .tmp/reading-notes-browser playwright-core
PLAYWRIGHT_BROWSERS_PATH=.tmp/reading-notes-browser/browsers node .tmp/reading-notes-browser/node_modules/playwright-core/cli.js install chromium
```

在一个终端用独立数据库启动应用，再在另一个终端运行浏览器冒烟：

```bash
KNOWLEDGE_DB=.tmp/reading-notes-smoke.sqlite3 python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8794
```

```bash
PLAYWRIGHT_BROWSERS_PATH=.tmp/reading-notes-browser/browsers PLAYWRIGHT_MODULE=./.tmp/reading-notes-browser/node_modules/playwright-core node scripts/smoke-reading-notes-browser.cjs http://127.0.0.1:8794
```

## 跨资料查找原文

阅读任一资料时选中术语或短句，点“在其他资料中查找”，即可在侧栏查看其他来源中的精确原文及其前后文；可另外开启关键词检索，结果仍是来源原文片段，不会改写成模型结论。当前来源默认排除。范围可按左侧已勾选的项目入口筛选（只勾选一个入口即可限制到该项目），或限定到指定知识集合。点结果会在对应资料的阅读器中定位并高亮命中位置；点“返回原资料”后会恢复此前阅读位置。

可先在应用的“知识集合”中新建“证据链演练”，再将 `examples/cross_source_lookup/` 中的三份 Markdown 一并导入该集合。三份原创资料分别从湿地观测、档案数字化和软件变更复核讨论“证据链”，适合验证同一术语在不同语境中的原文及上下文。打开其中一份，选中“证据链”开始查找；再切换已勾选的项目入口和指定集合，点开另一份资料的匹配项，确认原文高亮后返回。

也可直接运行 HTTP 冒烟脚本。它会在仓库内临时目录创建隔离数据库、启动 Uvicorn、实际导入三份资料，并核对项目/集合筛选、原文片段、版本与字符偏移，以及指向阅读器的链接；结束后会清理临时服务和数据库。界面操作还可按上面的步骤检查高亮和返回后的阅读位置：

```bash
python3 scripts/smoke-cross-source-lookup.py
```

需要验证真实阅读器交互时，先安装 Playwright Core 和 Chromium，再用 `--browser` 运行完整冒烟。脚本会沿用上面实际导入的资料，在 Chromium 中打开当前资料、选中“证据链”、查找其他来源、验证项目入口和集合筛选、点击原文高亮，并检查返回后的阅读位置及无结果时修改查询词重试。依赖和浏览器文件都保存在仓库的 `.tmp/` 目录。

```bash
npm install --prefix .tmp/cross-source-playwright playwright-core
PLAYWRIGHT_BROWSERS_PATH=.tmp/cross-source-playwright/browsers PLAYWRIGHT_MODULE=.tmp/cross-source-playwright/node_modules/playwright-core node .tmp/cross-source-playwright/node_modules/playwright-core/cli.js install chromium
PLAYWRIGHT_BROWSERS_PATH=.tmp/cross-source-playwright/browsers PLAYWRIGHT_MODULE=.tmp/cross-source-playwright/node_modules/playwright-core python3 scripts/smoke-cross-source-lookup.py --browser
```

可以用两份代表性资料走一次真实 HTTP 冒烟流程，生成 `.tmp/quote-board-study-pack.md`：先在工作区启动隔离数据库，再运行脚本。脚本会打开首页、导入 `examples/quote-board/` 中的两份资料、检索并保存两段原文、添加注释和标签、调整顺序、检查重复检测并导出学习包。也可通过 `--output` 指定其他导出路径。

```bash
KNOWLEDGE_DB=.tmp/quote-board-smoke.sqlite3 python -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792
python scripts/quote_board_smoke.py
```

## 检索路径与真实向量服务

界面分别选择回答方式和召回方式：

| 选择 | 实际行为 |
|---|---|
| 本地 + BM25 | FTS5/中文双字词检索，展示原文；不调用外部服务 |
| 本地 + 混合 | 在原始范围内取 BM25 与真实向量候选，用 RRF 融合；仍只展示证据 |
| 智能体模式 + 任一种召回 | 模型控制 `search → read → final`；只有本轮实际读取的原文可作为引用 |

复制 `.env.example` 为 `.env`，按需填写：

```dotenv
MODEL_BASE_URL=http://127.0.0.1:8000/v1
MODEL_NAME=your-chat-model
MODEL_API_KEY=
MODEL_TIMEOUT=30
MODEL_MAX_STEPS=6
EMBEDDING_BASE_URL=http://127.0.0.1:8000/v1
EMBEDDING_NAME=your-embedding-model
EMBEDDING_API_KEY=
EMBEDDING_TIMEOUT=30
EMBEDDING_MIN_SIMILARITY=0.5
```

Windows 启动脚本只读取白名单变量，不执行 `.env`。手动启动或运行评测时请将所需变量设置到进程环境；Python 命令不自动加载 `.env`。

向量请求实际 POST 到 `EMBEDDING_BASE_URL + /embeddings`，输入 `model` 和 `input` 数组，解析带 `index` / `embedding` 的 `data`。范围外的资料不会送往向量服务。每批最多 16 个片段，单次范围最多 2000 个片段；向量缓存键包含端点/模型配置指纹、片段版本 ID 和正文摘要，编辑或删除文档同时清除旧片段缓存。查询向量每次真实请求。

混合模式取两路各最多 30 个候选，RRF 常数 60，最终最多 6 个片段。向量相似度阈值默认 0.5，可配置；这不是经过真实业务调优的阈值，需要用自己的标注集校准。未配置向量服务时明确标记 `path=bm25` 和回退原因；配置后请求失败则明确报错，不静默伪装成混合成功，也不会产生哈希或随机“语义向量”。目前未加入重排器。

智能体模型通过 `/chat/completions` 返回严格 JSON 动作；默认 6 步、最多 12 步，`final` 占一步。动作允许改写搜索词，不能改变范围。无引用答案由服务器替换为固定证据不足提示。工具轨迹保存实际检索路径、缓存命中、调用计数、模型及工具耗时；不保存隐藏思维。

### 核对引用与导出回答

结果标题下方的操作栏可将当前回答单独导出为 Markdown、打印版 HTML 或 JSON；单条回答导出不包含续问分支。研究树导出则以当前记录为根，包含该研究树中的问题、回答和引用，并在导出时重新核对引用状态；需要归档整段续问时使用研究树导出。引文板另有自己的 Markdown 学习包导出入口。

引用卡片显示来源标题、引用版本和原文摘录，点击标题可直接打开来源及对应引用位置；有上下文时可展开查看高亮和字符范围。卡片也可能显示召回通道排名、引用标识和摘要哈希。文档更新后仍有效或已过期的引用会分别标记，并保留相应状态说明。只有检索到引用或矛盾证据时才显示“查看原文证据”按钮；没有证据时按钮隐藏，侧栏提示检索命中后可在此核对引文。

### 将检索结果复制为答案卡

在现有搜索框输入问题、选好资料范围，在“回答格式”中选择“答案卡片（Markdown）”，再点击“检索知识”。答案卡会把本次问题、结论、来源文件名或标题、原文定位和证据摘录整理为 Markdown；摘录保留检索返回的原文，定位优先显示字符范围，缺少字符范围时使用段落标识，均不可用时明确显示“定位信息不可用”，不会猜测页码或章节。本地检索仍不调用模型，卡片中的结论不会因此变成模型归纳。

核对来源与摘录后，点击“复制 Markdown”，即可粘贴到工单、代码评审或项目文档中，连同问题和依据一起交给读者复核；若浏览器提示复制失败，可手动选中卡片内容并复制。这是当前检索结果的便捷复制方式，不替代上面的研究记录及研究树导出。没有匹配内容时，卡片会明确说明未检索到匹配内容、无匹配来源，不会补造结论或摘录；可调整问题或资料范围后重试。

通过 API 使用时，在现有 `/api/search` 请求中将 `output_format` 设为 `answer_card`，响应会增加 `answer_card_markdown` 字段；不设置时保持原有结果格式。

可先导入 `examples/source_cards/` 中的四份示例资料（不导入该目录的 `README.md`），将检索范围限定为这些资料，选择本地检索和关键词 BM25。搜索“样本交接”查看多来源证据，或搜索“探头校准”核对同一来源的多段摘录；使用这些资料中不存在的独立查询词可验证无匹配提示。`纸本巡查摘录_页码缺失.md` 用于提醒读者区分应用中的字符定位与原资料缺失的页码，不能用它模拟应用内定位失效。按上文完成依赖安装后，在仓库根目录运行答案卡冒烟验证：

```bash
python scripts/smoke_knowledge_source_cards.py
```

## 研究续问的边界

“继续这次研究”会显式带上 `parent_research_id`。后端重新核对父引用，再注入上一轮最多 400 字的问题、1200 字的回答和 3 个各 180 字的引用摘要。缩小范围时清空旧回答，只保留范围内引用；本轮仍必须重新执行 `search` 和 `read` 才能生成有效引用。历史仅直接读取一层，不递归塞入所有对话。

本地续问是确定性的“当前问题 + 上一轮问题前 180 字”关键词查询；智能体续问会把公开上下文实际发给模型。这里实现的是用户显式选择的持久研究上下文，不宣称自动长期记忆、用户画像或跨任务自主记忆检索。

## 可复现评测

```powershell
.\.venv\Scripts\python.exe -m navigator.evaluate --mode all --output evals/results/latest.json
```

评测在临时 SQLite 库中运行生产检索 API，使用 `evals/golden.json` 的 10 份人工合成资料和 20 道题；不会改动个人资料库。15 道有答案题包括近似标题、集合过滤与语义改写；5 道无答案题包括未知词和范围隔离。

2026-11-06 本机实际结果见 `evals/results/bm25-v02.json`：

| 指标 | BM25 基线 |
|---|---:|
| 来源命中率 Hit@6 | 14/15 = 0.9333 |
| 平均倒数排名 MRR@6 | 0.9333 |
| 段落召回率 Recall@6 | 14/15 = 0.9333 |
| 范围泄漏 | 0 |
| 无答案拒答 | 5/5 = 1.0 |
| API 错误 | 0 |

语义改写题 q15 未命中，保留在结果中。由于未配置真实向量服务，混合候选模式标为“已跳过”，没有生成效果指标。配置真实服务后，同一命令会单独计算混合召回指标，并与 BM25 区分。报告包含逐例结果、K/分母、语料哈希、代码修订版本、环境、p50/p95 耗时和实际召回路径；延迟仅代表本机串行小语料实验，不是生产性能声明。

## 验证

在仓库根目录安装测试依赖后，可按持续集成（CI）的 Python 与 Node 检查顺序运行。

### Windows PowerShell

```powershell
& .\.venv\Scripts\python.exe -m pip install -r requirements-dev.lock
& .\.venv\Scripts\python.exe -m pip install --no-deps -e .
& .\.venv\Scripts\python.exe -m pytest -q
& .\.venv\Scripts\python.exe scripts\check_test_floor.py --minimum 150
```

只安装测试依赖并运行完整 Python 单测（不含测试数量门槛、Node/UI、评测和 Docker Compose 检查）可用：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\test.ps1
```

`run_test_shard.py` 必须同时传入从 1 开始的 `--shard` 和 `--total`；它会按 `tests/test_*.py` 的测试数量平衡文件，CI 使用 4 个分片。运行单个分片：

```powershell
& .\.venv\Scripts\python.exe scripts\run_test_shard.py --shard 1 --total 4
```

上述 `.venv` 由安装脚本使用 Python 3.12 创建。要在 Windows 分别复现 CI 的 Python 3.11 和 3.12 全部四个分片，先安装两个版本及 `py` 启动器，再运行以下命令。验收环境放在 `$env:TMPDIR` 下的专用临时子目录；未设置时回退到系统临时目录。任一步失败时保留失败码并退出：

```powershell
$testTempBase = $env:TMPDIR
if (-not $testTempBase) { $testTempBase = [System.IO.Path]::GetTempPath() }
$testRoot = Join-Path $testTempBase ('knowledge-ci-' + [guid]::NewGuid().ToString('N'))
foreach ($pythonVersion in @('3.11', '3.12')) {
    $testVenv = Join-Path $testRoot "venv-$pythonVersion"
    py "-$pythonVersion" -m venv $testVenv
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    $testPython = Join-Path $testVenv 'Scripts\python.exe'
    & $testPython -m pip install -r requirements-dev.lock
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    & $testPython -m pip install --no-deps -e .
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    foreach ($shard in 1..4) {
        & $testPython scripts\run_test_shard.py --shard $shard --total 4
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
    & $testPython scripts\check_test_floor.py --minimum 150
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
```

Node.js 22 检查是可选的 UI 验证，项目脚本不会安装 Node.js：

```powershell
node --check navigator/static/app.js
node --check navigator/static/concept-map.js
node --check navigator/static/source-mindmap.js
node --check navigator/static/source-glossary.js
node --test tests/ui_races.cjs
node scripts/check_ui_test_floor.cjs 20
& .\.venv\Scripts\python.exe -m navigator.evaluate --dataset benchmarks\golden_100\dataset.json --mode offline --check-golden --output evals\results\golden-100-offline.json
```

### Linux/macOS

```bash
python -m pip install -r requirements-dev.lock
python -m pip install --no-deps -e .
python -m pytest -q
python scripts/check_test_floor.py --minimum 150
node --check navigator/static/app.js
node --check navigator/static/concept-map.js
node --check navigator/static/source-mindmap.js
node --check navigator/static/source-glossary.js
node --test tests/ui_races.cjs
node scripts/check_ui_test_floor.cjs 20
python -m navigator.evaluate --dataset benchmarks/golden_100/dataset.json --mode offline --check-golden --output evals/results/golden-100-offline.json
```

单个测试分片的命令为 `python scripts/run_test_shard.py --shard 1 --total 4`；CI 会在 Windows/Ubuntu 与 Python 3.11/3.12 上运行全部 4 个分片，并检查测试数量至少为 150。Ubuntu + Python 3.12 的第 1 个分片还会运行下列关键冒烟：

```bash
python scripts/smoke_highlight_notebook.py
python scripts/smoke_answer_citations.py
python scripts/smoke_knowledge_source_cards.py
```

完整 CI 还包括 Docker Compose 构建及健康检查，需要本机已安装 Docker Compose。远程必需检查的结果以 GitHub Actions 中对应提交 SHA 的状态为准。

## 冒烟验证

按上文安装依赖后，在仓库根目录运行知识检索恢复冒烟：

```bash
python scripts/smoke_knowledge_ci_recovery.py
```

该脚本创建临时 Markdown 和隔离 SQLite，自动启动本地 Uvicorn，通过真实 HTTP 导入和 `/api/search` 入口执行限定资料范围的本地 BM25 检索。它核对命中引用的字符位置与原文一致、无匹配时返回提示且没有引用、两次检索均未调用模型，并比较临时源文件前后的 SHA256，确认输入文件未被修改。结束后会停止服务并清理临时目录，无需预先启动应用。

下列 HTTP/SQLite 冒烟可在 Windows PowerShell 中集中运行：

```powershell
& .\.venv\Scripts\python.exe scripts\smoke_knowledge_ci_recovery.py
& .\.venv\Scripts\python.exe scripts\smoke_highlight_notebook.py
& .\.venv\Scripts\python.exe scripts\smoke_answer_citations.py
& .\.venv\Scripts\python.exe scripts\smoke_knowledge_source_cards.py
& .\.venv\Scripts\python.exe scripts\smoke_current_head_ci_recovery.py
& .\.venv\Scripts\python.exe scripts\smoke_reading_export.py
& .\.venv\Scripts\python.exe scripts\smoke_offline_reading_pack.py
```

这些脚本会使用临时目录或隔离 SQLite，通常不会改动默认的 `data\knowledge.sqlite3`。它们验证高亮笔记、引用校验、答案卡、跨资料出处、阅读记录导出和离线阅读包；需要浏览器的冒烟另需 Node.js、`playwright-core` 和 Chromium。各功能的浏览器命令仍见前文对应小节。

## 代码与边界

- `store.py`：事务、兼容迁移、集合、历史与向量缓存。
- `retrieval.py`：范围内 BM25、真实向量嵌入 HTTP、稳定余弦、RRF。
- `agent.py` / `protocol.py`：有界工具循环与引用/入口验证。
- `importing.py` / `exporting.py`：严格文本导入和带实时过期状态的导出。
- `evaluate.py` / `evals/golden.json`：可复现评测与逐例结果。
- `static/`：文件选择/拖放、集合、续问、研究记录、阅读路径、闪卡复习与导出。
- `quote_board.py`：引文板持久化、来源上下文、标签/顺序、重复检测和 Markdown 学习包导出。

当前为单人本地应用，无多用户鉴权、PDF/Word 解析、向量数据库服务或生产规模性能验收。引用校验保证来源和版本，不自动证明回答语义正确。没有运行真实外部模型效果评测。

来源、适配边界和许可证见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；新增代码 MIT，`navigator/protocol.py` 保留 Mulan PSL v2。项目未携带原平台数据、认证、私有依赖或 Git 历史。

## 相关个人项目

- [Warehouse Modeling Agent](https://github.com/zhyzx35607/warehouse-modeling-agent) — LangGraph 数仓分层建模、SQL 编译校验与本地 CSV 实验室
- [Knowledge Navigator Agent](https://github.com/zhyzx35607/knowledge-navigator-agent) — 有界搜索/阅读工具、SQLite FTS5 + 混合召回与实时过期引用核验
- [Report Workbench Agent](https://github.com/zhyzx35607/report-workbench-agent) — 确定性 CSV 统计/图表、多模板批次队列、SSE 进度与可追溯报告导出
- [TraceForge](https://github.com/zhyzx35607/TraceForge) — 证据驱动的代码故障调查、SHA-256 审批绑定补丁与隔离回归验证工作台
