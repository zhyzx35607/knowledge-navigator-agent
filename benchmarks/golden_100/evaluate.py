"""Run the deterministic Golden 100 acceptance gate."""
from pathlib import Path

from navigator.evaluate import main

ROOT = Path(__file__).resolve().parents[2]

if __name__ == "__main__":
    raise SystemExit(main([
        "--dataset", str(ROOT / "benchmarks/golden_100/dataset.json"),
        "--mode", "offline", "--check-golden",
        "--output", str(ROOT / "evals/results/golden-100-offline.json"),
    ]))
