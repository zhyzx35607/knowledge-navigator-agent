#!/usr/bin/env node
"use strict";

const fs = require("node:fs");
const path = require("node:path");

function requireValue(condition, message) {
  if (!condition) throw new Error(message);
}

async function run() {
  const [baseUrl, archive, manifestPath, outputDirectory] = process.argv.slice(2);
  requireValue(baseUrl && archive && manifestPath && outputDirectory,
    "请通过 python scripts/smoke_note_link_navigation.py --browser 启动浏览器冒烟。");
  const modulePath = process.env.PLAYWRIGHT_MODULE || "playwright-core";
  const playwright = require(modulePath.startsWith(".") ? path.resolve(modulePath) : modulePath);
  const executablePath = process.env.PLAYWRIGHT_EXECUTABLE_PATH || playwright.chromium.executablePath();
  requireValue(fs.existsSync(executablePath), `找不到 Chromium：${executablePath}`);
  const fixtures = JSON.parse(fs.readFileSync(manifestPath, "utf8")).documents;
  const consoleErrors = [];
  const pageErrors = [];
  const clientErrors = [];
  const serverErrors = [];
  const screenshots = [];
  const steps = [];
  const browser = await playwright.chromium.launch({
    headless: true, executablePath, args: ["--no-sandbox"],
  });
  const page = await browser.newPage({ viewport: { width: 1500, height: 1050 } });
  page.setDefaultTimeout(15000);
  page.on("console", message => {
    if (message.type() === "error") consoleErrors.push(message.text());
  });
  page.on("pageerror", error => pageErrors.push(error.message));
  page.on("response", response => {
    if (response.status() >= 400 && response.status() < 500) {
      clientErrors.push(`HTTP ${response.status()} ${response.url()}`);
    }
    if (response.status() >= 500) serverErrors.push(`HTTP ${response.status()} ${response.url()}`);
  });
  const report = {
    passed: false, browser: "Chromium", executable: executablePath,
    console_errors: consoleErrors, page_errors: pageErrors, http_5xx: serverErrors,
    http_4xx: clientErrors,
    steps, screenshots,
  };
  let runError;

  async function getDocuments() {
    const response = await page.request.get(new URL("/api/documents", baseUrl).href);
    if (response.status() >= 500) serverErrors.push(`HTTP ${response.status()} ${response.url()}`);
    requireValue(response.status() === 200, `读取资料失败：HTTP ${response.status()}`);
    return response.json();
  }

  async function screenshot(name) {
    const filename = `${name}.png`;
    await page.screenshot({ path: path.join(outputDirectory, filename), fullPage: true });
    screenshots.push(filename);
  }

  try {
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.locator("#file-input").setInputFiles(archive);
    await page.locator("#import-dialog").waitFor({ state: "visible" });
    requireValue((await page.locator("#import-preview").innerText()).includes("中文知识库.zip"),
      "导入预览没有显示中文 ZIP 文件名");
    const importResponse = page.waitForResponse(response =>
      new URL(response.url()).pathname === "/api/documents/import"
      && response.request().method() === "POST");
    await page.locator("#submit-import").click();
    const response = await importResponse;
    requireValue(response.status() === 201, `UI ZIP 导入失败：HTTP ${response.status()}`);
    const imported = await response.json();
    requireValue(imported.count === 4 && imported.imported.length === 4, "UI 没有导入全部四篇笔记");
    await page.locator("#import-dialog").waitFor({ state: "hidden" });
    const before = await getDocuments();
    const documents = Object.fromEntries(imported.imported.map(document => [document.source_path, document]));
    requireValue(Object.keys(documents).sort().join("\n") === fixtures.map(fixture => fixture.source_path).sort().join("\n"),
      "UI ZIP 导入没有保留中文相对路径");
    for (const fixture of fixtures) {
      const document = before.find(item => item.id === documents[fixture.source_path].id);
      requireValue(document.body === fixture.body && document.version === 1,
        `UI 导入改变了正文或版本：${fixture.source_path}`);
    }
    steps.push("通过真实文件选择器和导入确认框导入中文目录 ZIP（四篇 Markdown）");

    async function waitReader(sourcePath, highlightedText) {
      const fixture = fixtures.find(item => item.source_path === sourcePath);
      const document = documents[sourcePath];
      const status = fixture.outgoing || fixture.incoming
        ? `找到 ${fixture.outgoing} 条出链、${fixture.incoming} 条入链。`
        : "没有找到相对 Markdown 笔记链接。";
      await page.waitForFunction(expected => {
        const reader = document.querySelector("#reading-dialog");
        return reader.open && reader.dataset.documentId === expected.id
          && document.querySelector("#reading-note-links-status").textContent === expected.status;
      }, { id: document.id, status });
      requireValue(await page.locator("#reading-title").textContent() === document.title, "阅读器标题不正确");
      requireValue(await page.locator("#reading-body").textContent() === fixture.body, "阅读器显示的原文发生变化");
      requireValue(await page.locator("#reading-note-links-source").textContent() === `来源路径：${sourcePath}`,
        "阅读器来源路径不正确");
      requireValue(await page.locator("#reading-note-links-outgoing .reading-note-link").count() === fixture.outgoing,
        `UI 出链数量错误：${sourcePath}`);
      requireValue(await page.locator("#reading-note-links-incoming .reading-note-link").count() === fixture.incoming,
        `UI 入链数量错误：${sourcePath}`);
      requireValue(!(await page.locator("#reading-error").isVisible()), "阅读器显示了错误");
      if (highlightedText) {
        requireValue(await page.locator("#reading-body mark.reading-highlight-active").textContent() === highlightedText,
          `原文定位不准确：${sourcePath}`);
        requireValue(await page.locator("#reading-status").textContent() === "已定位到摘录原文。", "没有显示原文定位状态");
      }
    }

    async function openLibrary(sourcePath) {
      if (await page.locator("#reading-dialog").isVisible()) {
        await page.locator("#reading-close").click();
        await page.locator("#reading-dialog").waitFor({ state: "hidden" });
      }
      await page.getByRole("button", { name: `阅读 ${documents[sourcePath].title}`, exact: true }).click();
      await waitReader(sourcePath);
    }

    function card(direction, title) {
      return page.locator(`#reading-note-links-${direction} .reading-note-link`)
        .filter({ has: page.locator("strong", { hasText: new RegExp(`^${title.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}$`) }) });
    }

    async function follow(direction, title, target, highlightedText) {
      await card(direction, title).getByRole("button", {
        name: direction === "outgoing" ? "打开目标笔记" : "回到引用位置", exact: true,
      }).click();
      await waitReader(target, highlightedText);
    }

    const home = "中文知识库/首页.md";
    const method = "中文知识库/方法/检索方法.md";
    const project = "中文知识库/项目/周末项目.md";
    const isolated = "中文知识库/孤立笔记.md";
    const homeContext = fixtures.find(item => item.source_path === home).body.split("\n\n")[2];
    const methodContext = fixtures.find(item => item.source_path === method).body.split("\n\n")[3];

    await openLibrary(home);
    requireValue(await card("outgoing", "检索方法的原文核对步骤").locator(".reading-note-link-context").textContent() === homeContext,
      "出链没有显示实际引用段落");
    await screenshot("01-home-bidirectional-links");
    await follow("outgoing", "检索方法的原文核对步骤", method, "## 核对原文");
    steps.push("首页出链打开检索方法并精确高亮中文标题锚点");
    await screenshot("02-method-heading-anchor");
    requireValue(await card("incoming", "首页.md").locator(".reading-note-link-context").textContent() === homeContext,
      "入链没有显示首页的实际引用段落");
    await follow("incoming", "首页.md", home, homeContext);
    steps.push("检索方法入链返回首页并精确高亮来源上下文");
    await screenshot("03-home-incoming-source-context");
    await follow("outgoing", "检索方法的原文核对步骤", method, "## 核对原文");
    await follow("outgoing", "周末项目的验收清单", project, "## 验收清单");
    steps.push("跨嵌套目录的 ../ 出链打开项目并高亮验收清单锚点");
    await screenshot("04-project-anchor-and-broken-links");
    for (const [title, reason] of [["待补资料", "目标笔记不存在。"], ["待补章节", "找不到标题片段「待补章节」。"]]) {
      const broken = card("outgoing", title);
      requireValue(await broken.locator(".reading-note-link-unavailable").textContent() === reason,
        `断链原因不准确：${title}`);
      requireValue(await broken.getByRole("button").count() === 0, `断链仍允许错误导航：${title}`);
    }
    steps.push("缺失文件与缺失标题分别解释原因且均不提供误导跳转按钮");
    await follow("incoming", "检索方法.md", method, methodContext);
    steps.push("项目入链返回方法笔记并精确高亮引用段落");
    await screenshot("05-method-incoming-source-context");
    await openLibrary(isolated);
    requireValue(await page.locator("#reading-note-links button").count() === 0, "孤立笔记意外出现导航按钮");
    steps.push("孤立笔记正常显示入链/出链空状态");
    await screenshot("06-isolated-note-empty-state");
    await page.locator("#reading-close").click();
    await page.waitForLoadState("networkidle");
    const after = await getDocuments();
    requireValue(JSON.stringify(after) === JSON.stringify(before), "浏览器导航修改了资料正文或元数据");
    report.documents_unchanged = true;
    requireValue(consoleErrors.length === 0, `浏览器 console error：${consoleErrors.join("；")}`);
    requireValue(pageErrors.length === 0, `浏览器 pageerror：${pageErrors.join("；")}`);
    requireValue(serverErrors.length === 0, `HTTP 5xx：${serverErrors.join("；")}`);
    report.passed = true;
  } catch (error) {
    runError = error;
    report.error = error.stack || error.message;
    await screenshot("failure").catch(() => {});
  } finally {
    await browser.close();
    fs.writeFileSync(path.join(outputDirectory, "browser-report.json"), `${JSON.stringify(report, null, 2)}\n`);
  }
  if (runError) throw runError;
  process.stdout.write(`Chromium 笔记链接导航通过：${steps.length} 项操作，${screenshots.length} 张截图，零浏览器错误。\n`);
}

run().catch(error => {
  process.stderr.write(`${error.stack || error.message}\n`);
  process.exitCode = 1;
});
