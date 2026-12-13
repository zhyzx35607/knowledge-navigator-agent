"""Fail closed unless the exact commit has a successful Tests workflow run."""

import argparse
import json
import re
import subprocess
import sys
import time
from urllib.parse import urlsplit


WORKFLOW_NAME = "Tests"
WORKFLOW_PATH = ".github/workflows/tests.yml"
ACTIVE_STATUSES = {"queued", "in_progress", "pending", "requested", "waiting"}


class VerificationError(Exception):
    pass


def fetch_runs(repository: str, sha: str, timeout_seconds: float = 30) -> list[dict]:
    endpoint = f"repos/{repository}/actions/workflows/tests.yml/runs"
    command = [
        "gh",
        "api",
        "--paginate",
        "--slurp",
        endpoint,
        "-F",
        f"head_sha={sha}",
        "-F",
        "per_page=100",
    ]
    try:
        response = subprocess.run(
            command,
            check=True,
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise VerificationError(f"GitHub Actions 查询失败：{error}") from error
    try:
        payload = json.loads(response.stdout)
    except json.JSONDecodeError as error:
        raise VerificationError("GitHub Actions 查询返回了无效 JSON") from error
    pages = payload if isinstance(payload, list) else [payload]
    runs = []
    for page in pages:
        if not isinstance(page, dict) or not isinstance(page.get("workflow_runs"), list):
            raise VerificationError("GitHub Actions 查询结果缺少 workflow_runs")
        runs.extend(page["workflow_runs"])
    if any(not isinstance(run, dict) for run in runs):
        raise VerificationError("GitHub Actions 查询结果包含无效运行记录")
    return runs


def latest_matching_run(runs: list[dict], sha: str) -> dict | None:
    matching = []
    for run in runs:
        path = run.get("path")
        if not isinstance(path, str):
            continue
        path = path.split("@", 1)[0]
        if (
            run.get("name") == WORKFLOW_NAME
            and path == WORKFLOW_PATH
            and isinstance(run.get("head_sha"), str)
            and run["head_sha"].lower() == sha.lower()
        ):
            matching.append(run)
    if not matching:
        return None
    return max(
        matching,
        key=lambda run: (
            run.get("updated_at") or run.get("run_started_at") or run.get("created_at") or "",
            run.get("run_number") if isinstance(run.get("run_number"), int) else 0,
            run.get("run_attempt") if isinstance(run.get("run_attempt"), int) else 0,
        ),
    )


def validate_run_link(repository: str, run: dict) -> str:
    url = run.get("html_url")
    if not isinstance(url, str) or not url:
        raise VerificationError("成功运行记录缺少可核验的 Actions 链接")
    try:
        parsed = urlsplit(url)
    except ValueError as error:
        raise VerificationError("成功运行记录的 Actions 链接无效或不匹配指定仓库") from error
    expected_path = re.compile(
        rf"/{re.escape(repository)}/actions/runs/[1-9][0-9]*(?:/attempts/[1-9][0-9]*)?",
        re.IGNORECASE,
    )
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or not expected_path.fullmatch(parsed.path)
    ):
        raise VerificationError("成功运行记录的 Actions 链接无效或不匹配指定仓库")
    return url


def verify_ci(
    repository: str,
    sha: str,
    timeout_seconds: int,
    poll_interval: float,
    query=None,
    monotonic=time.monotonic,
    sleep=time.sleep,
) -> dict:
    if not re.fullmatch(r"[0-9a-fA-F]{40}", sha):
        raise VerificationError("必须提供完整的 40 位提交 SHA")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise VerificationError("仓库必须使用 owner/name 格式")
    if timeout_seconds <= 0 or poll_interval <= 0:
        raise VerificationError("超时和轮询间隔必须大于零")

    deadline = monotonic() + timeout_seconds
    last_run = None
    while True:
        remaining = deadline - monotonic()
        if remaining <= 0:
            if last_run is None:
                raise VerificationError("超时：没有找到匹配完整 SHA 的 Tests 运行")
            raise VerificationError(
                f"超时：Tests 运行仍未完成，status={last_run.get('status')}"
            )
        runs = (
            fetch_runs(repository, sha, timeout_seconds=min(30, remaining))
            if query is None
            else query(repository, sha)
        )
        if monotonic() >= deadline:
            raise VerificationError("超时：GitHub Actions 查询超过核验期限")
        run = latest_matching_run(runs, sha)
        last_run = run
        if run is not None:
            status = run.get("status")
            conclusion = run.get("conclusion")
            if status == "completed":
                if conclusion == "success":
                    validate_run_link(repository, run)
                    return run
                raise VerificationError(
                    f"最新 Tests 运行未成功：status={status}, conclusion={conclusion}"
                )
            if status not in ACTIVE_STATUSES:
                raise VerificationError(f"Tests 运行状态不可接受：status={status}")

        remaining = deadline - monotonic()
        if remaining <= 0:
            if run is None:
                raise VerificationError("超时：没有找到匹配完整 SHA 的 Tests 运行")
            raise VerificationError(
                f"超时：Tests 运行仍未完成，status={run.get('status')}"
            )
        sleep(min(poll_interval, remaining))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", required=True, help="GitHub owner/name")
    parser.add_argument("--sha", required=True, help="最终提交的完整 40 位 SHA")
    parser.add_argument("--timeout-seconds", type=int, default=360)
    parser.add_argument("--poll-interval", type=float, default=10)
    args = parser.parse_args()
    try:
        run = verify_ci(
            args.repo,
            args.sha,
            args.timeout_seconds,
            args.poll_interval,
        )
    except VerificationError as error:
        print(f"CI 闸门拒绝放行：{error}", file=sys.stderr)
        return 1
    print(
        "CI 闸门通过："
        f"workflow={WORKFLOW_NAME} status={run['status']} "
        f"conclusion={run['conclusion']} head_sha={run['head_sha']} "
        f"run={validate_run_link(args.repo, run)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
