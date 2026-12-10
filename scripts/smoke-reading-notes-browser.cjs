#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");

function fail(message) {
  throw new Error(message);
}

function requireValue(condition, message) {
  if (!condition) fail(message);
}

function responseFor(url, method) {
  return response => response.url() === url && response.request().method() === method;
}

async function createDocument(api, title, body) {
  const response = await api.post("/api/documents", { data: { title, body } });
  requireValue(response.status() === 201, `创建示例资料失败：HTTP ${response.status()}`);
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
  requireValue(selected, `阅读器里找不到要选择的原文：${quote}`);
}

async function saveNoteFromReader(page, baseUrl, document, quote, note) {
  await page.getByRole("button", { name: `阅读 ${document.title}`, exact: true }).click();
  await page.locator("#reading-dialog").waitFor({ state: "visible" });
  await page.waitForFunction(text => document.querySelector("#reading-body")?.innerText.includes(text), quote);
  requireValue((await page.locator("#reading-body").innerText()).includes(quote),
    `阅读器没有显示资料《${document.title}》的原文。`);
  await selectText(page, quote);
  await page.getByRole("button", { name: "写读书笔记", exact: true }).click();
  await page.locator("#reading-note-dialog").waitFor({ state: "visible" });
  requireValue((await page.locator("#reading-note-preview").innerText()) === quote,
    `选中文字没有完整带入《${document.title}》的笔记表单。`);
  await page.locator("#reading-note-text").fill(note);
  const saved = page.waitForResponse(responseFor(new URL("/api/reading-notes", baseUrl).href, "POST"));
  await page.locator("#save-reading-note-submit").click();
  const response = await saved;
  requireValue(response.status() === 201, `保存《${document.title}》的旁注失败：HTTP ${response.status()}`);
  const record = await response.json();
  requireValue(record.quote === quote && record.note === note && Number.isInteger(record.start),
    `《${document.title}》的摘录、旁注或原文位置没有保存完整。`);
  await page.locator("#reading-note-dialog").waitFor({ state: "hidden" });
  await page.locator("#reading-close").click();
  await page.locator("#reading-dialog").waitFor({ state: "hidden" });
  return record;
}

async function waitForCardCount(page, count, step) {
  try {
    await page.waitForFunction(expected =>
      document.querySelectorAll("#reading-notes-list .reading-note-card").length === expected,
    count, { timeout: 10000 });
  } catch {
    const actual = await page.locator("#reading-notes-list .reading-note-card").count();
    fail(`${step}后笔记数不符：预期 ${count} 条，实际 ${actual} 条。`);
  }
}

async function waitForQuotes(page, quotes, step) {
  try {
    await page.waitForFunction(expected => {
      const visible = [...document.querySelectorAll("#reading-notes-list .reading-note-quote-link")]
        .map(item => item.textContent);
      return expected.every(quote => visible.includes(quote));
    }, quotes, { timeout: 10000 });
  } catch {
    fail(`${step}后没有显示本次冒烟创建的全部摘录。`);
  }
}

async function waitForNoteText(page, note, step) {
  try {
    await page.waitForFunction(expected =>
      [...document.querySelectorAll("#reading-notes-list .reading-note-note")]
        .some(item => item.value === expected), note, { timeout: 10000 });
  } catch {
    const actual = await page.locator("#reading-notes-list .reading-note-note").evaluateAll(items => items.map(item => item.value));
    fail(`${step}后没有显示匹配的个人旁注（当前：${JSON.stringify(actual)}）。`);
  }
}

async function waitForNoteToDisappear(page, noteId) {
  await page.locator(`#reading-notes-list .reading-note-card[data-note-id="${noteId}"]`)
    .waitFor({ state: "detached", timeout: 10000 });
}

function waitForNotesResponse(page, baseUrl, params = {}) {
  const origin = new URL(baseUrl).origin;
  return page.waitForResponse(response => {
    const url = new URL(response.url());
    return url.origin === origin && url.pathname === "/api/reading-notes"
      && url.searchParams.size === Object.keys(params).length
      && Object.entries(params).every(([key, value]) => url.searchParams.get(key) === value);
  });
}

async function confirmNotesResponse(responsePromise) {
  const response = await responsePromise;
  requireValue(response.ok(), `读取项目笔记失败：HTTP ${response.status()}`);
}

async function openAndCheckLocation(page, document, record, quote) {
  const card = page.locator(`#reading-notes-list .reading-note-card[data-note-id="${record.id}"]`);
  await card.locator(".reading-note-quote-link").click();
  await page.locator("#reading-dialog").waitFor({ state: "visible" });
  await page.locator("#reading-body mark.reading-highlight").waitFor({ state: "visible" });
  requireValue((await page.locator("#reading-title").innerText()) === document.title,
    `摘录没有回到正确来源《${document.title}》。`);
  requireValue((await page.locator("#reading-body mark.reading-highlight").innerText()) === quote,
    `点击摘录后没有定位到《${document.title}》的正确原文。`);
  requireValue((await page.locator("#reading-status").innerText()).includes("已定位到摘录原文"),
    "阅读器没有确认摘录原文位置。");
  await page.locator("#reading-close").click();
  await page.locator("#reading-dialog").waitFor({ state: "hidden" });
}

function checkReaderLocation(actualUrl, expectedUrl, baseUrl, label) {
  const actual = new URL(actualUrl, baseUrl);
  const expected = new URL(expectedUrl, baseUrl);
  for (const key of ["document_id", "version", "paragraph_id", "start", "end"]) {
    requireValue(actual.searchParams.get(key) === expected.searchParams.get(key),
      `${label}没有保留来源 ${key}。`);
  }
}

async function openSummary(page, title) {
  await page.locator("#reading-summaries-nav").click();
  const summaryButton = page.locator("#reading-summary-list .reading-summary-list-item").filter({ hasText: title });
  await summaryButton.waitFor({ state: "visible" });
  await summaryButton.click();
  await page.locator("#reading-summary-editor").waitFor({ state: "visible" });
}

async function openSummarySource(page, baseUrl, source, document) {
  const links = page.locator("#reading-summary-sources a.reading-summary-source-link");
  const index = await links.evaluateAll((anchors, documentId) => anchors.findIndex(anchor => {
    if (!anchor.getClientRects().length) return false;
    return new URL(anchor.href, location.href).searchParams.get("document_id") === documentId;
  }), document.id);
  requireValue(index >= 0, `学习摘要没有显示返回《${document.title}》的来源链接。`);
  const link = links.nth(index);
  const href = await link.getAttribute("href");
  checkReaderLocation(href, source.reader_url, baseUrl, `学习摘要中的《${document.title}》链接`);
  await Promise.all([
    page.waitForURL(url => url.searchParams.get("document_id") === document.id),
    link.click(),
  ]);
  await page.locator("#reading-dialog").waitFor({ state: "visible" });
  requireValue((await page.locator("#reading-title").innerText()) === document.title,
    `学习摘要来源链接没有打开《${document.title}》。`);
  await page.locator("#reading-body mark.reading-highlight").waitFor({ state: "visible" });
  requireValue((await page.locator("#reading-body mark.reading-highlight").innerText()) === source.quote,
    `学习摘要来源链接没有定位到《${document.title}》对应的摘录。`);
}

async function run(baseUrl) {
  let playwright;
  try {
    const playwrightModule = process.env.PLAYWRIGHT_MODULE
      ? path.resolve(process.cwd(), process.env.PLAYWRIGHT_MODULE)
      : "playwright-core";
    playwright = require(playwrightModule);
  } catch (error) {
    fail(`无法载入 Playwright；请设置 PLAYWRIGHT_MODULE 指向现有的 playwright 模块：${error.message}`);
  }

  const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || playwright.chromium.executablePath();
  requireValue(fs.existsSync(executablePath), `找不到 Chromium 可执行文件：${executablePath}`);
  const localArchive = fs.readFileSync(path.resolve(__dirname, "../examples/reading_notes/local-archive.md"), "utf8").trim();
  const rainfall = fs.readFileSync(path.resolve(__dirname, "../examples/reading_notes/community-rainfall.md"), "utf8").trim();
  const runId = Date.now().toString(36);
  const archiveTitle = `档案数字化读书笔记冒烟 ${runId}`;
  const rainfallTitle = `社区雨量观察读书笔记冒烟 ${runId}`;
  const archiveQuote = "若文件后来重新扫描，不要悄悄用新文件覆盖旧版本；保留旧影像、记录替换原因和操作日期，才能解释引用者手里的副本为何不同。";
  const editedArchiveQuote = "保留旧影像、记录替换原因和操作日期";
  const rainfallQuote = "当邻近站点的数字明显不同，先保留两份原始记录，再核对时钟、刻度和维护日志。";
  const originalArchiveNote = "版本更新时保留旧影像和替换原因，方便交接复盘。";
  const rainfallNote = "先保留两份原始读数，再核查时钟和维护日志。";
  const editedArchiveNote = "旁注已编辑：把影像版本变更和交接复核分开记录。";
  const base = new URL(baseUrl);
  const api = await playwright.request.newContext({ baseURL: base.href });
  let browser;
  const createdDocuments = [];
  const createdNotes = [];
  const createdSummaries = [];
  let exportDirectory;
  let downloadedPath;

  try {
    const [archive, rain] = await Promise.all([
      createDocument(api, archiveTitle, localArchive),
      createDocument(api, rainfallTitle, rainfall),
    ]);
    createdDocuments.push(archive, rain);

    browser = await playwright.chromium.launch({
      headless: true,
      executablePath,
      args: ["--no-sandbox"],
    });
    const page = await browser.newPage({ acceptDownloads: true, viewport: { width: 1365, height: 900 } });
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(base.href, { waitUntil: "domcontentloaded" });
    await page.getByRole("button", { name: `阅读 ${archiveTitle}`, exact: true }).waitFor({ state: "visible", timeout: 15000 });

    const archiveRecord = await saveNoteFromReader(page, base.href, archive, archiveQuote, originalArchiveNote);
    createdNotes.push(archiveRecord);
    const rainRecord = await saveNoteFromReader(page, base.href, rain, rainfallQuote, rainfallNote);
    createdNotes.push(rainRecord);

    const initialNotes = waitForNotesResponse(page, base.href);
    await page.locator("#reading-notes-nav").click();
    await confirmNotesResponse(initialNotes);
    await waitForQuotes(page, [archiveQuote, rainfallQuote], "打开项目笔记页");
    const archiveFilter = waitForNotesResponse(page, base.href, { document_id: archive.id });
    await page.locator("#reading-notes-source").selectOption(archive.id);
    await confirmNotesResponse(archiveFilter);
    await waitForCardCount(page, 1, "按来源筛选");
    requireValue((await page.locator("#reading-notes-list").innerText()).includes(archiveQuote),
      "按来源筛选没有找到档案资料的摘录。");
    const keywordSearch = waitForNotesResponse(page, base.href, { document_id: archive.id, q: "交接复盘" });
    await page.locator("#reading-notes-search").fill("交接复盘");
    await confirmNotesResponse(keywordSearch);
    await waitForCardCount(page, 1, "按关键词搜索");
    await waitForNoteText(page, originalArchiveNote, "按关键词搜索");
    const emptySearch = waitForNotesResponse(page, base.href, { document_id: archive.id, q: "不存在的笔记词条" });
    await page.locator("#reading-notes-search").fill("不存在的笔记词条");
    await confirmNotesResponse(emptySearch);
    await waitForCardCount(page, 0, "搜索无匹配内容");
    requireValue((await page.locator(".reading-notes-empty").innerText()).includes("没有找到"),
      "没有匹配记录时没有显示空状态。");

    const allNotes = waitForNotesResponse(page, base.href);
    await page.locator("#reading-notes-search").fill("");
    await page.locator("#reading-notes-source").selectOption("all");
    await confirmNotesResponse(allNotes);
    await waitForQuotes(page, [archiveQuote, rainfallQuote], "清除筛选");
    await openAndCheckLocation(page, archive, archiveRecord, archiveQuote);
    await openAndCheckLocation(page, rain, rainRecord, rainfallQuote);

    const archiveCard = page.locator(`#reading-notes-list .reading-note-card[data-note-id="${archiveRecord.id}"]`);
    await archiveCard.locator(".reading-note-quote").fill(editedArchiveQuote);
    const editedQuoteResponsePromise = page.waitForResponse(response =>
      response.url() === new URL(`/api/reading-notes/${encodeURIComponent(archiveRecord.id)}`, base.href).href
      && response.request().method() === "PATCH"
      && response.request().postDataJSON()?.quote === editedArchiveQuote);
    await archiveCard.getByRole("button", { name: "保存摘录", exact: true }).click();
    const editedQuoteResponse = await editedQuoteResponsePromise;
    requireValue(editedQuoteResponse.status() === 200, `编辑摘录失败：HTTP ${editedQuoteResponse.status()}`);
    const editedArchiveRecord = await editedQuoteResponse.json();
    const expectedEditedStart = localArchive.indexOf(editedArchiveQuote);
    requireValue(editedArchiveRecord.quote === editedArchiveQuote
      && editedArchiveRecord.start === expectedEditedStart
      && editedArchiveRecord.end === expectedEditedStart + editedArchiveQuote.length
      && editedArchiveRecord.paragraph_id === archiveRecord.paragraph_id
      && editedArchiveRecord.source_version === archiveRecord.source_version
      && editedArchiveRecord.location_valid,
    "编辑摘录后没有保留正确的原文字符位置、段落和来源版本。");

    const editSearch = waitForNotesResponse(page, base.href, { q: "交接复盘" });
    await page.locator("#reading-notes-search").fill("交接复盘");
    await confirmNotesResponse(editSearch);
    await waitForCardCount(page, 1, "编辑前恢复旁注关键词筛选");
    const filteredArchiveCard = page.locator(`#reading-notes-list .reading-note-card[data-note-id="${archiveRecord.id}"]`);
    await filteredArchiveCard.locator(".reading-note-note").fill(editedArchiveNote);
    const editedResponsePromise = page.waitForResponse(response =>
      response.url() === new URL(`/api/reading-notes/${encodeURIComponent(archiveRecord.id)}`, base.href).href
      && response.request().method() === "PATCH");
    const refreshedFilter = waitForNotesResponse(page, base.href, { q: "交接复盘" });
    await filteredArchiveCard.getByRole("button", { name: "保存旁注", exact: true }).click();
    const editedResponse = await editedResponsePromise;
    requireValue(editedResponse.status() === 200, `编辑旁注失败：HTTP ${editedResponse.status()}`);
    await confirmNotesResponse(refreshedFilter);
    await waitForCardCount(page, 0, "编辑旁注后重新应用关键词筛选");

    await page.reload({ waitUntil: "domcontentloaded" });
    const reloadedNotes = waitForNotesResponse(page, base.href);
    await page.locator("#reading-notes-nav").click();
    await confirmNotesResponse(reloadedNotes);
    await waitForQuotes(page, [editedArchiveQuote, rainfallQuote], "刷新后重新打开项目笔记页");
    const restoredArchiveCard = page.locator(`#reading-notes-list .reading-note-card[data-note-id="${archiveRecord.id}"]`);
    requireValue((await restoredArchiveCard.locator(".reading-note-quote").inputValue()) === editedArchiveQuote,
      "刷新页面后没有保留编辑后的原文摘录。");
    requireValue((await restoredArchiveCard.locator(".reading-note-note").inputValue()) === editedArchiveNote,
      "刷新页面后没有保留已编辑的旁注。");
    await openAndCheckLocation(page, archive, editedArchiveRecord, editedArchiveQuote);

    const summaryTitle = `资料交接与观察记录 ${runId}`;
    const summaryBody = "先保留原始资料和版本变化，确保交接时可以复核。\n\n对异常读数同时保存原始记录，再核对设备时钟与维护日志。";
    await page.locator(`#reading-notes-list .reading-note-card[data-note-id="${archiveRecord.id}"] [data-reading-summary-note-id]`).check();
    await page.locator(`#reading-notes-list .reading-note-card[data-note-id="${rainRecord.id}"] [data-reading-summary-note-id]`).check();
    await page.locator("#reading-summary-title").fill(summaryTitle);
    const createSummaryPromise = page.waitForResponse(response =>
      response.url() === new URL("/api/reading-summaries", base.href).href
      && response.request().method() === "POST");
    await page.locator("#create-reading-summary").click();
    const createSummaryResponse = await createSummaryPromise;
    requireValue(createSummaryResponse.status() === 201,
      `创建主题学习摘要失败：HTTP ${createSummaryResponse.status()}`);
    const createdSummary = await createSummaryResponse.json();
    createdSummaries.push(createdSummary);
    requireValue(createdSummary.title === summaryTitle && createdSummary.sources.length === 2,
      "新建学习摘要没有保留主题或两条笔记来源。");
    requireValue(createdSummary.body.includes(editedArchiveNote) && createdSummary.body.includes(rainfallNote),
      "新建学习摘要没有把所选笔记整理进正文。");
    requireValue(createdSummary.sources.some(source => source.document_id === archive.id
      && source.quote === editedArchiveQuote && source.note === editedArchiveNote)
      && createdSummary.sources.some(source => source.document_id === rain.id
      && source.quote === rainfallQuote && source.note === rainfallNote),
    "学习摘要没有保留两份资料对应的原文摘录和旁注。");
    await page.locator("#reading-summary-editor").fill(summaryBody);
    const saveSummaryPromise = page.waitForResponse(response =>
      response.url() === new URL(`/api/reading-summaries/${encodeURIComponent(createdSummary.id)}`, base.href).href
      && response.request().method() === "PATCH");
    await page.locator("#reading-summary-save").click();
    const saveSummaryResponse = await saveSummaryPromise;
    requireValue(saveSummaryResponse.status() === 200, `保存学习摘要修改失败：HTTP ${saveSummaryResponse.status()}`);
    const savedSummary = await saveSummaryResponse.json();
    requireValue(savedSummary.body === summaryBody
      && (await page.locator("#reading-summary-save-status").innerText()) === "已保存",
    "网页没有保存编辑后的主题摘要正文。");
    requireValue(await page.locator("#reading-summary-sources .reading-summary-source").count() === 2,
      "学习摘要页面没有展示两条关联来源。");

    const summaryExportDirectory = path.resolve(__dirname, "../.tmp/reading-notes-smoke");
    fs.mkdirSync(summaryExportDirectory, { recursive: true });
    const summaryDownloadPath = path.join(summaryExportDirectory, `reading-summary-${process.pid}.md`);
    try {
      const summaryDownloadPromise = page.waitForEvent("download");
      await page.locator("#reading-summary-download").click();
      const summaryDownload = await summaryDownloadPromise;
      await summaryDownload.saveAs(summaryDownloadPath);
      const summaryMarkdown = fs.readFileSync(summaryDownloadPath, "utf8");
      requireValue(summaryMarkdown.includes(`# ${summaryTitle}`) && summaryMarkdown.includes(summaryBody),
        "学习摘要 Markdown 下载没有包含已保存的主题和正文。");
      for (const [source, document] of [[createdSummary.sources.find(item => item.document_id === archive.id), archive],
        [createdSummary.sources.find(item => item.document_id === rain.id), rain]]) {
        const sourceHeading = `### [${document === archive ? 1 : 2}] ${document.title}`;
        const headingIndex = summaryMarkdown.indexOf(sourceHeading);
        requireValue(headingIndex >= 0, `下载的 Markdown 缺少《${document.title}》的来源说明。`);
        const provenanceLine = summaryMarkdown.slice(headingIndex).split(/\r?\n/)
          .find(line => line.startsWith("出处："));
        requireValue(provenanceLine, `下载的 Markdown 缺少《${document.title}》的出处链接。`);
        const readerLink = provenanceLine.match(/\]\(([^)]+)\)/);
        requireValue(readerLink, `下载的 Markdown 中《${document.title}》的出处链接格式不正确。`);
        checkReaderLocation(readerLink[1], source.reader_url, base.href, `Markdown 中《${document.title}》的来源`);
      }
    } finally {
      fs.rmSync(summaryDownloadPath, { force: true });
      if (fs.existsSync(summaryExportDirectory) && fs.readdirSync(summaryExportDirectory).length === 0) {
        fs.rmdirSync(summaryExportDirectory);
      }
    }

    for (const [source, document] of [[createdSummary.sources.find(item => item.document_id === archive.id), archive],
      [createdSummary.sources.find(item => item.document_id === rain.id), rain]]) {
      await openSummary(page, summaryTitle);
      await openSummarySource(page, base.href, source, document);
      await page.goto(base.href, { waitUntil: "domcontentloaded" });
      await page.locator("#health").filter({ hasText: "本地索引已就绪" }).waitFor({ state: "visible" });
    }

    const rainCard = page.locator(`#reading-notes-list .reading-note-card[data-note-id="${rainRecord.id}"]`);
    await page.locator("#reading-notes-nav").click();
    await waitForQuotes(page, [editedArchiveQuote, rainfallQuote], "验证摘要来源后返回读书笔记页");
    await rainCard.getByRole("button", { name: "删除笔记", exact: true }).click();
    await waitForNoteToDisappear(page, rainRecord.id);
    requireValue((await page.locator("#reading-notes-list").locator(`[data-note-id="${rainRecord.id}"]`).count()) === 0,
      "删除的摘录仍显示在项目笔记页。");

    exportDirectory = path.resolve(__dirname, "../.tmp/reading-notes-smoke");
    fs.mkdirSync(exportDirectory, { recursive: true });
    downloadedPath = path.join(exportDirectory, `reading-notes-export-${process.pid}.md`);
    const downloadPromise = page.waitForEvent("download");
    await page.locator("#reading-notes-export").click();
    const download = await downloadPromise;
    await download.saveAs(downloadedPath);
    const markdown = fs.readFileSync(downloadedPath, "utf8");
    requireValue(markdown.includes("### 原文摘录") && markdown.includes(editedArchiveQuote),
      "下载的 Markdown 没有保留原文摘录。");
    requireValue(markdown.includes("### 我的旁注") && markdown.includes(editedArchiveNote),
      "下载的 Markdown 没有保留编辑后的个人旁注。");
    const provenanceLine = markdown.split(/\r?\n/).find(line => line.includes(`打开《${archiveTitle}》`));
    requireValue(provenanceLine, "下载的 Markdown 没有标明资料出处。");
    const readerLink = provenanceLine.match(/\]\(([^)]+)\)/);
    requireValue(readerLink, "下载的 Markdown 出处缺少阅读器链接。");
    const exportedLocation = new URL(readerLink[1], base.href);
    requireValue(exportedLocation.searchParams.get("document_id") === editedArchiveRecord.document_id
      && exportedLocation.searchParams.get("version") === String(editedArchiveRecord.source_version)
      && exportedLocation.searchParams.get("paragraph_id") === editedArchiveRecord.paragraph_id
      && exportedLocation.searchParams.get("start") === String(editedArchiveRecord.start)
      && exportedLocation.searchParams.get("end") === String(editedArchiveRecord.end),
    "下载的 Markdown 出处链接没有包含与笔记记录一致的来源 ID、版本和段落字符位置。");
    requireValue(provenanceLine.includes(`原文字符 ${editedArchiveRecord.start}–${editedArchiveRecord.end}`)
      && provenanceLine.includes(`原文版本 ${editedArchiveRecord.source_version}`),
    "下载的 Markdown 出处说明与笔记记录的字符位置或来源版本不一致。");
    requireValue(!markdown.includes(rainfallTitle),
      "已删除的笔记仍出现在 Markdown 导出中。");

    const replacement = "复核时应另记设备维护日期，并把新测量与原始读数并列保存。";
    const changedArchive = localArchive.replace(editedArchiveQuote, replacement);
    requireValue(changedArchive !== localArchive, "档案示例中找不到要替换的原文摘录。");
    const changedSource = await api.put(`/api/documents/${encodeURIComponent(archive.id)}`, {
      data: { title: archive.title, body: changedArchive, entry_ids: [] },
    });
    requireValue(changedSource.status() === 200,
      `更新来源以验证失效定位失败：HTTP ${changedSource.status()}`);

    await page.reload({ waitUntil: "domcontentloaded" });
    const invalidLocationNotes = waitForNotesResponse(page, base.href);
    await page.locator("#reading-notes-nav").click();
    await confirmNotesResponse(invalidLocationNotes);
    await waitForQuotes(page, [editedArchiveQuote], "来源更新后重新打开项目笔记页");
    const staleArchiveCard = page.locator(
      `#reading-notes-list .reading-note-card[data-note-id="${archiveRecord.id}"]`,
    );
    requireValue((await staleArchiveCard.locator(".reading-note-invalid").innerText())
      .includes("不会跳到其他段落"), "来源更新后没有提示原文定位已失效。");
    await staleArchiveCard.locator(".reading-note-quote-link").click();
    await page.locator("#reading-dialog").waitFor({ state: "visible" });
    await page.locator("#reading-status").waitFor({ state: "visible" });
    await page.waitForFunction(() => document.querySelector("#reading-status")?.innerText
      .includes("原文位置已失效"));
    requireValue((await page.locator("#reading-title").innerText()) === archive.title,
      "来源更新后点击摘录没有打开原来源。");
    requireValue((await page.locator("#reading-body").innerText()).includes(replacement),
      "来源更新后阅读器没有显示最新原文。");
    requireValue(await page.locator("#reading-body mark.reading-highlight").count() === 0,
      "来源更新后旧位置错误地高亮了其他段落。");
    requireValue((await page.locator("#reading-status").innerText())
      .includes("不会跳到其他段落"), "阅读器没有说明旧摘录位置已经失效。");
    requireValue(pageErrors.length === 0, `页面脚本出现异常：${pageErrors.join("；")}`);

    console.log("读书笔记浏览器冒烟通过：完成两份资料的摘录、筛选、搜索、定位、编辑、主题摘要创建与修改、摘要来源回链、Markdown 下载、删除及来源变更后的失效定位检查。");
  } finally {
    if (browser) await browser.close();
    if (downloadedPath) fs.rmSync(downloadedPath, { force: true });
    if (exportDirectory && fs.existsSync(exportDirectory) && fs.readdirSync(exportDirectory).length === 0) {
      fs.rmdirSync(exportDirectory);
    }
    for (const summary of createdSummaries) {
      const response = await api.delete(`/api/reading-summaries/${encodeURIComponent(summary.id)}`);
      if (![204, 404].includes(response.status())) {
        console.error(`清理冒烟摘要失败：HTTP ${response.status()}`);
      }
    }
    for (const note of createdNotes) {
      const response = await api.delete(`/api/reading-notes/${encodeURIComponent(note.id)}`);
      if (![204, 404].includes(response.status())) {
        console.error(`清理冒烟笔记失败：HTTP ${response.status()}`);
      }
    }
    for (const document of createdDocuments) {
      const response = await api.delete(`/api/documents/${encodeURIComponent(document.id)}`);
      if (![204, 404].includes(response.status())) {
        console.error(`清理冒烟资料《${document.title}》失败：HTTP ${response.status()}`);
      }
    }
    await api.dispose();
  }
}

async function main() {
  const [, , baseUrl] = process.argv;
  if (!baseUrl) fail("用法：node scripts/smoke-reading-notes-browser.cjs <服务地址>");
  try {
    await run(baseUrl);
  } catch (error) {
    console.error(`读书笔记浏览器冒烟失败：${error.message}`);
    process.exitCode = 1;
  }
}

main();
