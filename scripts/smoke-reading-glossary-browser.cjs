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
  const child = spawn(process.env.PYTHON || "python3", [
    "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
    "--port", String(port), "--log-level", "warning",
  ], {
    cwd: root,
    env: { ...process.env, KNOWLEDGE_DB: database, PYTHONDONTWRITEBYTECODE: "1" },
    stdio: ["ignore", "pipe", "pipe"],
  });
  let logs = "";
  child.stdout.on("data", chunk => { logs = `${logs}${chunk}`.slice(-6000); });
  child.stderr.on("data", chunk => { logs = `${logs}${chunk}`.slice(-6000); });
  child.smokeLogs = () => logs;

  const baseUrl = `http://127.0.0.1:${port}`;
  const deadline = Date.now() + 60000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null) throw new Error(`Uvicorn 启动失败：${child.smokeLogs()}`);
    try {
      const response = await fetch(`${baseUrl}/api/health`);
      if (response.ok && (await response.json()).status === "ok") return child;
    } catch {}
    await new Promise(resolve => setTimeout(resolve, 200));
  }
  await stopApp(child);
  throw new Error(`等待知径应用健康检查超时：${child.smokeLogs()}`);
}

function childExited(child) {
  return child.exitCode !== null || child.signalCode !== null;
}

async function waitForChildExit(child, timeoutMs) {
  if (childExited(child)) return true;
  let timeout;
  const exited = new Promise(resolve => child.once("exit", () => resolve(true)));
  const timedOut = new Promise(resolve => { timeout = setTimeout(() => resolve(false), timeoutMs); });
  const result = await Promise.race([exited, timedOut]);
  clearTimeout(timeout);
  return result || childExited(child);
}

async function stopApp(child) {
  if (!child || childExited(child)) return;
  const gracefulExit = waitForChildExit(child, 10000);
  child.kill("SIGTERM");
  if (await gracefulExit || childExited(child)) return;
  const forcedExit = waitForChildExit(child, 10000);
  child.kill("SIGKILL");
  await forcedExit;
}

async function responseJson(response, message, status = 200) {
  requireValue(response.status() === status, `${message}：HTTP ${response.status()}`);
  return response.json();
}

async function createDocument(api, title, body) {
  const response = await api.post("/api/documents", { data: { title, body } });
  requireValue(response.status() === 201, `创建资料《${title}》失败：HTTP ${response.status()}`);
  return response.json();
}

async function selectText(page, quote) {
  const selected = await page.locator("#reading-body").evaluate((body, text) => {
    const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT);
    let current;
    while ((current = walker.nextNode())) {
      const start = current.textContent.indexOf(text);
      if (start < 0) continue;
      const range = document.createRange();
      range.setStart(current, start);
      range.setEnd(current, start + text.length);
      const selection = document.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      return selection.toString() === text;
    }
    return false;
  }, quote);
  requireValue(selected, `阅读器中找不到要选中的原文：${quote}`);
}

async function saveTermFromReader(page, baseUrl, source, quote, explanation, draftRequests, draft = null) {
  await page.getByRole("button", { name: `阅读 ${source.title}`, exact: true }).click();
  await page.locator("#reading-dialog").waitFor({ state: "visible" });
  await page.waitForFunction(text => document.querySelector("#reading-body")?.innerText.includes(text), quote);
  await selectText(page, quote);
  await page.locator("#save-reading-glossary").click();
  await page.locator("#reading-glossary-dialog").waitFor({ state: "visible" });
  requireValue((await page.locator("#reading-glossary-quote").innerText()) === quote,
    `选区没有带入《${source.title}》的原文片段。`);
  requireValue((await page.locator("#reading-glossary-term").inputValue()) === quote,
    `选区没有带入《${source.title}》的术语名称。`);
  requireValue(await page.locator("#reading-glossary-draft").isVisible(), "新增术语时没有提供主动生成解释的选项。");
  if (draft) {
    const generated = page.waitForResponse(response => response.url() === new URL("/api/reading-glossary/draft", baseUrl).href
      && response.request().method() === "POST");
    await page.locator("#reading-glossary-draft").click();
    const draftResponse = await responseJson(await generated, `生成术语“${quote}”解释失败`);
    requireValue(draftResponse.explanation === draft.generated, "模型初稿没有载入解释文本框。");
    requireValue((await page.locator("#reading-glossary-explanation").inputValue()) === draft.generated,
      "模型初稿没有载入可编辑的解释文本框。");
    await page.locator("#reading-glossary-explanation").fill(draft.edited);
    explanation = draft.edited;
    requireValue(draftRequests.length === 1, "主动请求模型初稿后没有调用解释生成接口。");
  } else {
    await page.locator("#reading-glossary-explanation").fill(explanation);
    requireValue(draftRequests.length === 0, "手动填写解释时意外调用了模型初稿接口。");
  }

  const created = page.waitForResponse(response => response.url() === new URL("/api/reading-glossary", baseUrl).href
    && response.request().method() === "POST");
  await page.locator("#reading-glossary-save").click();
  const record = await responseJson(await created, `保存术语“${quote}”失败`, 201);
  requireValue(record.document_id === source.id && record.quote === quote
    && record.explanation === explanation && Number.isInteger(record.start),
  `术语“${quote}”没有保存解释和原文位置。`);
  await page.locator("#reading-glossary-dialog").waitFor({ state: "hidden" });
  await page.locator("#reading-close").click();
  await page.locator("#reading-dialog").waitFor({ state: "hidden" });
  return record;
}

function waitForGlossaryResponse(page, baseUrl, params = {}) {
  const origin = new URL(baseUrl).origin;
  return page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.origin === origin && url.pathname === "/api/reading-glossary"
      && response.request().method() === "GET"
      && url.searchParams.size === Object.keys(params).length
      && Object.entries(params).every(([key, value]) => url.searchParams.get(key) === value);
  });
}

async function run() {
  let playwright;
  try {
    const modulePath = process.env.PLAYWRIGHT_MODULE || "playwright-core";
    const resolvedModule = modulePath.startsWith(".") ? path.resolve(process.cwd(), modulePath) : modulePath;
    playwright = require(resolvedModule);
  } catch (error) {
    throw new Error(`无法载入 Playwright Core：${error.message}`);
  }
  const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || playwright.chromium.executablePath();
  requireValue(fs.existsSync(executablePath), `找不到 Chromium 可执行文件：${executablePath}`);

  const temporaryDirectory = fs.mkdtempSync(path.join(root, ".tmp-reading-glossary-smoke-"));
  const port = await reservePort();
  const baseUrl = `http://127.0.0.1:${port}`;
  const api = await playwright.request.newContext({ baseURL: baseUrl });
  const runId = Date.now().toString(36);
  const firstTitle = `雨洪观察术语冒烟 ${runId}`;
  const secondTitle = `生态观察术语冒烟 ${runId}`;
  const firstQuote = "海绵城市";
  const secondQuote = "雨水花园";
  let app;
  let browser;
  let runError;

  try {
    app = await startApp(path.join(temporaryDirectory, "knowledge.sqlite3"), port);
    const [firstSource, secondSource] = await Promise.all([
      createDocument(api, firstTitle, "城市雨洪观察\n\n海绵城市通过植被和土壤滞留雨水。"),
      createDocument(api, secondTitle, "生态观察\n\n雨水花园利用植物过滤并暂存雨水。"),
    ]);

    browser = await playwright.chromium.launch({ headless: true, executablePath, args: ["--no-sandbox"] });
    const page = await browser.newPage({ viewport: { width: 1365, height: 900 } });
    const pageErrors = [];
    const apiFailures = [];
    const draftRequests = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    page.on("response", response => {
      if (new URL(response.url()).pathname.startsWith("/api/") && response.status() >= 400) {
        apiFailures.push(`${response.status()} ${response.url()}`);
      }
    });
    page.on("request", request => {
      if (new URL(request.url()).pathname === "/api/reading-glossary/draft") draftRequests.push(request.url());
    });
    await page.route("**/api/reading-glossary/draft", route => route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ term: secondQuote, explanation: "模型返回的解释初稿。" }),
    }));
    await page.goto(baseUrl, { waitUntil: "domcontentloaded" });
    try {
      await page.getByRole("button", { name: `阅读 ${firstTitle}`, exact: true }).waitFor({ state: "visible", timeout: 15000 });
    } catch (error) {
      const state = await page.evaluate(() => ({
        error: document.querySelector("#error")?.innerText,
        documents: document.querySelector("#documents")?.innerText,
        rowCount: document.querySelectorAll(".document-row").length,
      }));
      throw new Error(`阅读资料按钮没有出现：${JSON.stringify({ state, apiFailures, pageErrors })}；${error.message}`);
    }

    const firstRecord = await saveTermFromReader(page, baseUrl, firstSource, firstQuote,
      "城市建设中通过植被、土壤等方式吸纳和暂存雨水的做法。", draftRequests);
    const secondRecord = await saveTermFromReader(page, baseUrl, secondSource, secondQuote,
      "模型返回的解释初稿。", draftRequests, {
        generated: "模型返回的解释初稿。",
        edited: "我根据原文修订后的解释。",
      });

    const allTerms = waitForGlossaryResponse(page, baseUrl);
    await page.locator("#reading-glossary-nav").click();
    await responseJson(await allTerms, "读取阅读术语表失败");
    await page.waitForFunction(() => document.querySelectorAll("#reading-glossary-list .reading-glossary-card").length === 2);

    const searched = waitForGlossaryResponse(page, baseUrl, { query: firstQuote });
    await page.locator("#reading-glossary-search").fill(firstQuote);
    await responseJson(await searched, "搜索阅读术语失败");
    await page.waitForFunction(() => document.querySelectorAll("#reading-glossary-list .reading-glossary-card").length === 1);
    requireValue((await page.locator("#reading-glossary-list .reading-glossary-term").innerText()) === firstQuote,
      "搜索结果没有显示匹配术语。");

    const cleared = waitForGlossaryResponse(page, baseUrl);
    await page.locator("#reading-glossary-search").fill("");
    await responseJson(await cleared, "清除术语搜索失败");
    await page.waitForFunction(() => document.querySelectorAll("#reading-glossary-list .reading-glossary-card").length === 2);

    const filtered = waitForGlossaryResponse(page, baseUrl, { document_id: firstSource.id });
    await page.locator("#reading-glossary-source").selectOption(firstSource.id);
    await responseJson(await filtered, "按资料筛选阅读术语失败");
    await page.waitForFunction(() => document.querySelectorAll("#reading-glossary-list .reading-glossary-card").length === 1);
    const card = page.locator("#reading-glossary-list .reading-glossary-card");
    requireValue((await card.locator(".reading-glossary-card-source").innerText()) === firstTitle,
      "按资料筛选后显示了错误来源。");
    requireValue((await card.locator(".reading-glossary-card-explanation").innerText()) === firstRecord.explanation,
      "保存的个人解释没有显示在术语卡片中。");
    requireValue(secondRecord.document_id === secondSource.id, "对照术语没有关联第二份资料。");

    await card.locator(".reading-glossary-locate").click();
    await page.locator("#reading-dialog").waitFor({ state: "visible" });
    await page.locator("#reading-body mark.reading-highlight").waitFor({ state: "visible" });
    requireValue((await page.locator("#reading-title").innerText()) === firstTitle, "跳回术语来源时打开了错误资料。");
    requireValue((await page.locator("#reading-body mark.reading-highlight").innerText()) === firstQuote,
      "跳回原文后没有高亮正确选区。");
    requireValue((await page.locator("#reading-status").innerText()).includes("已定位到"), "阅读器没有确认原文定位结果。");
    requireValue(draftRequests.length === 1, "主动选择生成解释后没有仅调用一次模型初稿接口。");
    requireValue(pageErrors.length === 0, `浏览器发生 JavaScript 错误：${pageErrors.join("；")}`);
    process.stdout.write("阅读术语浏览器流程通过：选区保存、搜索、资料筛选和原文定位均正常。\n");
  } catch (error) {
    runError = error;
  } finally {
    if (browser) await browser.close();
    await api.dispose();
    await stopApp(app);
    fs.rmSync(temporaryDirectory, { recursive: true, force: true });
  }
  if (runError) throw runError;
}

const keepAlive = setInterval(() => {}, 1000);
run().catch(error => {
  process.stderr.write(`${error.stack || error.message}\n`);
  process.exitCode = 1;
}).finally(() => clearInterval(keepAlive));
