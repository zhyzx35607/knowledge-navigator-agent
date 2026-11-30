"""Collect pytest tests and enforce the repository's minimum test count."""
import argparse

import pytest


class CollectionCount:
    count = 0

    def pytest_collection_finish(self, session):
        self.count = len(session.items)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minimum", type=int, default=150)
    args = parser.parse_args()
    collection = CollectionCount()
    result = pytest.main(["--collect-only", "-q"], plugins=[collection])
    if result != pytest.ExitCode.OK:
        return int(result)
    print(f"Collected {collection.count} tests, minimum is {args.minimum}")
    return 0 if collection.count >= args.minimum else 1


if __name__ == "__main__":
    raise SystemExit(main())
