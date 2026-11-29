"""Score normalized JSONL predictions without coupling metrics to a model runtime."""
import argparse, json
from pathlib import Path
from evaluation.metrics import summarize


def read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("predictions", type=Path, help="Normalized per-case JSONL output")
    parser.add_argument("--output", type=Path, default=Path("evaluation/results/metrics.json"))
    args = parser.parse_args()
    result = summarize(read_jsonl(args.predictions))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
