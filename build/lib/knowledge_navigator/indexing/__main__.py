import argparse
import json

from .core import DocumentIndex


def main() -> None:
    parser = argparse.ArgumentParser(description="Incremental citation-aware local document index")
    parser.add_argument("command", choices=("index", "search"))
    parser.add_argument("corpus")
    parser.add_argument("index")
    parser.add_argument("query", nargs="?")
    parser.add_argument("--top-k", type=int, default=10)
    args = parser.parse_args()
    index = DocumentIndex(args.index)
    changes = index.refresh(args.corpus)
    if args.command == "index":
        print(json.dumps(changes, ensure_ascii=False, sort_keys=True))
    else:
        if args.query is None:
            parser.error("search requires a query")
        print(json.dumps(index.search(args.query, args.top_k), ensure_ascii=False))


if __name__ == "__main__":
    main()
