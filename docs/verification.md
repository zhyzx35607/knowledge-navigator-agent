# 阅读记录 Markdown 导出验证（2026-12-11）

通过隔离的本地应用和 SQLite 数据库，以 HTTP 创建资料、打开阅读记录、保存进度及个人笔记，再按阅读日期和来源导出 Markdown。验证了标题、可点击来源链接、67%（2/3段）进度、摘录与个人笔记；另一来源和日期范围外记录均未出现在导出中。

- `python3 -m pytest -q tests/test_reading_export_workflow.py`：1 passed。
- `node --test tests/ui_races.cjs`：32 passed，0 failed。
- `python3 scripts/smoke_reading_export.py --output .tmp/reading-export-validation/learning-record.md`：通过真实 HTTP/SQLite 读写与日期、来源筛选；生成文件：`.tmp/reading-export-validation/learning-record.md`。
- `gitleaks protect --staged --redact --no-banner`：未发现密钥。导出使用合成资料和回环来源链接，保留文件位于 Git 忽略的 `.tmp/` 目录。

# CI 恢复与资料阅读回放（2026-12-16）

当前工作流保留 `push` 与 `pull_request` 触发、Linux/Windows × Python 3.11/3.12 矩阵、全部测试断言、测试数量门槛、离线评测和 Compose 门禁。pytest 在每个 OS/Python 组合内分为 4 片，`fail-fast` 关闭；测试与 Compose 作业均限制 6 分钟。高亮笔记冒烟仍在 Ubuntu/Python 3.12 运行一次。分片完整覆盖收集到的测试，不降低测试门槛。

可核验的代码差异：`git show a4b1f7b -- tests/test_reading_quiz_workflow.py tests/test_flashcard_workflow.py scripts/smoke-reading-quiz.py` 展示小测验精确引文区间、来源回链与上下文断言，以及空响应不再被当作 JSON 解析。`git show ce393f9 -- .github/workflows/tests.yml scripts/run_pytest_shard.py` 展示此前分片实现；本轮工作流再次启用 `scripts/run_pytest_shard.py`，四片合计运行完整收集集，不删除测试、断言或检查。评测记录差异可用 `git diff 426bc5a a4b1f7b -- evals/results/golden-100-offline.json` 查看；其稳定指标为 BM25 Hit@6 `0.8125`、Graph `0.5625`、BM25+Graph `1.0`，各模式 scope leak 与错误数均为 0。大部分文本变化是计时、时间戳、revision 和 dirty 元数据，不应解读为指标回归。

本轮核对目标 head 为 `680f682d1f2671034e0e6f8c430a6913af542a80`。该 head 的 Actions 原始 job 日志未能读取：本地 `gh auth status` 显示未登录，匿名 GitHub API 返回 403（rate limit），Actions 页面请求超时。因此没有把 CP1252 独立复现当作 CI 根因证据，也不宣称已检查到对应失败堆栈。可复现的本地结构性风险是未分片的 `python -m pytest -q` 单独耗时已达 302.66 秒（223 passed）；此前该完整命令在较慢环境记录为 401.61 秒，超过 6 分钟。为给依赖安装及后续工作流检查留出时间，恢复四分片全量执行和每个 job 的六分钟上限。该本地耗时证据不替代未取得的远程失败日志。

资料阅读 HTTP 回放命令：

- 服务：`KNOWLEDGE_DB=.tmp/reading-quiz.sqlite3 .tmp/ci-venv/bin/python -m uvicorn navigator.main:app --host 127.0.0.1 --port 8795`
- 回放：`.tmp/ci-venv/bin/python scripts/smoke-reading-quiz.py --url http://127.0.0.1:8795`
- 通过条件：正确/错误作答得分 50；错题引文字符区间与示例原文一致；精确来源链接可打开。记录结果时脱敏资料与测验 ID、来源 URL 查询值及原文。

此前未分片完整工作流门禁的本地记录（Ubuntu/Linux、Python 3.12，PATH 指向 `.tmp/ci-venv/bin`）：

- `python -m pytest -q`：223 passed，1 条 Starlette/httpx 弃用警告，401.61 秒。
- `python scripts/smoke_highlight_notebook.py`：通过。`python scripts/check_test_floor.py --minimum 150`：223 收集项，达到门槛。
- 四条 `node --check`：全部通过；`node --test tests/ui_races.cjs`：32 passed；`node scripts/check_ui_test_floor.cjs 20`：32 项，达到门槛。
- 工作流离线评测命令 `python -m navigator.evaluate --dataset benchmarks/golden_100/dataset.json --mode offline --check-golden --output evals/results/golden-100-offline.json`：通过，三种模式各 100 例；BM25 Hit@6 `0.8125`、Graph `0.5625`、BM25+Graph `1.0`，所有模式错误数与 scope leak 均为 0。
- `docker compose build`、`docker compose up -d`、工作流健康检查 Python 命令及 `docker compose down --remove-orphans -v`：通过；健康接口返回 200/`ok`，容器、卷和网络已清理。Docker 提示本机未安装 buildx，但 build 成功。
- 真实 HTTP 小测验：使用前述隔离数据库与服务命令运行 `.tmp/ci-venv/bin/python scripts/smoke-reading-quiz.py --url http://127.0.0.1:8795`。脱敏输出为“通过；得分 50；错题出处链接已验证”，资料/测验 ID、URL 查询参数和原文均未保留在结果中。
- `git diff --check`：通过；`gitleaks detect --source . --no-git --redact --no-banner`：全仓扫描未发现泄漏。暂存后另运行 `gitleaks protect --staged --redact --no-banner`。远程 Actions 和必需检查尚待推送后确认；在取得状态前不宣称远程 CI 全绿。

# 阅读进度浏览器冒烟（2026-12-09）

使用独立数据库启动本地应用，并通过真实 headless Chromium 操作仓库示例 `examples/reading_notes/community-rainfall.md`。浏览器实际滚动到 `p0002` 并显式保存；关闭后重新打开，恢复提示及阅读器顶部可见段落都为 `p0002`。接口确认已读进度为 14%；未读筛选保留未完成来源并排除全部已读的对照来源。脚本运行后删除导入的冒烟资料。

- 应用：`KNOWLEDGE_DB=.tmp/reading-progress-smoke-round2.sqlite3 python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792`
- 浏览器：`PLAYWRIGHT_MODULE=./.tmp/reading-progress-browser/node_modules/playwright-core PLAYWRIGHT_EXECUTABLE_PATH=/root/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome BASE_URL=http://127.0.0.1:8792 node scripts/smoke-reading-progress-browser.cjs`
- 结果：通过，输出 `阅读进度浏览器冒烟通过：仓库雨量示例保存并恢复到 p0002（14%），未读筛选保留未完成来源并排除已读来源。`

# v0.2 本地验证记录

日期：2026-11-06，Windows / Python 3.12。以下来自实际运行。

- `.venv\Scripts\python.exe -m pytest -q`：71 passed，1条已有Starlette/httpx弃用警告；10.72秒。
- `node --check navigator/static/app.js`：通过。
- `node --test tests/ui_races.cjs`：4 passed。覆盖历史乱序响应、搜索与历史竞争、过期记录文本渲染、文件拖放进入导入审阅。
- `python -m navigator.evaluate --output evals/results/bm25-v02.json`：20题，BM25 Hit@6/MRR@6/SectionRecall@6均0.9333；范围泄漏0；5条无答案拒答全部通过；API错误0。语义改写q15保留未命中。真实embedding未配置，hybrid skipped。
- 评测p50/p95、语料哈希、代码revision和逐例结果见JSON。工作区改动尚未提交时revision仅表示基准提交；不能将其当成新代码已发布的证据。
- Edge真实操作：创建集合；通过文件选择器一次选择并导入examples两文件；按集合搜索“研究闭环”；自动保存研究；显式续问“有哪些步骤”，显示上一轮公开上下文和范围；编辑原文后显示3条引用已过期；下载Markdown且文件中包含“存在过期引用，请重新检索”。
- 浏览器截图：`docs/screenshots/v02-research.jpg`。全页截图接口超时，保存的是实际可见页面截图。
- 预览端口8794，数据库 `data/preview-v02.sqlite3`，含本次合成演示资料；默认启动端口仍8792、默认库仍data/knowledge.sqlite3。

后端新增回归包含旧库幂等迁移、导入编码/数量/字节/请求上限、事务写入故障回滚、集合生命周期与范围交集、旧客户端保存保留集合、历史跨重启/删除/导出、续问上下文范围隔离与过期拒绝、真实embedding HTTP契约的MockTransport测试、版本/模型缓存隔离、候选版本竞态与数值稳定。

模型和向量接口测试用明确的MockTransport；没有联网进行真实模型/向量效果评测。生产默认BM25，混合模式无配置时明确报告BM25。远程CI状态以Actions为准。
