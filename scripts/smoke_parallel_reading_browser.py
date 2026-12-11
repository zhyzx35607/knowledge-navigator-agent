#!/usr/bin/env python3
"""在隔离数据库中通过真实应用验证并排阅读与对照笔记。"""
from __future__ import annotations

import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = ROOT / "examples" / "comparison_reading"
PROJECT_TITLE = "项目组资料共享规则.md"
PLATFORM_TITLE = "平台资料访问规则.md"
PASSAGES = (
    {
        "left": "负责人撤销共享权限后，资料管理员应在 2 个工作日内通知接收人删除下载到本地的副本和导出文件。协作空间中的同步缓存应在下一次每日同步时清除。",
        "right": "负责人撤销共享权限后，平台应立即停止在线访问。已下载的本地副本由接收人在 5 个工作日内删除；平台生成的加密备份保留 30 日，之后自动清除。",
    },
    {
        "left": "接收人应回复确认已删除本地副本。若项目仍需保留某份材料，应在权限撤销前申请新的书面授权。",
        "right": "如需继续使用资料，成员必须重新申请访问权限。访问恢复前，不得使用已下载的副本开展工作。",
    },
    {
        "left": "依法必须留存的记录由资料管理员单独登记，并限制为只读。例外记录不得继续用于项目分析。",
        "right": "依法必须留存的记录由平台管理员标记为只读，并在留存期限届满后清除。留存期间不得提供给项目成员继续分析。",
    },
)
NOTES = (
    {
        "similarities": "两份规则都要求权限撤销后处理本地材料。",
        "differences": "项目组规则规定两个工作日内通知删除，平台规则规定立即停止在线访问并在五个工作日内删除副本。",
        "judgment": "我会分别记录在线权限和离线副本的处置时限。",
    },
    {
        "similarities": "两份规则都要求继续使用资料前重新获得授权。",
        "differences": "项目组规则要求在权限撤销前申请书面授权，平台规则还明确禁止恢复访问前使用离线副本。",
        "judgment": "我会在申请获批前暂停使用本地副本，并保存授权记录。",
    },
    {
        "similarities": "两份规则都将依法留存的材料限制为只读，并禁止继续分析。",
        "differences": "项目组规则要求单独登记，平台规则规定留存期限届满后清除。",
        "judgment": "我会同时核对留存依据、责任人和到期清理安排。",
    },
)


def require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def request(base_url: str, path: str, method: str = "GET", payload: dict | None = None):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    call = urllib.request.Request(base_url + path, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(call, timeout=20) as response:
            return response.read(), response.headers.get_content_type()
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read()).get("detail", "")
        except (ValueError, AttributeError):
            detail = ""
        raise RuntimeError(f"{method} {urllib.parse.urlsplit(path).path} 返回 HTTP {error.code}：{detail}") from None


def json_request(base_url: str, path: str, method: str = "GET", payload: dict | None = None):
    body, _ = request(base_url, path, method, payload)
    return json.loads(body)


def free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def start_app(database: Path, port: int, log) -> subprocess.Popen:
    environment = os.environ.copy()
    environment["KNOWLEDGE_DB"] = str(database)
    environment["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT), environment.get("PYTHONPATH", "")])
    )
    process = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "navigator.main:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=environment, stdout=log, stderr=subprocess.STDOUT,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("Uvicorn 在健康检查通过前退出")
        try:
            if json_request(base_url, "/api/health").get("status") == "ok":
                return process
        except (OSError, RuntimeError, ValueError):
            time.sleep(0.2)
    raise RuntimeError("等待应用健康检查超时（60 秒）")


def stop_app(process: subprocess.Popen | None) -> None:
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def import_sources(base_url: str) -> dict[str, dict]:
    imported = json_request(base_url, "/api/documents/import", "POST", {
        "files": [
            {"filename": PROJECT_TITLE,
             "content_base64": base64.b64encode((EXAMPLES / PROJECT_TITLE).read_bytes()).decode("ascii")},
            {"filename": PLATFORM_TITLE,
             "content_base64": base64.b64encode((EXAMPLES / PLATFORM_TITLE).read_bytes()).decode("ascii")},
        ],
    })
    documents = {item["title"]: item for item in imported["imported"]}
    require(set(documents) == {PROJECT_TITLE, PLATFORM_TITLE}, "实际导入的两份资料标题不完整")
    return documents


def select_passage(page, side: str, passage: str) -> str:
    paragraphs = page.locator(
        f'#parallel-reading-{side}-body [data-parallel-paragraph-id][data-side="{side}"]'
    )
    paragraph = paragraphs.filter(has_text=passage[:36])
    require(paragraph.count() == 1, f"{side}栏没有唯一找到预期原文段落")
    paragraph.click()
    require(paragraph.inner_text().strip() == passage,
            f"{side}栏点选段落与预期摘录不符：{paragraph.inner_text().strip()}")
    paragraph_id = paragraph.get_attribute("data-parallel-paragraph-id")
    require(bool(paragraph_id), f"{side}栏段落没有来源定位编号")
    return paragraph_id


def visible_paragraph(page, side: str, paragraph_id: str) -> bool:
    return page.evaluate(
        """({side, paragraphId}) => {
          const body = document.querySelector(`#parallel-reading-${side}-body`);
          const target = body?.querySelector(`[data-parallel-paragraph-id="${paragraphId}"]`);
          if (!body || !target) return false;
          const bodyRect = body.getBoundingClientRect();
          const targetRect = target.getBoundingClientRect();
          return targetRect.bottom > bodyRect.top + 2 && targetRect.top < bodyRect.bottom - 2;
        }""",
        {"side": side, "paragraphId": paragraph_id},
    )


def create_note(page, base_url: str, left: dict, right: dict, passage_pair: dict,
                note_fields: dict, index: int) -> dict:
    left_paragraph_id = select_passage(page, "left", passage_pair["left"])
    right_paragraph_id = select_passage(page, "right", passage_pair["right"])
    page.locator("#parallel-reading-create-note").click()
    for field, text in note_fields.items():
        page.locator(f"#parallel-reading-{field}").fill(text)
    # Wait before clicking because the save request begins synchronously on submit.
    with page.expect_response(
        lambda item: item.url == base_url + "/api/parallel-reading"
        and item.request.method == "POST"
    ) as response_info:
        page.locator("#parallel-reading-save-note").click()
    response = response_info.value
    require(response.status == 201, f"第 {index} 条对照笔记保存失败：HTTP {response.status}")
    record = response.json()
    require(record["left"]["quote"] == passage_pair["left"]
            and record["right"]["quote"] == passage_pair["right"],
            f"第 {index} 条笔记的两侧摘录与所选原文不符")
    require(record["left"]["title"] == left["title"]
            and record["right"]["title"] == right["title"],
            f"第 {index} 条笔记的左右出处对应错误")
    require(record["left"]["paragraph_id"] == left_paragraph_id
            and record["right"]["paragraph_id"] == right_paragraph_id,
            f"第 {index} 条笔记没有保留两侧原文段落定位")
    require(all(record[field] == note_fields[field] for field in note_fields),
            f"第 {index} 条笔记的相同点、差异或判断没有保存完整")
    return record


def edit_note(page, base_url: str, record: dict, changes: dict) -> dict:
    card = page.locator(f'[data-parallel-note-id="{record["id"]}"]')
    card.locator("[data-parallel-note-edit]").click()
    for field, value in changes.items():
        page.locator(f"#parallel-reading-{field}").fill(value)
    with page.expect_response(
        lambda item: item.url == base_url + f"/api/parallel-reading/{record['id']}"
        and item.request.method == "PATCH"
    ) as response_info:
        page.locator("#parallel-reading-save-note").click()
    response = response_info.value
    require(response.status == 200, f"编辑对照笔记失败：HTTP {response.status}")
    updated = response.json()
    for side in ("left", "right"):
        require(updated[side] == record[side], f"编辑笔记时{side}侧出处被意外修改")
    for field, value in changes.items():
        require(updated[field] == value, f"编辑后的{field}没有保存")
    card = page.locator(f'[data-parallel-note-id="{record["id"]}"]')
    require(all(value in card.inner_text() for value in changes.values()),
            "编辑后的内容没有更新到笔记卡片")
    return updated


def delete_note(page, base_url: str, record: dict) -> None:
    card = page.locator(f'[data-parallel-note-id="{record["id"]}"]')
    with page.expect_response(
        lambda item: item.url == base_url + f"/api/parallel-reading/{record['id']}"
        and item.request.method == "DELETE"
    ) as response_info:
        card.locator("[data-parallel-note-delete]").click()
        confirmation = page.locator("#confirm-dialog")
        if confirmation.is_visible():
            page.locator("#confirm-action").click()
    response = response_info.value
    require(response.status == 204, f"删除对照笔记失败：HTTP {response.status}")
    require(page.locator(f'[data-parallel-note-id="{record["id"]}"]').count() == 0,
            "删除后笔记卡片仍显示")


def open_parallel_reader(page, left: dict, right: dict) -> None:
    page.locator("#parallel-reading-nav").click()
    page.locator("#parallel-reading-screen").wait_for(state="visible")
    page.locator("#parallel-reading-left-select").select_option(left["id"])
    page.locator("#parallel-reading-right-select").select_option(right["id"])
    page.locator(
        '#parallel-reading-left-body [data-parallel-paragraph-id][data-side="left"]'
    ).first.wait_for(state="visible")
    page.locator(
        '#parallel-reading-right-body [data-parallel-paragraph-id][data-side="right"]'
    ).first.wait_for(state="visible")


def open_source(page, base_url: str, record: dict, side: str) -> None:
    card = page.locator(f'[data-parallel-note-id="{record["id"]}"]')
    link = card.locator(f'.parallel-reading-source-link[data-side="{side}"]')
    href = link.get_attribute("href")
    require(href is not None, f"对照笔记缺少{side}侧来源链接")
    location = urllib.parse.urlparse(urllib.parse.urljoin(base_url, href))
    params = urllib.parse.parse_qs(location.query)
    source = record[side]
    require(params.get("document_id") == [source["document_id"]],
            f"{side}侧来源链接没有指向对应资料")
    require(params.get("paragraph_id") == [source["paragraph_id"]],
            f"{side}侧来源链接没有保留段落位置")
    with page.expect_navigation(wait_until="domcontentloaded"):
        link.click()
    page.locator("#reading-dialog").wait_for(state="visible")
    require(page.locator("#reading-title").inner_text() == source["title"],
            f"{side}侧来源跳转打开了错误的资料")
    highlight = page.locator("#reading-body mark.reading-highlight")
    highlight.wait_for(state="visible")
    require(highlight.inner_text() == source["quote"],
            f"{side}侧来源跳转没有定位到对应摘录")


def run() -> int:
    executable_path = os.environ.get("PLAYWRIGHT_EXECUTABLE_PATH")
    if executable_path and not Path(executable_path).is_file():
        raise RuntimeError(f"找不到 Chromium 可执行文件：{executable_path}")

    temporary_root = ROOT / ".tmp"
    temporary_root.mkdir(exist_ok=True)
    port = free_port()
    checked = 0
    with tempfile.TemporaryDirectory(prefix="parallel-reading-smoke-", dir=temporary_root) as run_dir:
        run_path = Path(run_dir)
        database = run_path / "knowledge.sqlite3"
        log_path = run_path / "uvicorn.log"
        process = None
        browser = None
        with log_path.open("w", encoding="utf-8") as log, sync_playwright() as playwright:
            browser_type = playwright.chromium
            browser_options = {"headless": True, "args": ["--no-sandbox"]}
            if executable_path:
                browser_options["executable_path"] = executable_path
            browser = browser_type.launch(**browser_options)
            try:
                process = start_app(database, port, log)
                base_url = f"http://127.0.0.1:{port}"
                documents = import_sources(base_url)
                page = browser.new_page(viewport={"width": 1440, "height": 1000})
                page_errors: list[str] = []
                page.on("pageerror", lambda error: page_errors.append(error.message))
                page.goto(base_url, wait_until="domcontentloaded")
                open_parallel_reader(page, documents[PROJECT_TITLE], documents[PLATFORM_TITLE])

                records = []
                for index, (passage_pair, note_fields) in enumerate(zip(PASSAGES, NOTES), start=1):
                    records.append(create_note(
                        page, base_url, documents[PROJECT_TITLE], documents[PLATFORM_TITLE],
                        passage_pair, note_fields, index,
                    ))
                checked += len(records)

                updated_differences = NOTES[0]["differences"] + "（已编辑）"
                records[0] = edit_note(page, base_url, records[0], {
                    "differences": updated_differences,
                })
                checked += 1

                positions = json_request(
                    base_url,
                    "/api/parallel-reading/positions?" + urllib.parse.urlencode({
                        "left_document_id": documents[PROJECT_TITLE]["id"],
                        "right_document_id": documents[PLATFORM_TITLE]["id"],
                    }),
                )
                require(positions["left"]["paragraph_id"] == records[-1]["left"]["paragraph_id"]
                        and positions["right"]["paragraph_id"] == records[-1]["right"]["paragraph_id"],
                        "两栏最后阅读位置没有分别保存")

                stop_app(process)
                process = start_app(database, port, log)
                page.goto(base_url, wait_until="domcontentloaded")
                page.locator("#parallel-reading-nav").click()
                page.locator("#parallel-reading-screen").wait_for(state="visible")
                page.locator("#parallel-reading-search").fill(NOTES[0]["judgment"])
                matching_card = page.locator(f'[data-parallel-note-id="{records[0]["id"]}"]')
                matching_card.wait_for(state="visible")
                require(page.locator("[data-parallel-note-id]").count() == 1,
                        "重启后关键词检索没有只显示匹配的对照笔记")
                require(records[0]["left"]["quote"] in matching_card.inner_text()
                        and records[0]["right"]["quote"] in matching_card.inner_text(),
                        "重启后笔记两侧摘录未恢复")
                require(records[0]["differences"] in matching_card.inner_text(),
                        "重启后编辑过的笔记内容未恢复")
                page.locator("#parallel-reading-search").fill("")
                require(page.locator("[data-parallel-note-id]").count() == len(records),
                        "重启后没有恢复全部三条对照笔记")
                checked += 2

                for record in records:
                    card = page.locator(f'[data-parallel-note-id="{record["id"]}"]')
                    card.wait_for(state="visible")
                    card_text = card.inner_text()
                    require(record["left"]["title"] in card_text
                            and record["right"]["title"] in card_text,
                            "重启后笔记卡片没有显示两侧出处")
                    for side in ("left", "right"):
                        open_source(page, base_url, record, side)
                        checked += 1
                        page.goto(base_url, wait_until="domcontentloaded")
                        page.locator("#parallel-reading-nav").click()
                        page.locator("#parallel-reading-screen").wait_for(state="visible")

                open_parallel_reader(page, documents[PROJECT_TITLE], documents[PLATFORM_TITLE])
                for side in ("left", "right"):
                    paragraph_id = positions[side]["paragraph_id"]
                    page.wait_for_function(
                        """({side, paragraphId}) => {
                          const body = document.querySelector(`#parallel-reading-${side}-body`);
                          const target = body?.querySelector(`[data-parallel-paragraph-id="${paragraphId}"]`);
                          if (!body || !target) return false;
                          const bodyRect = body.getBoundingClientRect();
                          const targetRect = target.getBoundingClientRect();
                          return targetRect.bottom > bodyRect.top + 2 && targetRect.top < bodyRect.bottom - 2;
                        }""",
                        {"side": side, "paragraphId": paragraph_id},
                        timeout=10000,
                    )
                    require(visible_paragraph(page, side, paragraph_id),
                            f"重启后{side}栏没有恢复到独立保存的阅读段落")
                    checked += 1

                delete_note(page, base_url, records[-1])
                page.reload(wait_until="domcontentloaded")
                page.locator("#parallel-reading-nav").click()
                page.locator("#parallel-reading-screen").wait_for(state="visible")
                require(page.locator("[data-parallel-note-id]").count() == len(records) - 1,
                        "重启后已删除的对照笔记重新出现")
                checked += 1

                require(not page_errors, f"浏览器运行时错误：{'；'.join(page_errors)}")
            finally:
                if browser:
                    browser.close()
                stop_app(process)
        if process and process.returncode not in (0, -15, 143):
            log_text = log_path.read_text(encoding="utf-8")[-4000:]
            raise RuntimeError(f"应用退出码异常：{process.returncode}\n{log_text}")

    print(f"并排阅读浏览器冒烟通过：导入两份真实资料，创建、编辑并重启恢复三条带双侧出处的笔记，完成来源跳转、删除和独立阅读位置检查（{checked} 项）。")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(run())
    except (RuntimeError, PlaywrightError) as error:
        print(str(error), file=sys.stderr)
        raise SystemExit(1)
