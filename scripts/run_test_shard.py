"""Run one deterministic shard of the pytest suite."""
from __future__ import annotations

import argparse

import pytest


class TestShard:
    def __init__(self, shard_index: int, shard_count: int) -> None:
        self.shard_index = shard_index
        self.shard_count = shard_count
        self.selected_count = 0
        self.total_count = 0

    def pytest_collection_modifyitems(self, config, items):
        self.total_count = len(items)
        selected = []
        deselected = []
        for item_index, item in enumerate(items):
            if item_index % self.shard_count == self.shard_index:
                selected.append(item)
            else:
                deselected.append(item)
        self.selected_count = len(selected)
        items[:] = selected
        config.hook.pytest_deselected(items=deselected)

    def pytest_report_header(self, config):
        return (
            f"test shard {self.shard_index + 1}/{self.shard_count}: "
            f"{self.selected_count} of {self.total_count} collected tests"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard-index", type=int, required=True)
    parser.add_argument("--shard-count", type=int, default=4)
    args = parser.parse_args()
    if args.shard_count < 1:
        parser.error("--shard-count must be positive")
    if not 0 <= args.shard_index < args.shard_count:
        parser.error("--shard-index must be within the shard count")
    shard = TestShard(args.shard_index, args.shard_count)
    return int(pytest.main(["-q"], plugins=[shard]))


if __name__ == "__main__":
    raise SystemExit(main())
