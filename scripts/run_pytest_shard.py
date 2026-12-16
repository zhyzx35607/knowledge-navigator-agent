"""Run one deterministic shard while collecting the complete pytest suite."""
import argparse

import pytest


class TestShard:
    def __init__(self, shard, total):
        self.shard = shard
        self.total = total

    def pytest_collection_modifyitems(self, config, items):
        collected = len(items)
        selected = [item for index, item in enumerate(items) if index % self.total == self.shard - 1]
        deselected = [item for index, item in enumerate(items) if index % self.total != self.shard - 1]
        items[:] = selected
        config.hook.pytest_deselected(items=deselected)
        print(f"Shard {self.shard}/{self.total}: selected {len(selected)} of {collected} collected tests")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard", type=int, required=True)
    parser.add_argument("--total", type=int, required=True)
    args = parser.parse_args()
    if args.total < 1 or not 1 <= args.shard <= args.total:
        parser.error("--shard must be between 1 and --total, and --total must be positive")
    return int(pytest.main(["-q"], plugins=[TestShard(args.shard, args.total)]))


if __name__ == "__main__":
    raise SystemExit(main())
