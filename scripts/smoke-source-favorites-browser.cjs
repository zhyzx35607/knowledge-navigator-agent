#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}

async function run(baseUrl) {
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

  const base = new URL(baseUrl);
  const api = await playwright.request.newContext({ baseURL: base.href });
  const runId = Date.now().toString(36);
  const title = `收藏冒烟资料 ${runId}`;
  const body = `收藏冒烟资料正文 ${runId}。\n\n从个人收藏打开时仍应回到这份原始来源。`;
  let documentId;
  let browser;
  let runError;

  try {
    const healthResponse = await api.get("/api/health");
    requireValue(healthResponse.ok(), `BASE_URL ${base.href} 不是可用的知径应用：/api/health 返回 HTTP ${healthResponse.status()}`);
    requireValue((await healthResponse.json()).status === "ok", "知径应用健康检查未通过。");

    const createdResponse = await api.post("/api/documents", { data: { title, body } });
    requireValue(createdResponse.status() === 201, `创建冒烟来源失败：HTTP ${createdResponse.status()}`);
    const source = await createdResponse.json();
    documentId = source.id;

    browser = await playwright.chromium.launch({ headless: true, executablePath, args: ["--no-sandbox"] });
    const page = await browser.newPage({ viewport: { width: 1365, height: 800 } });
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(base.href, { waitUntil: "domcontentloaded" });

    const listFavorite = page.getByRole("button", { name: `收藏 ${title}`, exact: true });
    await listFavorite.waitFor({ state: "visible", timeout: 15000 });
    const addedFromList = page.waitForResponse(response =>
      response.url() === new URL("/api/favorites", base.href).href
      && response.request().method() === "POST");
    await listFavorite.click();
    requireValue((await addedFromList).status() === 201, "从来源列表收藏失败。");
    await page.getByRole("button", { name: `取消收藏 ${title}`, exact: true }).waitFor({ state: "visible" });

    await page.getByRole("button", { name: `阅读 ${title}`, exact: true }).click();
    const reader = page.locator("#reading-dialog");
    await reader.waitFor({ state: "visible" });
    await page.waitForFunction(id => document.querySelector("#reading-dialog")?.dataset.documentId === id, documentId);
    requireValue((await page.locator("#reading-title").innerText()) === title, "来源列表没有打开刚收藏的原始资料。");

    const readerFavorite = page.locator("#reading-favorite");
    requireValue((await readerFavorite.innerText()) === "取消收藏", "阅读器没有显示当前来源已收藏。");
    const removedFromReader = page.waitForResponse(response =>
      response.url() === new URL(`/api/favorites/${encodeURIComponent(documentId)}`, base.href).href
      && response.request().method() === "DELETE");
    await readerFavorite.click();
    requireValue((await removedFromReader).status() === 204, "从阅读器取消收藏失败。");
    const addedFromReader = page.waitForResponse(response =>
      response.url() === new URL("/api/favorites", base.href).href
      && response.request().method() === "POST");
    await page.locator("#reading-favorite").click();
    requireValue((await addedFromReader).status() === 201, "从阅读器重新收藏失败。");
    await page.waitForFunction(() => document.querySelector("#reading-favorite")?.innerText === "取消收藏");
    await page.locator("#reading-close").click();
    await reader.waitFor({ state: "hidden" });

    // A full browser reload checks that the profile-backed favorite survives a later visit.
    await page.reload({ waitUntil: "domcontentloaded" });
    await page.locator("#source-favorites-nav").click();
    const favoritesScreen = page.locator("#source-favorites-screen");
    await favoritesScreen.waitFor({ state: "visible" });
    const search = page.locator("#source-favorites-search");
    await search.fill("不存在的收藏关键词");
    await page.getByText("没有匹配的收藏来源。", { exact: true }).waitFor({ state: "visible" });
    await search.fill(title);
    const favoriteCard = page.locator("#source-favorites-list .source-favorite-card");
    await favoriteCard.waitFor({ state: "visible" });
    requireValue((await favoriteCard.locator(".source-favorite-open").innerText()) === title, "收藏搜索没有找到对应来源。");

    const favoriteItems = await api.get("/api/favorites").then(response => response.json());
    requireValue(favoriteItems.filter(item => item.document_id === documentId).length === 1,
      "收藏记录没有唯一指向原始来源。");
    const documents = await api.get("/api/documents").then(response => response.json());
    requireValue(documents.filter(item => item.id === documentId).length === 1, "收藏操作创建了重复的来源副本。");

    await favoriteCard.locator(".source-favorite-open").click();
    await reader.waitFor({ state: "visible" });
    await page.waitForFunction(id => document.querySelector("#reading-dialog")?.dataset.documentId === id, documentId);
    requireValue((await page.locator("#reading-title").innerText()) === title, "个人收藏没有打开原始来源详情。");
    requireValue((await page.locator("#reading-body").innerText()).includes(body), "来源详情没有显示原始正文。");
    await page.locator("#reading-close").click();
    await reader.waitFor({ state: "hidden" });

    const remove = page.getByRole("button", { name: `移除收藏：${title}`, exact: true });
    const removedFromFavorites = page.waitForResponse(response =>
      response.url() === new URL(`/api/favorites/${encodeURIComponent(documentId)}`, base.href).href
      && response.request().method() === "DELETE");
    await remove.click();
    requireValue((await removedFromFavorites).status() === 204, "从个人收藏移除失败。");
    await page.getByText("还没有收藏来源。可在来源列表或阅读器中收藏资料。", { exact: true }).waitFor({ state: "visible" });
    requireValue((await api.get("/api/favorites").then(response => response.json())).every(item => item.document_id !== documentId),
      "移除后的收藏仍保存在个人资料中。");
    requireValue(pageErrors.length === 0, `浏览器运行时错误：${pageErrors.join("；")}`);

    process.stdout.write(`来源收藏浏览器冒烟通过：已从来源列表和阅读器切换收藏状态，刷新后可搜索并从个人收藏打开《${title}》，移除后列表为空；原始来源仅一份。\n`);
  } catch (error) {
    runError = error;
    throw error;
  } finally {
    if (browser) await browser.close();
    const cleanupErrors = [];
    if (documentId) {
      try {
        const response = await api.delete(`/api/favorites/${encodeURIComponent(documentId)}`);
        if (response.status() !== 204 && response.status() !== 404) cleanupErrors.push(`移除冒烟收藏失败：HTTP ${response.status()}`);
      } catch (error) { cleanupErrors.push(`移除冒烟收藏失败：${error.message}`); }
      try {
        const response = await api.delete(`/api/documents/${encodeURIComponent(documentId)}`);
        if (response.status() !== 204 && response.status() !== 404) cleanupErrors.push(`删除冒烟来源失败：HTTP ${response.status()}`);
      } catch (error) { cleanupErrors.push(`删除冒烟来源失败：${error.message}`); }
    }
    await api.dispose();
    if (cleanupErrors.length) {
      if (runError) process.stderr.write(`${cleanupErrors.join("\n")}\n`);
      else throw new Error(cleanupErrors.join("\n"));
    }
  }
}

const baseUrl = process.env.BASE_URL || process.argv[2] || "http://127.0.0.1:8792";
run(baseUrl).catch(error => {
  process.stderr.write(`${error.message}\n`);
  process.exitCode = 1;
});
