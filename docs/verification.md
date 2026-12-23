# Windows 检索分片 CI 红灯复盘（2026-12-23）

## 原始失败证据

本轮修复对应的原始 GitHub Actions 运行如下：

- 运行编号：`255`；run ID：`51210602978`；`head_sha`：`a6a236bd0db1c8fd767de38b538b174b4f090065`。
- 运行链接：`https://github.com/zhyzx35607/knowledge-navigator-agent/actions/runs/51210602978`。
- 失败的 Windows 分片：Python 3.11 的 shard 1/2/3/4 分别为 job `158176005730`、`158176005552`、`158176005419`、`158176005604`；Python 3.12 的 shard 1/2/3/4 分别为 job `158176005489`、`158176005596`、`158176005916`、`158176005743`。

当时 `gh auth status` 显示未登录，匿名 GitHub REST/job-log 接口返回 HTTP 403，因此无法下载完整 job log。下述首个异常是**代码审计和最小复现证实的异常，不是不可访问完整日志的摘录**。

## 首个有效异常与复现

`scripts/run_test_shard.py` 在启动 pytest 前直接打印中文诊断文本。Windows 将 stdout 重定向到文件时使用系统代码页；在 `cp1252` 等非 UTF-8 代码页下，中文打印会先于测试执行失败。PowerShell 最小复现命令：

```powershell
$env:PYTHONIOENCODING = 'cp1252'
$shardLog = Join-Path $env:TEMP 'knowledge-shard.txt'
py -3.12 -c "print('运行测试分片 1/4：1 个测试')" > $shardLog
```

有效异常为：`UnicodeEncodeError: 'charmap' codec can't encode characters in position 0-5: character maps to <undefined>`。等价的本地 Bash 复现为：

```bash
PYTHONIOENCODING=cp1252 python -c "print('运行测试分片 1/4：1 个测试')" > /tmp/knowledge-shard.txt
```

## 根因分类与修复

- **业务问题：未发现。** BM25 检索、范围限制、引用校验和测试断言均没有显示为失败原因。
- **路径问题：未发现。** 工作目录、`tests/test_*.py` 收集和四分片平衡逻辑正常；本地四个分片均能收集并执行测试。
- **环境问题：已证实。** Windows 重定向 stdout 的系统代码页不能编码分片脚本的中文诊断输出，导致 pytest 尚未开始便退出。

修复仅保留在 `scripts/run_test_shard.py`：将缺失测试文件、空分片和分片进度三类诊断输出改为 ASCII。没有删除测试、缩减分片、排除 Windows、修改业务检索或修改工作流。

## 本地复验

在 Python 3.12.3 的 `.venv` 中按 `.github/workflows/tests.yml` 的命令顺序完成复验：

- 四个分片：`75 + 57 + 56 + 56 = 244 passed`；`python scripts/check_test_floor.py --minimum 150` 通过（`244 >= 150`）。
- Ubuntu + Python 3.12 条件步骤：三个 Python 冒烟均通过；四个 `node --check` 均通过；`node --test tests/ui_races.cjs` 为 `35 passed`；UI floor `35 >= 20` 通过。
- 离线 golden 评测完成，BM25、graph、bm25_graph 三种模式均 `status=completed` 且 `error_count=0`；专项 `python scripts/smoke_knowledge_ci_recovery.py` 通过（引用、无匹配提示和输入未修改均通过）。
- Compose 工作流的 `docker compose build`、`docker compose up -d`、健康检查和 `docker compose down --remove-orphans -v` 已全绿。首次启动曾被宿主机已有的 nginx/SillyTavern 占用 `8000`，这是外部环境冲突；临时停止外部服务后用完全相同命令复跑成功，并已恢复外部服务。
- 脱敏/密钥检查通过：扫描 227 个文件，0 个禁用文件、0 个敏感/密钥命中。

最终提交对应的 GitHub Actions 完整运行链接以推送后实际返回的 run 为准；交付回复会同时给出最终提交 SHA、直接 run URL 和本地复验结果，避免用历史运行替代最终提交状态。

# 阅读记录 Markdown 导出验证（2026-12-11）

通过隔离的本地应用和 SQLite 数据库，以 HTTP 创建资料、打开阅读记录、保存进度及个人笔记，再按阅读日期和来源导出 Markdown。验证了标题、可点击来源链接、67%（2/3段）进度、摘录与个人笔记；另一来源和日期范围外记录均未出现在导出中。

- `python3 -m pytest -q tests/test_reading_export_workflow.py`：1 passed。
- `node --test tests/ui_races.cjs`：32 passed，0 failed。
- `python3 scripts/smoke_reading_export.py --output .tmp/reading-export-validation/learning-record.md`：通过真实 HTTP/SQLite 读写与日期、来源筛选；生成文件：`.tmp/reading-export-validation/learning-record.md`。
- `gitleaks protect --staged --redact --no-banner`：未发现密钥。导出使用合成资料和回环来源链接，保留文件位于 Git 忽略的 `.tmp/` 目录。

# 阅读进度浏览器冒烟（2026-12-09）

使用独立数据库启动本地应用，并通过真实 headless Chromium 操作仓库示例 `examples/reading_notes/community-rainfall.md`。浏览器实际滚动到 `p0002` 并显式保存；关闭后重新打开，恢复提示及阅读器顶部可见段落都为 `p0002`。接口确认已读进度为 14%；未读筛选保留未完成来源并排除全部已读的对照来源。脚本运行后删除导入的冒烟资料。

- 应用：`KNOWLEDGE_DB=.tmp/reading-progress-smoke-round2.sqlite3 python3 -m uvicorn navigator.main:app --host 127.0.0.1 --port 8792`
- 浏览器：`PLAYWRIGHT_MODULE=./.tmp/reading-progress-browser/node_modules/playwright-core PLAYWRIGHT_EXECUTABLE_PATH=/root/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome BASE_URL=http://127.0.0.1:8792 node scripts/smoke-reading-progress-browser.cjs`
- 结果：通过，输出 `阅读进度浏览器冒烟通过：仓库雨量示例保存并恢复到 p0002（14%），未读筛选保留未完成来源并排除已读来源。`

# Windows CI 字符编码回归（2026-12-08）

公开 CI 注解确认 Windows Python 3.11 的 pytest 进程以退出码 1 结束，Python 3.12 作业随后被 fail-fast 取消。匿名 job log 下载接口返回 403，注解未包含 pytest 输出。比较阅读帮助文本测试通过 `subprocess` 捕获中文输出；Windows 标准输出被重定向时会使用系统代码页，非 UTF-8 代码页无法编码帮助文本，导致测试子进程异常退出。使用 `PYTHONIOENCODING=cp1252` 可复现该失败。

测试现显式让子进程以 UTF-8 输出，并用 UTF-8 解码捕获内容，避免结果受 Windows 系统代码页影响。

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
