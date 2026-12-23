"""Run one balanced shard of the complete pytest suite."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def _collect_counts(test_files: list[Path]) -> dict[str, int]:
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "--disable-warnings"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode not in (0, 5):
        sys.stderr.write(result.stdout)
        sys.stderr.write(result.stderr)
        raise SystemExit(result.returncode)

    counts = {path.as_posix(): 0 for path in test_files}
    for line in result.stdout.splitlines():
        node_id = line.strip().replace("\\", "/")
        if not node_id.startswith("tests/") or "::" not in node_id:
            continue
        file_name = node_id.split("::", 1)[0]
        if file_name in counts:
            counts[file_name] += 1
    missing = [file_name for file_name, count in counts.items() if count == 0]
    if missing:
        raise SystemExit(f"Could not collect tests from files: {', '.join(missing)}")
    return counts


def _balanced_groups(counts: dict[str, int], total: int) -> list[list[str]]:
    groups: list[list[str]] = [[] for _ in range(total)]
    weights = [0] * total
    for file_name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0])):
        group = min(range(total), key=weights.__getitem__)
        groups[group].append(file_name)
        weights[group] += count
    return groups


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--shard", type=int, required=True)
    parser.add_argument("--total", type=int, required=True)
    arguments = parser.parse_args()
    if arguments.total < 1 or not 1 <= arguments.shard <= arguments.total:
        parser.error("--shard must be between 1 and --total")

    test_files = sorted(
        path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").glob("test_*.py")
    )
    counts = _collect_counts([Path(file_name) for file_name in test_files])
    groups = _balanced_groups(counts, arguments.total)
    selected = groups[arguments.shard - 1]
    if not selected:
        raise SystemExit(f"Test shard {arguments.shard}/{arguments.total} is empty")

    selected_count = sum(counts[file_name] for file_name in selected)
    print(f"Running test shard {arguments.shard}/{arguments.total}: {selected_count} tests")
    for file_name in selected:
        print(f"  {file_name} ({counts[file_name]})")
    return subprocess.call([sys.executable, "-m", "pytest", "-q", *selected], cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
