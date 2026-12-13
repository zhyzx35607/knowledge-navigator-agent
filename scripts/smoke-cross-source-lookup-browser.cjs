#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");
const { spawnSync } = require("node:child_process");

function fail(message) {
  throw new Error(message);
}

function requireValue(condition, message) {
  if (!condition) fail(message);
}

function sameMembers(actual, expected) {
  return actual.size === expected.size && [...actual].every(value => expected.has(value));
}

function exactTitles(result) {
  return new Set((result.exact_matches || []).map(match => match.title));
}

function lookupResponseMatcher(baseUrl) {
  const expected = new URL("/api/cross-source-lookup", baseUrl);
  return response => response.url() === expected.href && response.request().method() === "POST";
}

async function submitLookup(page, baseUrl) {
  const responsePromise = page.waitForResponse(lookupResponseMatcher(baseUrl), { timeout: 15000 });
  await page.locator("#cross-source-submit").click();
  const response = await responsePromise;
  requireValue(response.ok(), `跨资料查询返回 HTTP ${response.status()}`);
  const payload = JSON.parse(response.request().postData() || "{}");
  const result = await response.json();
  await page.locator("#cross-source-status").getByText("结果均来自原文").waitFor({ timeout: 10000 });
  return { payload, result };
}

async function resultTitles(page, groupName = "精确匹配") {
  const group = page.locator("#cross-source-results .cross-source-group").filter({ hasText: groupName });
  await group.waitFor({ state: "visible", timeout: 10000 });
  const titles = [];
  const rows = group.locator(".cross-source-result-heading strong");
  for (let index = 0; index < await rows.count(); index += 1) titles.push((await rows.nth(index).innerText()).trim());
  return new Set(titles);
}

async function openResult(page, title) {
  const cards = page.locator("#cross-source-results .cross-source-result");
  for (let index = 0; index < await cards.count(); index += 1) {
    const card = cards.nth(index);
    if ((await card.locator(".cross-source-result-heading strong").innerText()).trim() === title) {
      await card.getByRole("button", { name: "打开匹配原文" }).click();
      return;
    }
  }
  fail(`结果中找不到目标资料“${title}”`);
}

function loadPlaywright() {
  const modulePath = process.env.PLAYWRIGHT_MODULE;
  const candidates = [];
  if (modulePath) {
    candidates.push(modulePath.startsWith(".") ? path.resolve(process.cwd(), modulePath) : modulePath);
  } else {
    candidates.push("playwright-core", "playwright");
    const result = spawnSync(process.env.PYTHON_EXECUTABLE || "python3", ["-c",
      "from pathlib import Path; import playwright; print(Path(playwright.__file__).resolve().parent / 'driver' / 'package')"],
    { encoding: "utf8", timeout: 10000 });
    if (result.status === 0 && result.stdout.trim()) candidates.push(result.stdout.trim());
  }
  const errors = [];
  for (const candidate of new Set(candidates)) {
    try {
      const playwright = require(candidate);
      requireValue(playwright.chromium, `模块没有提供 Chromium：${candidate}`);
      return playwright;
    } catch (error) {
      errors.push(error.message);
    }
  }
  fail(`无法复用现有 Playwright；请设置 PLAYWRIGHT_MODULE 指向已安装的 playwright-core 或 Python Playwright 的 driver/package。不会安装依赖或下载浏览器。${errors.length ? ` ${errors.join("；")}` : ""}`);
}

function chromiumExecutable(playwright) {
  const explicitPath = process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH
    || process.env.CHROMIUM_PATH || process.env.PLAYWRIGHT_EXECUTABLE_PATH;
  if (explicitPath) {
    const executablePath = path.resolve(explicitPath);
    requireValue(fs.existsSync(executablePath), `指定的 Chromium 可执行文件不存在：${executablePath}`);
    return executablePath;
  }
  const candidates = [];
  const browserCache = process.env.PLAYWRIGHT_BROWSERS_PATH;
  if (browserCache && browserCache !== "0" && fs.existsSync(browserCache)) {
    const browserDirectories = fs.readdirSync(browserCache, { withFileTypes: true })
      .filter(entry => entry.isDirectory() && /^chromium(?:_headless_shell)?-\d+$/.test(entry.name))
      .map(entry => entry.name)
      .sort((first, second) => second.localeCompare(first, undefined, { numeric: true }));
    candidates.push(...browserDirectories.map(directory => path.join(
      browserCache, directory, "chrome-headless-shell-linux64", "chrome-headless-shell")));
  }
  candidates.push(playwright.chromium.executablePath());
  const executablePath = candidates.find(candidate => fs.existsSync(candidate));
  requireValue(executablePath,
    `找不到现有 Chromium；请设置 PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH，或将 PLAYWRIGHT_BROWSERS_PATH 指向已有浏览器缓存。不会下载浏览器。已检查：${candidates.join("；")}`);
  return executablePath;
}

async function run(baseUrl, fixturePath) {
  const playwright = loadPlaywright();
  const executablePath = chromiumExecutable(playwright);

  let fixture;
  try {
    fixture = JSON.parse(fs.readFileSync(fixturePath, "utf8"));
  } catch (error) {
    fail(`无法读取冒烟资料 JSON：${error.message}`);
  }
  const documents = fixture.documents;
  requireValue(Array.isArray(documents) && documents.length === 3, "冒烟资料 JSON 必须包含本次实际导入的三份资料。");
  const current = documents.find(document => document.id === fixture.current_document_id);
  const target = documents.find(document => document.id === fixture.target_document_id);
  requireValue(current && target && current.id !== target.id, "当前资料或目标资料 ID 不正确。");
  requireValue(typeof fixture.query === "string" && fixture.query.trim(), "冒烟资料 JSON 缺少原文查询词。");
  requireValue(fixture.target_collection_id && target.collection_id === fixture.target_collection_id,
    "目标资料必须属于指定知识集合。");
  requireValue(fixture.project_entry_id && (target.entry_ids || []).includes(fixture.project_entry_id),
    "目标资料必须关联指定项目入口。");

  const allowedTitles = new Set(documents.map(document => document.title));
  const allOtherTitles = new Set(documents.filter(document => document.id !== current.id).map(document => document.title));
  const projectTitles = new Set(documents.filter(document => document.id !== current.id
    && (document.entry_ids || []).includes(fixture.project_entry_id)).map(document => document.title));
  const collectionTitles = new Set(documents.filter(document => document.id !== current.id
    && document.collection_id === fixture.target_collection_id).map(document => document.title));
  requireValue(projectTitles.has(target.title) && collectionTitles.has(target.title), "筛选条件没有包含目标资料。");

  let browser;
  try {
    browser = await playwright.chromium.launch({
      headless: true,
      executablePath,
      args: ["--no-sandbox"],
    });
    const page = await browser.newPage({ viewport: { width: 1365, height: 500 } });
    const pageErrors = [];
    const consoleErrors = [];
    const serverErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    page.on("console", message => {
      if (message.type() === "error") consoleErrors.push(message.text());
    });
    page.on("response", response => {
      if (response.status() >= 500) serverErrors.push(`HTTP ${response.status()} ${response.url()}`);
    });
    const base = new URL(baseUrl);
    await page.goto(base.href, { waitUntil: "domcontentloaded" });
    const currentReadButton = page.getByRole("button", { name: `阅读 ${current.title}`, exact: true });
    try {
      await currentReadButton.waitFor({ state: "visible", timeout: 15000 });
    } catch (error) {
      const details = await page.evaluate(async () => ({
        documentCount: document.querySelector("#document-count")?.textContent,
        readButtons: [...document.querySelectorAll("#documents button[aria-label^='阅读 ']")]
          .map(button => button.getAttribute("aria-label")),
        apiTitles: await fetch("/api/documents").then(response => response.json())
          .then(items => items.map(item => ({ id: item.id, title: item.title }))),
        pageError: document.querySelector("#error")?.textContent,
      }));
      fail(`找不到当前资料阅读按钮。预期标题“${current.title}”，页面状态 ${JSON.stringify(details)}。`);
    }
    await currentReadButton.click();
    await page.locator("#reading-dialog").waitFor({ state: "visible" });
    await page.locator("#reading-title").getByText(current.title, { exact: true }).waitFor({ timeout: 10000 });
    await page.locator("#reading-body").getByText(fixture.query, { exact: false }).last().waitFor({ timeout: 10000 });

    const selectionCreated = await page.locator("#reading-body").evaluate((root, query) => {
      const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
      const chunks = [];
      let textNode;
      while ((textNode = walker.nextNode())) chunks.push(textNode);
      let offset = 0;
      const fullText = chunks.map(item => item.textContent).join("");
      const start = fullText.lastIndexOf(query);
      if (start < 0) return false;
      const end = start + query.length;
      let startNode, startOffset, endNode, endOffset, cursor = 0;
      for (const item of chunks) {
        const next = cursor + item.textContent.length;
        if (!startNode && start >= cursor && start < next) {
          startNode = item;
          startOffset = start - cursor;
        }
        if (end > cursor && end <= next) {
          endNode = item;
          endOffset = end - cursor;
          break;
        }
        cursor = next;
      }
      if (!startNode || !endNode) return false;
      const range = document.createRange();
      range.setStart(startNode, startOffset);
      range.setEnd(endNode, endOffset);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      return selection.toString() === query;
    }, fixture.query);
    requireValue(selectionCreated, "无法在当前资料原文中选中查询词。");

    const originScrollTop = await page.locator("#reading-body").evaluate(body => {
      const maximum = body.scrollHeight - body.clientHeight;
      if (maximum < 20) return -1;
      body.scrollTop = Math.min(85, maximum);
      return body.scrollTop;
    });
    requireValue(originScrollTop > 0, "原文窗口没有足够的滚动内容，无法验证阅读位置恢复。");

    const initialResponse = page.waitForResponse(lookupResponseMatcher(base.href), { timeout: 15000 });
    await page.locator("#find-cross-source").click();
    const initial = await initialResponse;
    requireValue(initial.ok(), `跨资料查询返回 HTTP ${initial.status()}`);
    const initialPayload = JSON.parse(initial.request().postData() || "{}");
    const initialResult = await initial.json();
    await page.locator("#cross-source-status").getByText("结果均来自原文").waitFor({ timeout: 10000 });
    requireValue(initialPayload.current_document_id === current.id && initialPayload.scope === "all",
      "默认查询没有沿用当前资料并查找全部其他资料。");
    requireValue(initialPayload.include_keyword === false, "默认查询应先显示精确原文匹配。");
    const initialTitles = exactTitles(initialResult);
    requireValue(!initialTitles.has(current.title), "默认结果包含了当前正在阅读的资料。");
    requireValue(sameMembers(initialTitles, allOtherTitles), "默认精确结果没有覆盖另外两份资料或混入未知来源。");
    for (const title of initialTitles) requireValue(allowedTitles.has(title), `结果引用了未导入资料：${title}`);

    await page.locator("#cross-source-keyword").check();
    const keywordLookup = await submitLookup(page, base.href);
    requireValue(keywordLookup.payload.include_keyword === true, "关键词检索选项没有传给服务端。");
    requireValue(keywordLookup.result.exact_matches.length > 0, "关键词检索时精确匹配结果意外为空。");
    requireValue(keywordLookup.result.keyword_matches.length > 0, "三份原创资料没有产生可核对的关键词结果。");
    requireValue((await resultTitles(page, "精确匹配")).size > 0, "界面没有显示精确匹配分组。");
    requireValue((await resultTitles(page, "关键词检索")).size > 0, "界面没有单独显示关键词检索分组。");
    await page.locator("#cross-source-keyword").uncheck();

    await page.locator("#cross-source-scope").selectOption("project");
    await page.locator("#cross-source-project-options").waitFor({ state: "visible" });
    const entryInputs = page.locator("#cross-source-entry-options input[type=checkbox]");
    for (let index = 0; index < await entryInputs.count(); index += 1) {
      const input = entryInputs.nth(index);
      if (await input.inputValue() !== fixture.project_entry_id && await input.isChecked()) await input.uncheck();
      if (await input.inputValue() === fixture.project_entry_id && !(await input.isChecked())) await input.check();
    }
    const projectLookup = await submitLookup(page, base.href);
    requireValue(projectLookup.payload.scope === "project"
      && projectLookup.payload.entry_ids?.length === 1
      && projectLookup.payload.entry_ids[0] === fixture.project_entry_id,
    "项目入口筛选没有提交指定入口。");
    const projectResultTitles = exactTitles(projectLookup.result);
    requireValue(sameMembers(projectResultTitles, projectTitles), "项目入口筛选结果与已导入资料的入口关联不一致。");

    await page.locator("#cross-source-scope").selectOption("collection");
    await page.locator("#cross-source-collection").selectOption(fixture.target_collection_id);
    const collectionLookup = await submitLookup(page, base.href);
    requireValue(collectionLookup.payload.scope === "collection"
      && collectionLookup.payload.collection_id === fixture.target_collection_id,
    "知识集合筛选没有提交指定集合。");
    const collectionResultTitles = exactTitles(collectionLookup.result);
    requireValue(sameMembers(collectionResultTitles, collectionTitles), "知识集合筛选结果与资料所属集合不一致。");

    await openResult(page, target.title);
    await page.waitForFunction(expected => document.querySelector("#reading-title")?.textContent === expected,
      target.title, { timeout: 10000 });
    const highlight = page.locator("#reading-body mark.reading-highlight");
    await highlight.waitFor({ state: "visible", timeout: 10000 });
    requireValue((await highlight.innerText()) === fixture.query, "点击结果后阅读器没有高亮精确原文。");
    requireValue(await page.locator("#reading-dialog").getAttribute("data-document-id") === target.id,
      "点击结果后阅读器没有打开目标来源。");

    await page.locator("#cross-source-back").click();
    await page.waitForFunction(expected => document.querySelector("#reading-title")?.textContent === expected,
      current.title, { timeout: 10000 });
    const restored = await page.locator("#reading-body").evaluate(body => body.scrollTop);
    requireValue(await page.locator("#reading-dialog").getAttribute("data-document-id") === current.id,
      "返回按钮没有恢复到原资料。");
    requireValue(Math.abs(restored - originScrollTop) <= 2,
      `返回原资料后阅读位置未恢复（原位置 ${originScrollTop}px，当前 ${restored}px）。`);
    requireValue((await page.locator("#reading-status").innerText()).includes("恢复阅读位置"),
      "返回原资料后没有显示位置恢复状态。");

    const noResultQuery = "跨资料查找烟测无匹配词q7m4";
    await page.locator("#cross-source-query").fill(noResultQuery);
    const emptyLookup = await submitLookup(page, base.href);
    requireValue(emptyLookup.payload.query === noResultQuery, "无结果查询词没有提交。");
    await page.locator("#cross-source-results .cross-source-empty").getByText("修改上方查询词再试").waitFor({ timeout: 10000 });
    await page.locator("#cross-source-query").fill(fixture.query);
    const retryLookup = await submitLookup(page, base.href);
    requireValue(retryLookup.payload.query === fixture.query && retryLookup.result.exact_matches.length > 0,
      "修改查询词后没有重新找到原文。");
    requireValue((await resultTitles(page, "精确匹配")).size > 0, "修改查询词后界面没有恢复原文结果。");

    requireValue(pageErrors.length === 0, `阅读器页面脚本出现异常：${pageErrors.join("；")}`);
    requireValue(consoleErrors.length === 0, `浏览器 console.error：${consoleErrors.join("；")}`);
    requireValue(serverErrors.length === 0, `浏览器请求出现 HTTP 5xx：${serverErrors.join("；")}`);

    console.log(`跨资料浏览器冒烟通过：从“${current.title}”选中原文，验证默认排除当前资料、精确/关键词分组、项目与集合筛选、点击高亮、返回恢复位置及修改查询词重试；console.error、pageerror、HTTP 5xx 均为 0。`);
  } finally {
    if (browser) await browser.close();
  }
}

async function main() {
  const [, , baseUrl, fixturePath] = process.argv;
  if (!baseUrl || !fixturePath) {
    fail("用法：node scripts/smoke-cross-source-lookup-browser.cjs <服务地址> <已导入资料.json>");
  }
  try {
    await run(baseUrl, fixturePath);
  } catch (error) {
    console.error(`跨资料浏览器冒烟失败：${error.message}`);
    process.exitCode = 1;
  }
}

main();
