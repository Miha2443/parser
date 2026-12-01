"""Rebuild the Moscow property aggregate from an unmodified local Excel file."""
import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.moscow_property import write, WORKBOOK, SEED

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, default=WORKBOOK)
    parser.add_argument("--output", type=Path, default=SEED)
    parser.add_argument("--source-date", default="2026-11-05")
    args = parser.parse_args()
    data = write(args.workbook, args.output, source_date=args.source_date)
    print(f"Verified {data['city']['records']} records, {data['validation']['districts']} districts -> {args.output}")
