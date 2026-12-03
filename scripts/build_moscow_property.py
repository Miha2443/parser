"""Rebuild the Moscow property aggregate from an unmodified local Excel file."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pipeline.moscow_property import write, WORKBOOK, SEED

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, default=WORKBOOK)
    parser.add_argument("--output", type=Path, default=SEED)
    parser.add_argument("--source-date", default="2026-11-05")
    parser.add_argument("--reference", type=Path, help="Verified prior aggregate for district names and dated population when Sheet2 is absent")
    args = parser.parse_args()
    reference = json.loads(args.reference.read_text(encoding="utf-8")) if args.reference else None
    data = write(args.workbook, args.output, source_date=args.source_date, reference=reference)
    print(f"Verified {data['city']['records']} records, {data['validation']['districts']} districts -> {args.output}")
