"""Entry point: python -m src.main --input data/raw/batch1"""

import argparse
from pathlib import Path

from .pipeline import run_pipeline


def main():
    parser = argparse.ArgumentParser(description="Process a support-ticket batch.")
    parser.add_argument("--input", required=True)
    parser.add_argument("--reference-dir", default="data/reference")
    parser.add_argument("--state-dir", default="state")
    parser.add_argument("--output-dir", default="out")
    parser.add_argument("--vendor-url", default="http://127.0.0.1:8099")
    args = parser.parse_args()
    result = run_pipeline(
        Path(args.input), Path(args.reference_dir), Path(args.state_dir),
        Path(args.output_dir), args.vendor_url,
    )
    print(f"Processed {result['records_seen']} records; rejected {result['records_rejected']}; "
          f"classified {result['texts_classified']} unique texts; ran {result['agent_decisions']} agent decisions.")


if __name__ == "__main__":
    main()
