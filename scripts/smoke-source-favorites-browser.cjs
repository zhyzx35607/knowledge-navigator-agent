#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}

async function verifyWorkspaceApi(api, baseUrl) {
  let response;
  try {
    response = await api.get("/api/health");
  } catch (error) {
    throw new Error("无法连接知径应用 " + baseUrl + "：" + error.message);
  }
  requireValue(response.ok(), "BASE_URL " + baseUrl + " 不是知径应用：/api/health 返回 HTTP " + response.status());
  const health = await response.json();
  requireValue(health.status === "ok", "BASE_URL " + baseUrl + " 未通过知径应用健康检查。");
}

async function run(baseUrl) {
  let playwright;
  try {
    const modulePath = process.env.PLAYWRIGHT_MODULE || "playwright-core";
    const resolvedModule = modulePath.startsWith(".") ? path.resolve(process.cwd(), modulePath) : modulePath;
    playwright = require(resolvedModule);
  } catch (error) {
    throw new Error("无法载入 Playwright Core：" + error.message);
  }

  const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || playwright.chromium.executablePath();
  requireValue(fs.existsSync(executablePath), "找不到 Chromium 可执行文件：" + executablePath);

  const base = new URL(baseUrl);
  const api = await playwright.request.newContext({ baseURL: base.href });
  const runId = Date.now().toString(36);
  const title = "收藏来源浏览器冒烟 " + runId;
  const body = "真实来源正文 " + runId + "。从个人收藏打开时应显示这段原始内容。";
  let documentId;
  let browser;
  let runError;

  try {
    await verifyWorkspaceApi(api, base.href);
    const createResponse = await api.post("/api/documents", { data: { title, body } });
    requireValue(createResponse.status() === 201, "创建测试资料失败：HTTP " + createResponse.status());
    documentId = (await createResponse.json()).id;

    browser = await playwright.chromium.launch({ headless: true, executablePath, args: ["--no-sandbox"] });
    const page = await browser.newPage({ viewport: { width: 1365, height: 720 } });
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(base.href, { waitUntil: "domcontentloaded" });

    const favoriteButton = page.getByRole("button", { name: "收藏 " + title, exact: true });
    await favoriteButton.waitFor({ state: "visible", timeout: 15000 });
    const addFavorite = page.waitForResponse(response =>
      response.url() === new URL("/api/favorites", base.href).href
      && response.request().method() === "POST");
    await favoriteButton.click();
    const addResponse = await addFavorite;
    requireValue(addResponse.status() === 201, "收藏测试资料失败：HTTP " + addResponse.status());
    await page.getByRole("button", { name: "取消收藏 " + title, exact: true }).waitFor({ state: "visible" });

    const afterAdd = await api.get("/api/favorites");
    requireValue(afterAdd.ok(), "确认收藏失败：HTTP " + afterAdd.status());
    const favoritesAfterAdd = await afterAdd.json();
    requireValue(favoritesAfterAdd.some(item => item.document_id === documentId), "收藏没有关联到刚创建的真实资料。");

    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator("#source-favorites-nav").click();
    const search = page.locator("#source-favorites-search");
    await search.waitFor({ state: "visible" });
    await search.fill(title);
    const openFavorite = page.locator("#source-favorites-list .source-favorite-open");
    await openFavorite.waitFor({ state: "visible" });
    requireValue(await openFavorite.count() === 1, "刷新后搜索没有唯一匹配到测试收藏来源。");
    requireValue((await openFavorite.innerText()) === title, "个人收藏页显示的来源标题不匹配。");

    const detailUrl = new URL("/api/documents/" + encodeURIComponent(documentId) + "/versions/1", base.href).href;
    const detailResponsePromise = page.waitForResponse(response =>
      response.url() === detailUrl && response.request().method() === "GET");
    await openFavorite.click();
    const detailResponse = await detailResponsePromise;
    requireValue(detailResponse.status() === 200, "打开收藏来源详情失败：HTTP " + detailResponse.status());
    const reader = page.locator("#reading-dialog");
    await reader.waitFor({ state: "visible" });
    await page.waitForFunction(expected =>
      document.querySelector("#reading-dialog")?.dataset.documentId === expected.id
      && document.querySelector("#reading-title")?.innerText === expected.title,
    { id: documentId, title });
    requireValue((await page.locator("#reading-body").innerText()).includes(body), "阅读器没有显示收藏来源的原始正文。");
    requireValue(pageErrors.length === 0, "浏览器运行时错误：" + pageErrors.join("；"));

    process.stdout.write("收藏来源浏览器冒烟通过：已收藏《" + title + "》，刷新后可在个人收藏中搜索，并打开同一来源的真实详情。\n");
  } catch (error) {
    runError = error;
    throw error;
  } finally {
    if (browser) await browser.close();
    const cleanupErrors = [];
    if (documentId) {
      try {
        const response = await api.delete("/api/favorites/" + encodeURIComponent(documentId));
        if (response.status() !== 204 && response.status() !== 404) cleanupErrors.push("移除测试收藏失败：HTTP " + response.status());
      } catch (error) { cleanupErrors.push("移除测试收藏失败：" + error.message); }
      try {
        const response = await api.delete("/api/documents/" + encodeURIComponent(documentId));
        if (response.status() !== 204 && response.status() !== 404) cleanupErrors.push("删除测试资料失败：HTTP " + response.status());
      } catch (error) { cleanupErrors.push("删除测试资料失败：" + error.message); }
    }
    await api.dispose();
    if (cleanupErrors.length) {
      if (runError) process.stderr.write(cleanupErrors.join("\n") + "\n");
      else throw new Error(cleanupErrors.join("\n"));
    }
  }
}

const baseUrl = process.env.BASE_URL || process.argv[2] || "http://127.0.0.1:8792";
run(baseUrl).catch(error => {
  process.stderr.write(error.message + "\n");
  process.exitCode = 1;
});
