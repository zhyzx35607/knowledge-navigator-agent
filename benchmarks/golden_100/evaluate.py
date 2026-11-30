"""Run deterministic evaluation against the 100-case corpus."""
from pathlib import Path
from navigator.evaluate import run_evaluation
ROOT = Path(__file__).resolve().parents[2]
if __name__ == "__main__":
    report = run_evaluation(ROOT / "benchmarks/golden_100/dataset.json", "bm25")
    print(report["modes"]["bm25"])
