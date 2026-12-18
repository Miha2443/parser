"""Atomically publish the LAN screen from one confirmed dashboard release."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import tempfile

from pipeline.data_access import DataAccess, DataContext
from pipeline.weekly_standalone import build_payload, render_html


TEMPLATE = Path(__file__).with_name("templates") / "weekly_lan.html"


def confirmed_release(runtime):
    runtime = Path(runtime).resolve()
    if (runtime / "pending.json").exists() or (runtime / "pending.json").is_symlink():
        raise RuntimeError("Dashboard publication is pending; keeping the previous weekly screen")
    live = runtime / "live"
    if not live.is_symlink():
        raise RuntimeError("runtime/live must be a confirmed release symlink")
    root = live.resolve(strict=True)
    if root.parent != (runtime / "releases").resolve() or not root.is_dir() or not re.fullmatch(r"[A-Za-z0-9._-]+", root.name):
        raise RuntimeError("runtime/live does not point into runtime/releases")
    return root


def publish(runtime, output, publication_day):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", publication_day):
        raise ValueError("Publication day must be YYYY-MM-DD in the server timezone")
    datetime.strptime(publication_day, "%Y-%m-%d")
    root = confirmed_release(runtime)
    access = DataAccess(DataContext(root, downloads=root / "downloads", use_marts=True, require_marts=True))
    payload = build_payload({"load_monitoring_2_0": access.load_monitoring_2_0(),
                             "load_vvod_static": access.load_vvod_static()}, include_objects=True)
    metadata = {"day": publication_day, "generatedAt": payload["generatedAt"],
                "sourceDate": payload["sourceDate"], "release": root.name}
    write_page(output, render_page(payload, metadata))
    print(f"Weekly LAN published: day={publication_day} source_date={payload['sourceDate']} release={root.name}")
    return metadata


def render_page(payload, metadata):
    objects = payload.get("objects")
    if not isinstance(objects, dict) or objects.get("schemaVersion") != 2 or not isinstance(objects.get("records"), list):
        raise ValueError("Weekly LAN publication requires registry object details")
    html = render_html(payload, template=TEMPLATE)
    if html.count("__SCREEN_PUBLICATION__") != 1:
        raise ValueError("LAN template must have exactly one publication token")
    return html.replace("__SCREEN_PUBLICATION__", json.dumps(metadata, ensure_ascii=True).replace("<", "\\u003c"))


def write_page(output, html):
    # The unprivileged nginx user must be able to read a complete file. chmod
    # happens before replace; failures never replace yesterday's working page.
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent,
                                         prefix=".weekly-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(html)
        os.chmod(temporary, 0o644)
        os.replace(temporary, output)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=Path("/runtime"))
    parser.add_argument("--output", type=Path, default=Path("/app/state/weekly-screen/index.html"))
    parser.add_argument("--publication-day", required=True)
    args = parser.parse_args(argv)
    publish(args.runtime, args.output, args.publication_day)


if __name__ == "__main__":
    main()
