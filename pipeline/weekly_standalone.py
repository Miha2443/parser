"""Export the canonical weekly commissioning series as one offline HTML file."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import tempfile

from pipeline.data_access import DataAccess, DataContext
from pipeline import weekly_commissioning as weekly


TEMPLATE = Path(__file__).with_name("templates") / "weekly_standalone.html"
TOKEN = "__WEEKLY_INPUT_DATA__"


def build_payload(data, *, generated_at=None):
    options = weekly.catalog(data)
    series = {}
    for year in options["years"]:
        series[str(year)] = {}
        for metric in options["metrics"]:
            calculation_metric = "housing_total" if metric["id"] == "housing" else metric["id"]
            result = weekly.report(data, options, year=year, metric=calculation_metric)
            series[str(year)][metric["id"]] = {
                "year": year, "metric": metric["id"], "cutoff": result["cutoff"],
                "weeks": result["weeks"],
                "registryM2": result["reconciliation"]["registryM2"],
                "undatedM2": result["reconciliation"]["undatedM2"],
            }
    dates = []
    rv = data["load_monitoring_2_0"]["rv"]
    if "source_file" in rv:
        for filename in rv["source_file"].dropna().unique():
            match = re.search(r"monitoring_2_0_(\d{8})", str(filename))
            if match:
                dates.append(datetime.strptime(match[1], "%Y%m%d").date().isoformat())
    return {
        "schemaVersion": 2, "housingIncludesMop": True, "calculationRevision": weekly.REVISION,
        "generatedAt": generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sourceDate": max(dates) if dates else None,
        "region": "Москва", "years": options["years"], "metrics": options["metrics"], "series": series,
    }


def render_html(payload):
    # Data stays inside a non-executable script element, including unusual text.
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    for char, escaped in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        encoded = encoded.replace(char, escaped)
    template = TEMPLATE.read_text(encoding="utf-8")
    if template.count(TOKEN) != 1:
        raise ValueError("Standalone weekly template must have exactly one data token")
    return template.replace(TOKEN, encoded)


def write_html(path, html):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, prefix=path.name + ".", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(html)
        os.replace(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, help="Data root; defaults to PARSER_ROOT / current project")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--output", type=Path, default=None, help="Single HTML destination")
    target.add_argument("--stdout", action="store_true", help="Write HTML to stdout, diagnostics to stderr")
    args = parser.parse_args(argv)
    context = DataContext.from_environment()
    if args.root is not None:
        context = DataContext(args.root, use_marts=context.use_marts, require_marts=context.require_marts)
    access = DataAccess(context)
    data = {"load_monitoring_2_0": access.load_monitoring_2_0(), "load_vvod_static": access.load_vvod_static()}
    payload = build_payload(data)
    html = render_html(payload)
    if args.stdout:
        if hasattr(sys.stdout, "reconfigure"):
            sys.stdout.reconfigure(encoding="utf-8")
        sys.stdout.write(html)
        destination = "stdout"
    else:
        destination = write_html(args.output or Path("outputs/weekly-display/Ввод-по-неделям.html"), html)
    print(f"Weekly display: {destination}; source date={payload['sourceDate'] or 'unknown'}; years={payload['years']}", file=sys.stderr)


if __name__ == "__main__":
    main()
