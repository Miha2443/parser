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
from pipeline.renovation import renovation_rows
from pipeline.weekly_ytd import add_comparisons
from pipeline.weekly_structure import build_structure
from pipeline.weekly_objects import build_objects


TEMPLATE = Path(__file__).with_name("templates") / "weekly_standalone.html"
TOKEN = "__WEEKLY_INPUT_DATA__"


def build_payload(data, *, generated_at=None, include_objects=False):
    # Keep every weekly-screen view (chart, structure, comparisons and object
    # cards) on the same primary RV rows and measured-area rules.
    data = dict(data)
    monitoring = dict(data["load_monitoring_2_0"])
    monitoring["rv"] = weekly.registry(data)
    data["load_monitoring_2_0"] = monitoring
    options = weekly.catalog(data)
    series = {}
    rv = data["load_monitoring_2_0"]["rv"]
    renovation_available = "Инвестор для Реновации" in rv
    renovation_rv = renovation_rows(rv)
    renovation_data = {**data, "load_monitoring_2_0": {**data["load_monitoring_2_0"], "rv": renovation_rv}}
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
        living = weekly.report(data, options, year=year, metric="housing")["weeks"]
        renovation = {}
        if renovation_available and not renovation_rv.empty:
            for name, metric in (("total", "housing_total"), ("living", "housing")):
                result = weekly.report(renovation_data, options, year=year, metric=metric)
                renovation[name] = {week["id"]: week for week in result["weeks"]}
        renovation_running = {"total": 0.0, "living": 0.0}
        for week, living_week in zip(series[str(year)]["housing"]["weeks"], living):
            week.update(livingWeekM2=living_week["weekM2"], livingCumulativeM2=living_week["cumulativeM2"])
            for name, prefix in (("total", "renovation"), ("living", "renovationLiving")):
                part = renovation.get(name, {}).get(week["id"], {})
                value = part.get("weekM2", 0.0)
                renovation_running[name] += value
                week[prefix + "WeekM2"] = value if renovation_available else None
                week[prefix + "CumulativeM2"] = renovation_running[name] if renovation_available else None
    dates = []
    if "source_file" in rv:
        for filename in rv["source_file"].dropna().unique():
            match = re.search(r"monitoring_2_0_(\d{8})", str(filename))
            if match:
                dates.append(datetime.strptime(match[1], "%Y%m%d").date().isoformat())
    source_date = max(dates) if dates else None
    add_comparisons(rv, series, source_date=source_date)
    payload = {
        "schemaVersion": 3, "housingIncludesMop": True, "renovationFlagAvailable": renovation_available,
        "calculationRevision": weekly.REVISION,
        "generatedAt": generated_at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sourceDate": source_date,
        "region": "Москва", "years": options["years"], "metrics": options["metrics"], "series": series,
        "structure": build_structure(rv, series, source_date),
    }
    if include_objects:
        payload["objects"] = build_objects(rv, series)
    return payload


def render_html(payload, *, template=None):
    # Data stays inside a non-executable script element, including unusual text.
    encoded = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    for char, escaped in (("<", "\\u003c"), (">", "\\u003e"), ("&", "\\u0026"), ("\u2028", "\\u2028"), ("\u2029", "\\u2029")):
        encoded = encoded.replace(char, escaped)
    template = Path(template or TEMPLATE).read_text(encoding="utf-8")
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
    data = {"load_monitoring_2_0": access.load_monitoring_2_0(), "load_vvod_static": access.load_vvod_static(),
            "load_monitoring_2011_2026_static": access.load_monitoring_2011_2026_static()}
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
