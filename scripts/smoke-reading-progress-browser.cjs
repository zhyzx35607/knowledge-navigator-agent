#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}

async function readProgress(api, documentId) {
  const response = await api.get(`/api/reading-progress/${encodeURIComponent(documentId)}`);
  requireValue(response.ok(), `读取阅读进度失败：HTTP ${response.status()}`);
  return response.json();
}

async function scrollToParagraph(page, paragraphId) {
  const body = page.locator("#reading-body");
  const paragraph = body.locator(`[data-paragraph-id="${paragraphId}"]`);
  await body.dispatchEvent("wheel", { deltaY: 1 });
  await paragraph.evaluate(element => element.scrollIntoView({ block: "start" }));
  await page.waitForFunction(expected => {
    const bodyElement = document.querySelector("#reading-body");
    const bodyTop = bodyElement.getBoundingClientRect().top + 8;
    return [...bodyElement.querySelectorAll("[data-paragraph-id]")]
      .find(item => item.getBoundingClientRect().bottom > bodyTop)?.dataset.paragraphId === expected;
  }, paragraphId);
}

async function waitForLibraryProgress(page, title, percent, paragraphId) {
  const paragraphNumber = Number((/^p(\d+)$/.exec(paragraphId) || [])[1]);
  await page.waitForFunction(expected => {
    const row = [...document.querySelectorAll("#documents .document-row")]
      .find(item => item.innerText.includes(expected.title));
    return row?.querySelector(".document-progress-bar")?.getAttribute("aria-valuenow") === String(expected.percent)
      && row.querySelector(".document-progress")?.innerText.includes(`最近位置 第 ${expected.paragraphNumber} 段`);
  }, { title, percent, paragraphNumber });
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
  const rainfallTitle = `社区雨量观察进度冒烟 ${runId}.md`;
  const controlTitle = `未读筛选对照冒烟 ${runId}`;
  const examplePath = path.resolve(__dirname, "../examples/reading_notes/community-rainfall.md");
  const createdDocumentIds = [];
  let browser;
  let runError;

  try {
    const imported = await api.post("/api/documents/import", {
      data: {
        files: [{
          filename: rainfallTitle,
          content_base64: fs.readFileSync(examplePath).toString("base64"),
        }],
      },
    });
    requireValue(imported.status() === 201, `导入仓库雨量示例失败：HTTP ${imported.status()}`);
    const rainfall = (await imported.json()).imported[0];
    createdDocumentIds.push(rainfall.id);

    const controlResponse = await api.post("/api/documents", {
      data: {
        title: controlTitle,
        body: Array.from({ length: 6 }, (_, index) =>
          `校准记录第${index + 1}段。${"维护日志、仪器刻度与观测时间都应保留。".repeat(24)}`
        ).join("\n\n"),
      },
    });
    requireValue(controlResponse.status() === 201, `创建筛选对照资料失败：HTTP ${controlResponse.status()}`);
    const control = await controlResponse.json();
    createdDocumentIds.push(control.id);

    browser = await playwright.chromium.launch({ headless: true, executablePath, args: ["--no-sandbox"] });
    const page = await browser.newPage({ viewport: { width: 1365, height: 420 } });
    const pageErrors = [];
    page.on("pageerror", error => pageErrors.push(error.message));
    await page.goto(base.href, { waitUntil: "domcontentloaded" });
    const rainfallButton = page.getByRole("button", { name: `阅读 ${rainfallTitle}`, exact: true });
    await rainfallButton.waitFor({ state: "visible", timeout: 15000 });

    await rainfallButton.click();
    await page.locator("#reading-dialog").waitFor({ state: "visible" });
    await page.locator('#reading-body [data-paragraph-id="p0002"]').waitFor({ state: "attached" });
    await scrollToParagraph(page, "p0002");
    await page.locator("#reading-save-progress").click();
    await page.waitForFunction(() => document.querySelector("#reading-status")?.innerText === "阅读进度已保存。");
    const positionSaved = await readProgress(api, rainfall.id);
    requireValue(positionSaved.current_paragraph_id === "p0002"
      && positionSaved.paragraph_count > 0
      && positionSaved.progress_percent === 0,
    "滚动后显式保存没有记录社区雨量示例的 p0002 位置。");

    await page.locator("#reading-mark-read").click();
    await page.waitForFunction(() => document.querySelector("#reading-status")?.innerText === "已标记 p0002 为已读。");
    const rainfallProgress = await readProgress(api, rainfall.id);
    const expectedRainfallPercent = Math.round(100 / rainfallProgress.paragraph_count);
    requireValue(rainfallProgress.current_paragraph_id === "p0002"
      && rainfallProgress.paragraph_count === positionSaved.paragraph_count
      && rainfallProgress.read_paragraph_ids.includes("p0002")
      && rainfallProgress.progress_percent === expectedRainfallPercent,
    "社区雨量示例的已读段落或进度百分比不正确。");
    await waitForLibraryProgress(page, rainfallTitle, expectedRainfallPercent, "p0002");

    await page.locator("#reading-close").click();
    await page.locator("#reading-dialog").waitFor({ state: "hidden" });
    await page.getByRole("button", { name: `阅读 ${rainfallTitle}`, exact: true }).click();
    await page.locator("#reading-dialog").waitFor({ state: "visible" });
    await page.waitForFunction(() => document.querySelector("#reading-status")?.innerText.includes("已恢复到 p0002"));
    await page.waitForFunction(() => {
      const body = document.querySelector("#reading-body");
      const top = body.getBoundingClientRect().top + 8;
      return [...body.querySelectorAll("[data-paragraph-id]")]
        .find(item => item.getBoundingClientRect().bottom > top)?.dataset.paragraphId === "p0002";
    });
    await page.locator("#reading-close").click();
    await page.locator("#reading-dialog").waitFor({ state: "hidden" });

    await page.getByRole("button", { name: `阅读 ${controlTitle}`, exact: true }).click();
    await page.locator("#reading-dialog").waitFor({ state: "visible" });
    for (let index = 1; index <= 6; index += 1) {
      const paragraphId = `p${String(index).padStart(4, "0")}`;
      await scrollToParagraph(page, paragraphId);
      await page.locator("#reading-mark-read").click();
      await page.waitForFunction(expected =>
        document.querySelector("#reading-status")?.innerText === `已标记 ${expected} 为已读。`, paragraphId);
    }
    const completedProgress = await readProgress(api, control.id);
    requireValue(completedProgress.paragraph_count === 6
      && completedProgress.read_paragraph_ids.length === 6
      && completedProgress.progress_percent === 100,
    "筛选对照资料没有正确保存为全部已读。");
    await waitForLibraryProgress(page, controlTitle, 100, "p0006");
    await page.locator("#reading-close").click();
    await page.locator("#reading-dialog").waitFor({ state: "hidden" });

    await page.locator("#reading-progress-filter").selectOption("unread");
    await page.locator("#documents").getByRole("button", { name: `阅读 ${rainfallTitle}`, exact: true })
      .waitFor({ state: "visible" });
    requireValue(await page.locator("#documents").getByRole("button", { name: `阅读 ${controlTitle}`, exact: true }).count() === 0,
      "未读筛选仍显示了 100% 已读的对照资料。");
    await page.locator("#documents").getByRole("button", { name: `阅读 ${rainfallTitle}`, exact: true }).waitFor();
    await waitForLibraryProgress(page, rainfallTitle, expectedRainfallPercent, "p0002");
    requireValue(pageErrors.length === 0, `浏览器运行时错误：${pageErrors.join("；")}`);

    process.stdout.write(`阅读进度浏览器冒烟通过：仓库雨量示例保存并恢复到 p0002（${expectedRainfallPercent}%），未读筛选保留未完成来源并排除已读来源。\n`);
  } catch (error) {
    runError = error;
    throw error;
  } finally {
    if (browser) await browser.close();
    const cleanupErrors = [];
    for (const documentId of createdDocumentIds) {
      try {
        const response = await api.delete(`/api/documents/${encodeURIComponent(documentId)}`);
        if (response.status() !== 204 && response.status() !== 404) {
          cleanupErrors.push(`删除冒烟资料失败：HTTP ${response.status()}`);
        }
      } catch (error) {
        cleanupErrors.push(`删除冒烟资料失败：${error.message}`);
      }
    }
    await api.dispose();
    if (cleanupErrors.length) {
      if (runError) process.stderr.write(`${cleanupErrors.join("\n")}\n`);
      else throw new Error(cleanupErrors.join("\n"));
    }
  }
}

const baseUrl = process.env.BASE_URL || "http://127.0.0.1:8000";
run(baseUrl).catch(error => {
  process.stderr.write(`${error.message}\n`);
  process.exitCode = 1;
});
