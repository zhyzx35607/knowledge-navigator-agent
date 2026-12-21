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

# Windows ZIP 笔记恢复回归（2026-12-21）

CI 失败作业均指向提交 `a1cbce1d9456bd6092f53f0a1edb94563f7f56af`。匿名 Actions run/job API 返回了两个 job 的具体链接、同一 `head_sha` 及步骤结论：Python 3.11 的 job `156445002552` 和 Python 3.12 的 job `156445012421` 均在 `Run python -m pytest -q` 以失败结束，后续步骤被跳过。匿名日志下载接口返回 403（公共 API rate limit 已耗尽），当前环境没有 GitHub 登录凭证；因此未取得完整原始日志，两个作业各自首个有效异常仍未确认。不能把本地模拟等同于 Windows runner 复现。

- 3.11 作业：https://github.com/zhyzx35607/knowledge-navigator-agent/actions/runs/50699544196/job/156445002552
- 3.12 作业：https://github.com/zhyzx35607/knowledge-navigator-agent/actions/runs/50699547733/job/156445012421
- 修复前：Linux / CPython 3.11.18 与 3.12.3 的 Windows ZIP 分隔符模拟可复现反斜杠成员名经过 `ZipInfo.filename` 规范化后绕过安全校验；这不是 Windows runner 原始日志，也不代表整套 Windows pytest 结果。
- 修复：导入校验使用 `ZipInfo.orig_filename` 检查 ZIP 中的原始成员名，并增加模拟 Windows 分隔符的回归测试。修复后的 Python 3.12.3 定向结果为 31 passed、1 warning（Linux）；Python 3.11 和完整 CI 结果需以本轮后续验证及同一提交的 Actions 结果为准。
- `scripts/smoke_knowledge_windows_recovery.py` 使用临时中文笔记、正式 Uvicorn 入口和真实 HTTP，验证笔记正文、已有相对链接的目标版本与锚点正文，并比较导入前后的源 Markdown 快照；Windows 的 Python 3.11/3.12 CI 作业均运行此冒烟。它不是完整浏览器 UI 测试。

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
