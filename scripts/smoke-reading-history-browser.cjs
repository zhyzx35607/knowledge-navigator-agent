#!/usr/bin/env node
"use strict";

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const net = require("node:net");
const path = require("node:path");

const root = path.resolve(__dirname, "..");

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}

function report(message) {
  process.stdout.write(`${message}\n`);
}

async function responseJson(response, message, expectedStatus = 200) {
  requireValue(response.status() === expectedStatus, `${message}：HTTP ${response.status()}`);
  return response.json();
}

async function reservePort() {
  const server = net.createServer();
  await new Promise((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", resolve);
  });
  const { port } = server.address();
  await new Promise((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  return port;
}

async function startApp(database, port) {
  const environment = {
    ...process.env,
    KNOWLEDGE_DB: database,
    PYTHONDONTWRITEBYTECODE: "1",
  };
  const child = spawn(process.env.PYTHON || "python3", [
    "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
    "--port", String(port), "--log-level", "warning",
  ], { cwd: root, env: environment, stdio: ["ignore", "pipe", "pipe"] });
  let logs = "";
  child.stdout.on("data", chunk => { logs = `${logs}${chunk}`.slice(-6000); });
  child.stderr.on("data", chunk => { logs = `${logs}${chunk}`.slice(-6000); });
  child.smokeLogs = () => logs;

  const baseUrl = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) {
      throw new Error(`Uvicorn 在健康检查通过前退出：${child.smokeLogs()}`);
    }
    try {
      const response = await fetch(`${baseUrl}/api/health`);
      if (response.ok && (await response.json()).status === "ok") return child;
    } catch {}
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  await stopApp(child);
  throw new Error(`等待知径应用健康检查超时：${child.smokeLogs()}`);
}

async function stopApp(child) {
  if (!child || child.exitCode !== null) return;
  child.kill("SIGTERM");
  await Promise.race([
    new Promise(resolve => child.once("exit", resolve)),
    new Promise(resolve => setTimeout(resolve, 10000)),
  ]);
  if (child.exitCode === null) {
    child.kill("SIGKILL");
    await new Promise(resolve => child.once("exit", resolve));
  }
}

async function scrollToParagraph(page, paragraphId) {
  const body = page.locator("#reading-body");
  const paragraph = body.locator(`[data-paragraph-id="${paragraphId}"]`);
  await paragraph.waitFor({ state: "attached" });
  await body.evaluate((bodyElement, expected) => {
    const target = bodyElement.querySelector(`[data-paragraph-id="${expected}"]`);
    const bodyTop = bodyElement.getBoundingClientRect().top + 8;
    bodyElement.scrollTop += target.getBoundingClientRect().top - bodyTop;
  }, paragraphId);
  await page.waitForTimeout(100);
  const position = await body.evaluate((bodyElement, expected) => {
    const bodyTop = bodyElement.getBoundingClientRect().top + 8;
    const paragraphs = [...bodyElement.querySelectorAll("[data-paragraph-id]")];
    const visible = paragraphs.find(item => item.getBoundingClientRect().bottom > bodyTop);
    const target = paragraphs.find(item => item.dataset.paragraphId === expected);
    return {
      expected,
      visible: visible?.dataset.paragraphId,
      scrollTop: bodyElement.scrollTop,
      scrollHeight: bodyElement.scrollHeight,
      clientHeight: bodyElement.clientHeight,
      targetTop: target?.getBoundingClientRect().top,
      bodyTop,
      targetBottom: target?.getBoundingClientRect().bottom,
    };
  }, paragraphId);
  requireValue(position.visible === paragraphId,
    `滚动未到达 ${paragraphId}，实际位置：${JSON.stringify(position)}`);
}

async function visibleParagraph(page) {
  return page.locator("#reading-body").evaluate(body => {
    const top = body.getBoundingClientRect().top + 8;
    return [...body.querySelectorAll("[data-paragraph-id]")]
      .find(item => item.getBoundingClientRect().bottom > top)?.dataset.paragraphId;
  });
}

async function run() {
  let playwright;
  try {
    const modulePath = process.env.PLAYWRIGHT_MODULE || "playwright-core";
    const resolvedModule = modulePath.startsWith(".") ? path.resolve(root, modulePath) : modulePath;
    playwright = require(resolvedModule);
  } catch (error) {
    throw new Error(`无法载入 Playwright Core：${error.message}`);
  }
  const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || playwright.chromium.executablePath();
  requireValue(fs.existsSync(executablePath), `找不到 Chromium 可执行文件：${executablePath}`);

  const temporaryDirectory = fs.mkdtempSync(path.join(root, ".tmp-reading-history-smoke-"));
  const database = path.join(temporaryDirectory, "knowledge.sqlite3");
  const port = await reservePort();
  const baseUrl = `http://127.0.0.1:${port}`;
  const examples = [
    { path: "examples/reading_notes/community-rainfall.md", paragraphId: "p0002" },
    { path: "examples/reading_notes/local-archive.md", paragraphId: "p0004" },
    { path: "examples/highlight_notebook/社区树荫步行记录.md", paragraphId: "p0005" },
  ];
  const documents = [];
  const api = await playwright.request.newContext({ baseURL: baseUrl, timeout: 120000 });
  let app;
  let browser;
  let runError;

  try {
    app = await startApp(database, port);
    const health = await api.get("/api/health");
    requireValue(health.ok() && (await health.json()).status === "ok", "知径应用健康检查未通过。");

    const imported = await api.post("/api/documents/import", {
      data: {
        files: examples.map(example => {
          const filePath = path.join(root, example.path);
          return {
            filename: path.basename(filePath),
            content_base64: fs.readFileSync(filePath).toString("base64"),
          };
        }),
      },
    });
    const importResult = await responseJson(imported, "导入三份仓库示例资料失败", 201);
    documents.push(...importResult.imported);
    requireValue(documents.length === examples.length, "没有导入全部三份仓库示例资料。");

    browser = await playwright.chromium.launch({ headless: true, executablePath, args: ["--no-sandbox"] });
    let page = await browser.newPage({ viewport: { width: 1365, height: 800 } });
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });

    for (let index = 0; index < documents.length; index += 1) {
      const document = documents[index];
      const paragraphId = examples[index].paragraphId;
      report(`打开《${document.title}》，目标位置 ${paragraphId}。`);
      await page.getByRole("button", { name: `阅读 ${document.title}`, exact: true })
        .waitFor({ state: "visible", timeout: 15000 });
      const opened = page.waitForResponse(response =>
        response.url() === new URL(`/api/reading-history/${encodeURIComponent(document.id)}/open`, baseUrl).href
        && response.request().method() === "POST");
      await page.getByRole("button", { name: `阅读 ${document.title}`, exact: true }).click();
      await page.locator("#reading-dialog").waitFor({ state: "visible" });
      requireValue((await opened).ok(), `打开《${document.title}》没有记录最近阅读时间。`);
      report(`《${document.title}》已记录打开时间，等待原文加载。`);
      await page.locator(`#reading-dialog[data-document-id="${document.id}"]`)
        .waitFor({ state: "visible", timeout: 15000 });
      try {
        await page.locator(`#reading-body [data-paragraph-id="${paragraphId}"]`)
          .waitFor({ state: "attached", timeout: 15000 });
      } catch (error) {
        const readerState = await page.locator("#reading-dialog").evaluate(reader => ({
          documentId: reader.dataset.documentId,
          error: document.querySelector("#reading-error")?.innerText,
          status: document.querySelector("#reading-status")?.innerText,
          paragraphCount: document.querySelectorAll("#reading-body [data-paragraph-id]").length,
        }));
        throw new Error(`《${document.title}》原文没有加载到目标段落 ${paragraphId}：${JSON.stringify(readerState)}；${error.message}`);
      }
      await scrollToParagraph(page, paragraphId);
      report(`《${document.title}》已滚动到 ${paragraphId}。`);
      const saved = page.waitForResponse(response =>
        response.url() === new URL(`/api/reading-progress/${encodeURIComponent(document.id)}`, baseUrl).href
        && response.request().method() === "PATCH");
      await page.locator("#reading-save-progress").click();
      requireValue((await saved).ok(), `保存《${document.title}》的阅读位置失败。`);
      await page.waitForFunction(() => document.querySelector("#reading-status")?.innerText === "阅读进度已保存。");
      requireValue((await visibleParagraph(page)) === paragraphId, `《${document.title}》没有滚动到 ${paragraphId}。`);
      await page.locator("#reading-close").click();
      await page.locator("#reading-dialog").waitFor({ state: "hidden" });
      report(`《${document.title}》的位置已保存。`);
    }

    const history = await responseJson(await api.get("/api/reading-history"), "读取最近阅读列表失败");
    const expectedOrder = [...documents].reverse().map(document => document.id);
    requireValue(history.slice(0, documents.length).map(item => item.document_id).join(",") === expectedOrder.join(","),
      "重启前最近阅读顺序与实际打开顺序不符。");
    for (let index = 0; index < documents.length; index += 1) {
      const item = history.find(entry => entry.document_id === documents[index].id);
      requireValue(item?.last_paragraph_id === examples[index].paragraphId,
        `《${documents[index].title}》最近阅读记录的位置不正确。`);
    }
    requireValue(pageErrors.length === 0, `浏览器运行时错误：${pageErrors.join("；")}`);

    await browser.close();
    browser = undefined;
    await stopApp(app);
    report("应用已停止，使用同一数据库重启。 ");
    app = await startApp(database, port);

    const restoredHistory = await responseJson(await api.get("/api/reading-history"), "应用重启后读取最近阅读列表失败");
    requireValue(restoredHistory.slice(0, documents.length).map(item => item.document_id).join(",") === expectedOrder.join(","),
      "应用重启后最近阅读顺序没有保留。");
    browser = await playwright.chromium.launch({ headless: true, executablePath, args: ["--no-sandbox"] });
    page = await browser.newPage({ viewport: { width: 1365, height: 800 } });
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
    const recentList = page.locator("#recent-reading-list");
    await recentList.waitFor({ state: "visible" });
    await page.waitForFunction(expected =>
      document.querySelectorAll("#recent-reading-list .reading-history-card").length === expected,
    documents.length);
    for (let index = 0; index < documents.length; index += 1) {
      const document = documents[index];
      const paragraphId = examples[index].paragraphId;
      const item = restoredHistory.find(entry => entry.document_id === document.id);
      requireValue(item?.title === document.title && item.last_paragraph_id === paragraphId,
        `重启后首页没有显示《${document.title}》的标题和最后阅读位置。`);
      const card = recentList.locator(`.reading-history-card[data-document-id="${document.id}"]`);
      requireValue(await card.count() === 1, `首页最近阅读列表缺少《${document.title}》的卡片。`);
      const time = card.locator(".reading-history-time");
      requireValue(await time.getAttribute("datetime") === item.opened_at,
        `首页《${document.title}》的最后阅读时间与记录不符。`);
      requireValue((await time.innerText()).startsWith("最后阅读："),
        `首页没有显示《${document.title}》的最后阅读时间。`);
      const paragraphNumber = item.paragraph_number;
      requireValue((await card.locator(".reading-history-position").innerText())
        === `上次读到第 ${paragraphNumber} 段（共 ${item.paragraph_count} 段）`,
      `首页《${document.title}》没有显示正确的上次阅读位置。`);
      await recentList.getByRole("button", { name: `继续阅读：${document.title}`, exact: true })
        .waitFor({ state: "visible" });
      await recentList.getByRole("button", { name: `继续阅读：${document.title}`, exact: true }).click();
      await page.locator("#reading-dialog").waitFor({ state: "visible" });
      report(`重启后继续《${document.title}》，验证 ${paragraphId}。`);
      await page.waitForFunction(expected =>
        document.querySelector("#reading-dialog")?.dataset.documentId === expected.id
        && document.querySelector("#reading-status")?.innerText.includes(`已恢复到 ${expected.paragraphId}`),
      { id: document.id, paragraphId }, { timeout: 15000 });
      await page.waitForFunction(expected => {
        const body = document.querySelector("#reading-body");
        const top = body.getBoundingClientRect().top + 8;
        return [...body.querySelectorAll("[data-paragraph-id]")]
          .find(element => element.getBoundingClientRect().bottom > top)?.dataset.paragraphId === expected;
      }, paragraphId, { timeout: 15000 });
      requireValue((await page.locator("#reading-title").innerText()) === document.title,
        `继续阅读打开了错误的资料，预期为《${document.title}》。`);
      requireValue((await visibleParagraph(page)) === paragraphId,
        `重启后《${document.title}》实际可见位置没有恢复到 ${paragraphId}。`);
      report(`重启后《${document.title}》实际阅读位置已恢复到 ${paragraphId}。`);
      await page.locator("#reading-close").click();
      await page.locator("#reading-dialog").waitFor({ state: "hidden" });
    }

    const removed = page.waitForResponse(response =>
      response.url() === new URL(`/api/reading-history/${encodeURIComponent(documents[0].id)}`, baseUrl).href
      && response.request().method() === "DELETE");
    await recentList.locator(`.reading-history-card[data-document-id="${documents[0].id}"] .reading-history-remove`).click();
    requireValue((await removed).status() === 204, `移除《${documents[0].title}》的最近阅读记录失败。`);
    await recentList.getByRole("button", { name: `继续阅读：${documents[0].title}`, exact: true })
      .waitFor({ state: "detached" });
    const afterRemoval = await responseJson(await api.get("/api/reading-history"), "移除后读取最近阅读列表失败");
    requireValue(!afterRemoval.some(item => item.document_id === documents[0].id),
      "移除的资料仍保留在最近阅读 API 中。");
    report(`《${documents[0].title}》的最近阅读历史已从首页和 API 移除。`);
    requireValue(pageErrors.length === 0, `重启后的浏览器运行时错误：${pageErrors.join("；")}`);

    process.stdout.write("最近阅读浏览器冒烟通过：三份仓库示例资料已分段阅读；应用重启后首页顺序、时间和位置保留，逐条继续阅读均恢复到正确段落，并可移除历史记录。\n");
  } catch (error) {
    runError = error;
    throw error;
  } finally {
    if (browser) await browser.close();
    await stopApp(app);
    await api.dispose();
    fs.rmSync(temporaryDirectory, { recursive: true, force: true });
    if (runError) process.stderr.write("最近阅读冒烟运行目录已清理。\n");
  }
}

run().catch(error => {
  process.stderr.write(`${error.message}\n`);
  process.exitCode = 1;
});
