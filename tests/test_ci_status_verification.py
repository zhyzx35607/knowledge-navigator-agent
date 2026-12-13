import json
from types import SimpleNamespace

import pytest

from scripts.verify_ci_status import (
    VerificationError,
    fetch_runs,
    verify_ci,
)


SHA = "a" * 40
OTHER_SHA = "b" * 40


def run_record(
    *,
    sha=SHA,
    name="Tests",
    path=".github/workflows/tests.yml",
    status="completed",
    conclusion="success",
    created_at="2026-12-13T00:00:00Z",
    updated_at=None,
    run_number=1,
    run_attempt=1,
):
    return {
        "head_sha": sha,
        "name": name,
        "path": path,
        "status": status,
        "conclusion": conclusion,
        "created_at": created_at,
        "updated_at": updated_at or created_at,
        "run_number": run_number,
        "run_attempt": run_attempt,
        "id": 1,
        "html_url": "https://github.com/example/repo/actions/runs/1",
    }


def required_job(*, status="completed", conclusion="success", name="Required CI"):
    return {"name": name, "status": status, "conclusion": conclusion}


def test_accepts_completed_success_for_exact_full_sha():
    result = verify_ci(
        "example/repo",
        SHA,
        1,
        0.001,
        query=lambda *_: [run_record()],
        query_jobs=lambda *_: [required_job()],
    )

    assert result["head_sha"] == SHA
    assert result["status"] == "completed"
    assert result["conclusion"] == "success"
    assert result["required_ci_job"]["conclusion"] == "success"


@pytest.mark.parametrize(
    ("jobs", "message"),
    [
        ([], "必须找到且仅找到一个 Required CI"),
        ([required_job(status="in_progress", conclusion=None)], "status=in_progress"),
        ([required_job(conclusion="failure")], "conclusion=failure"),
        ([required_job(conclusion="skipped")], "conclusion=skipped"),
        ([required_job(), required_job()], "实际找到 2 个"),
    ],
)
def test_requires_exactly_one_completed_successful_required_ci_job(jobs, message):
    with pytest.raises(VerificationError, match=message):
        verify_ci(
            "example/repo",
            SHA,
            1,
            0.001,
            query=lambda *_: [run_record()],
            query_jobs=lambda *_: jobs,
        )


@pytest.mark.parametrize(
    "record",
    [
        run_record(sha=OTHER_SHA),
        run_record(name="Other Workflow"),
        run_record(path=".github/workflows/other.yml"),
    ],
)
def test_rejects_nonmatching_run_at_timeout(record):
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    with pytest.raises(VerificationError, match="没有找到匹配完整 SHA"):
        verify_ci(
            "example/repo",
            SHA,
            1,
            0.5,
            query=lambda *_: [record],
            monotonic=lambda: now[0],
            sleep=sleep,
        )


def test_latest_run_must_succeed_not_just_an_older_success():
    older = run_record()
    newer = run_record(
        status="completed",
        conclusion="skipped",
        updated_at="2026-12-13T00:01:00Z",
        run_attempt=2,
    )

    with pytest.raises(VerificationError, match="conclusion=skipped"):
        verify_ci("example/repo", SHA, 1, 0.001, query=lambda *_: [older, newer])


@pytest.mark.parametrize(
    "conclusion",
    ["failure", "cancelled", "timed_out", "action_required", "neutral", "skipped"],
)
def test_rejects_every_non_success_completed_conclusion(conclusion):
    record = run_record(conclusion=conclusion)

    with pytest.raises(VerificationError, match=f"conclusion={conclusion}"):
        verify_ci("example/repo", SHA, 1, 0.001, query=lambda *_: [record])


def test_pending_run_times_out_without_passing():
    pending = run_record(status="in_progress", conclusion=None)
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    with pytest.raises(VerificationError, match="运行仍未完成"):
        verify_ci(
            "example/repo",
            SHA,
            1,
            0.5,
            query=lambda *_: [pending],
            monotonic=lambda: now[0],
            sleep=sleep,
        )


@pytest.mark.parametrize("status", ["queued", "in_progress", "pending", "requested", "waiting"])
def test_every_active_status_times_out_without_passing(status):
    active = run_record(status=status, conclusion=None)
    now = [0.0]

    def sleep(seconds):
        now[0] += seconds

    with pytest.raises(VerificationError, match="超时"):
        verify_ci(
            "example/repo",
            SHA,
            1,
            0.5,
            query=lambda *_: [active],
            monotonic=lambda: now[0],
            sleep=sleep,
        )


def test_query_failure_fails_closed():
    def fail_query(*_):
        raise VerificationError("GitHub Actions 查询失败")

    with pytest.raises(VerificationError, match="查询失败"):
        verify_ci("example/repo", SHA, 1, 0.001, query=fail_query)


def test_slow_query_cannot_return_success_after_deadline():
    now = [0.0]

    def slow_query(*_):
        now[0] = 1.1
        return [run_record()]

    with pytest.raises(VerificationError, match="超时"):
        verify_ci(
            "example/repo",
            SHA,
            1,
            0.5,
            query=slow_query,
            monotonic=lambda: now[0],
        )


@pytest.mark.parametrize(
    "html_url",
    [None, "", "http://github.com/example/repo/actions/runs/1", "https://github.com/other/repo/actions/runs/1"],
)
def test_success_requires_a_verifiable_link_for_the_requested_repository(html_url):
    record = run_record()
    record["html_url"] = html_url

    with pytest.raises(VerificationError, match="Actions 链接"):
        verify_ci("example/repo", SHA, 1, 0.001, query=lambda *_: [record])


def test_fetch_runs_collects_all_paginated_records(monkeypatch):
    records = [run_record(), run_record(run_number=2)]
    pages = [{"workflow_runs": records[:1]}, {"workflow_runs": records[1:]}]
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(stdout=json.dumps(pages))

    monkeypatch.setattr("scripts.verify_ci_status.subprocess.run", fake_run)

    assert fetch_runs("example/repo", SHA, timeout_seconds=4) == records
    command, kwargs = calls[0]
    assert "--paginate" in command
    assert "--slurp" in command
    assert f"head_sha={SHA}" in command
    assert "per_page=100" in command
    assert kwargs["timeout"] == 4


def test_fetch_runs_fails_closed_on_malformed_response(monkeypatch):
    monkeypatch.setattr(
        "scripts.verify_ci_status.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout="{}"),
    )

    with pytest.raises(VerificationError, match="缺少 workflow_runs"):
        fetch_runs("example/repo", SHA)


def test_fetch_jobs_collects_all_paginated_records(monkeypatch):
    from scripts.verify_ci_status import fetch_jobs

    records = [required_job(), {"name": "test (ubuntu-latest, 3.12)"}]
    pages = [{"jobs": records[:1]}, {"jobs": records[1:]}]
    calls = []

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(stdout=json.dumps(pages))

    monkeypatch.setattr("scripts.verify_ci_status.subprocess.run", fake_run)

    assert fetch_jobs("example/repo", 123, timeout_seconds=4) == records
    command, kwargs = calls[0]
    assert "repos/example/repo/actions/runs/123/jobs" in command
    assert "--paginate" in command
    assert "--slurp" in command
    assert "per_page=100" in command
    assert kwargs["timeout"] == 4


def test_fetch_jobs_fails_closed_on_malformed_response(monkeypatch):
    from scripts.verify_ci_status import fetch_jobs

    monkeypatch.setattr(
        "scripts.verify_ci_status.subprocess.run",
        lambda *args, **kwargs: SimpleNamespace(stdout="{}"),
    )

    with pytest.raises(VerificationError, match="缺少 jobs"):
        fetch_jobs("example/repo", 123)


def test_requires_full_sha():
    with pytest.raises(VerificationError, match="完整的 40 位"):
        verify_ci("example/repo", SHA[:7], 1, 0.001)
