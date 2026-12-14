"""Entry point: python -m src.main --input data/raw/batch1"""
import argparse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", required=True)
    ap.parse_args()
    raise NotImplementedError("your pipeline goes here")


if __name__ == "__main__":
    main()
