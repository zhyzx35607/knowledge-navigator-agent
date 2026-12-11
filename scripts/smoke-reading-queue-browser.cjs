#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}

async function responseJson(response, message, expectedStatus = 200) {
  requireValue(response.status() === expectedStatus, `${message}：HTTP ${response.status()}`);
  return response.json();
}

async function queueOrder(api) {
  const response = await api.get("/api/reading-queue?sort=position");
  requireValue(response.ok(), `读取阅读队列失败：HTTP ${response.status()}`);
  return response.json();
}

async function verifyWorkspaceApi(api, baseUrl) {
  let response;
  try {
    response = await api.get("/api/health");
  } catch (error) {
    throw new Error(`无法连接知径应用 ${baseUrl}：${error.message}`);
  }
  requireValue(response.ok(), `BASE_URL ${baseUrl} 不是知径应用：/api/health 返回 HTTP ${response.status()}`);

  let health;
  try {
    health = await response.json();
  } catch {
    throw new Error(`BASE_URL ${baseUrl} 的 /api/health 未返回知径应用状态。`);
  }
  requireValue(health.status === "ok", `BASE_URL ${baseUrl} 未通过知径应用健康检查。`);
}

async function scrollToParagraph(page, paragraphId) {
  const body = page.locator("#reading-body");
  const paragraph = body.locator(`[data-paragraph-id="${paragraphId}"]`);
  await paragraph.waitFor({ state: "attached" });
  await body.dispatchEvent("wheel", { deltaY: 1 });
  await paragraph.evaluate(element => element.scrollIntoView({ block: "start" }));
  await page.waitForFunction(expected => {
    const bodyElement = document.querySelector("#reading-body");
    const bodyTop = bodyElement.getBoundingClientRect().top + 8;
    return [...bodyElement.querySelectorAll("[data-paragraph-id]")]
      .find(item => item.getBoundingClientRect().bottom > bodyTop)?.dataset.paragraphId === expected;
  }, paragraphId);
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
  const titles = [
    `阅读队列冒烟甲 ${runId}`,
    `阅读队列冒烟乙 ${runId}`,
  ];
  const body = [1, 2, 3, 4].map(index =>
    `阅读队列测试资料第 ${index} 段。${"这一段用于验证真实来源阅读器、阅读位置保存和后续继续阅读。".repeat(16)}`
  ).join("\n\n");
  const createdDocumentIds = [];
  const queuedDocumentIds = [];
  let browser;
  let runError;

  try {
    await verifyWorkspaceApi(api, base.href);

    for (const title of titles) {
      const response = await api.post("/api/documents", { data: { title, body } });
      const document = await responseJson(response, `创建测试资料《${title}》失败`, 201);
      createdDocumentIds.push(document.id);
    }

    browser = await playwright.chromium.launch({ headless: true, executablePath, args: ["--no-sandbox"] });
    const page = await browser.newPage({ viewport: { width: 1365, height: 720 } });
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(base.href, { waitUntil: "domcontentloaded" });

    for (let index = 0; index < titles.length; index += 1) {
      if (index > 0) await page.locator("#search-nav").click();
      const add = page.getByRole("button", { name: `将 ${titles[index]} 加入阅读队列`, exact: true });
      await add.waitFor({ state: "visible", timeout: 15000 });
      await add.click();
      await page.locator("#queue-enqueue-dialog").waitFor({ state: "visible" });
      requireValue((await page.locator("#queue-enqueue-title").innerText()) === titles[index],
        `加入队列表单没有对应资料《${titles[index]}》。`);
      const enqueued = page.waitForResponse(response =>
        response.url() === new URL("/api/reading-queue", base.href).href
        && response.request().method() === "POST");
      await page.locator("#queue-enqueue-form button[type=submit]").click();
      const enqueueResponse = await enqueued;
      requireValue(enqueueResponse.status() === 201, `将《${titles[index]}》加入阅读队列失败：HTTP ${enqueueResponse.status()}`);
      queuedDocumentIds.push(createdDocumentIds[index]);
      await page.locator("#reading-queue-screen").waitFor({ state: "visible" });
      await page.locator(`#queue-list [data-document-id="${createdDocumentIds[index]}"]`).waitFor({ state: "visible" });
    }

    await page.locator("#queue-status-filter").selectOption("");
    await page.locator("#queue-topic-filter").fill("");
    await page.locator("#queue-sort").selectOption("position");
    const beforeMove = await queueOrder(api);
    const testIds = new Set(createdDocumentIds);
    const beforeIds = beforeMove.filter(item => testIds.has(item.document_id)).map(item => item.document_id);
    requireValue(beforeIds.join(",") === createdDocumentIds.join(","), "新加入的资料没有按加入顺序排列。");

    const secondId = createdDocumentIds[1];
    await page.locator(`#queue-list [data-document-id="${secondId}"]`)
      .getByRole("button", { name: `将 ${titles[1]} 上移`, exact: true }).click();
    await page.waitForFunction(ids => {
      const visible = [...document.querySelectorAll("#queue-list .queue-item")]
        .map(item => item.dataset.documentId);
      return visible.indexOf(ids[1]) >= 0 && visible.indexOf(ids[1]) < visible.indexOf(ids[0]);
    }, createdDocumentIds);
    const moved = await queueOrder(api);
    const movedIds = moved.filter(item => testIds.has(item.document_id)).map(item => item.document_id);
    requireValue(movedIds.join(",") === [createdDocumentIds[1], createdDocumentIds[0]].join(","),
      "上移操作没有持久化两份测试资料的顺序。");

    const secondCard = page.locator(`#queue-list [data-document-id="${secondId}"]`);
    await secondCard.getByRole("button", { name: "继续阅读", exact: true }).click();
    const reader = page.locator("#reading-dialog");
    await reader.waitFor({ state: "visible" });
    await page.waitForFunction(id => document.querySelector("#reading-dialog")?.dataset.documentId === id, secondId);
    await page.waitForFunction(expected => document.querySelector("#reading-title")?.innerText === expected, titles[1]);
    const readerTitle = await page.locator("#reading-title").innerText();
    requireValue(readerTitle === titles[1], `队列没有打开对应资料的来源阅读器，实际标题为“${readerTitle}”。`);
    await scrollToParagraph(page, "p0002");
    await page.locator("#reading-save-progress").click();
    await page.waitForFunction(() => document.querySelector("#reading-status")?.innerText === "阅读进度已保存。");

    const progressResponse = await api.get(`/api/reading-progress/${encodeURIComponent(secondId)}`);
    const progress = await responseJson(progressResponse, "读取来源阅读器的阅读进度失败");
    requireValue(progress.current_paragraph_id === "p0002" && progress.paragraph_count === 4,
      "从队列打开来源阅读器后，没有保存 p0002 阅读位置。");
    await page.locator("#reading-close").click();
    await reader.waitFor({ state: "hidden" });
    await page.locator("#reading-queue-nav").click();
    await page.locator(`#queue-list [data-document-id="${secondId}"]`).waitFor({ state: "visible" });
    const refreshed = await queueOrder(api);
    const queueItem = refreshed.find(item => item.document_id === secondId);
    requireValue(queueItem && queueItem.progress_percent === 50,
      "队列没有展示保存到 p0002 后的 50% 阅读进度。");
    const progressCard = page.locator(`#queue-list [data-document-id="${secondId}"] .queue-item-progress`);
    await page.waitForFunction(expected => {
      const card = [...document.querySelectorAll("#queue-list .queue-item")]
        .find(item => item.dataset.documentId === expected.id);
      return card?.querySelector(".queue-item-progress")?.innerText.includes(`阅读进度 ${expected.percent}%`);
    }, { id: secondId, percent: queueItem.progress_percent });
    requireValue(await progressCard.locator('[role="progressbar"]').getAttribute("aria-valuenow") === String(queueItem.progress_percent),
      "队列进度条与队列阅读进度数据不一致。");

    await page.locator(`#queue-list [data-document-id="${secondId}"]`)
      .getByRole("button", { name: "继续阅读", exact: true }).click();
    await reader.waitFor({ state: "visible" });
    await page.waitForFunction(expected =>
      document.querySelector("#reading-dialog")?.dataset.documentId === expected.id
      && document.querySelector("#reading-status")?.innerText.includes(`已恢复到 ${expected.paragraphId}`),
    { id: secondId, paragraphId: "p0002" });

    await page.locator("#reading-close").click();
    await reader.waitFor({ state: "hidden" });
    const sourceLink = page.locator(`#queue-list [data-document-id="${secondId}"] .queue-source-link`);
    const sourceNavigation = page.waitForNavigation({ waitUntil: "domcontentloaded" });
    await sourceLink.click();
    await sourceNavigation;
    await reader.waitFor({ state: "visible" });
    await page.waitForFunction(id => document.querySelector("#reading-dialog")?.dataset.documentId === id, secondId);
    await page.waitForFunction(title => document.querySelector("#reading-title")?.innerText === title, titles[1]);
    const sourceTitle = await page.locator("#reading-title").innerText();
    requireValue(sourceTitle === titles[1], `“查看原资料”没有打开同一份资料，实际标题为“${sourceTitle}”。`);
    requireValue(pageErrors.length === 0, `浏览器运行时错误：${pageErrors.join("；")}`);

    process.stdout.write(`阅读队列浏览器冒烟通过：两份资料已加入，顺序可调整；《${titles[1]}》从队列打开后保存并恢复到 p0002，队列展示其阅读进度，“查看原资料”也打开了同一份资料。\n`);
  } catch (error) {
    runError = error;
    throw error;
  } finally {
    if (browser) await browser.close();
    const cleanupErrors = [];
    for (const documentId of queuedDocumentIds) {
      try {
        const response = await api.delete(`/api/reading-queue/${encodeURIComponent(documentId)}`);
        if (response.status() !== 204 && response.status() !== 404) cleanupErrors.push(`移除测试队列条目失败：HTTP ${response.status()}`);
      } catch (error) { cleanupErrors.push(`移除测试队列条目失败：${error.message}`); }
    }
    for (const documentId of createdDocumentIds) {
      try {
        const response = await api.delete(`/api/documents/${encodeURIComponent(documentId)}`);
        if (response.status() !== 204 && response.status() !== 404) cleanupErrors.push(`删除测试资料失败：HTTP ${response.status()}`);
      } catch (error) { cleanupErrors.push(`删除测试资料失败：${error.message}`); }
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
