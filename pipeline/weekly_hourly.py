"""Download a private hourly Monitoring snapshot and retain one archive per day."""
from __future__ import annotations

import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4

import requests

from pipeline.data_access import DataAccess, DataContext
from pipeline.file_utils import write_bytes_atomic
from pipeline.weekly_lan import render_page, write_page
from pipeline.weekly_standalone import build_payload


DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
IDENTIFIER = re.compile(r"\d{6}_\d{6}_[a-f0-9]{12}")


def digest(path):
    with Path(path).open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def managed_path(storage, path):
    storage, path = Path(storage).resolve(), Path(path)
    if path.is_symlink() or not path.resolve().is_relative_to(storage) or path.resolve() == storage:
        raise ValueError(f"Unsafe weekly history path: {path}")
    return path


def snapshot_info(storage, path, day):
    """Only complete, checksum-verified snapshots owned by this feature qualify."""
    managed_path(storage, path)
    if not IDENTIFIER.fullmatch(path.name) or not path.is_dir():
        raise ValueError("Not a managed snapshot directory")
    metadata = json.loads(managed_path(storage, path / "snapshot.json").read_text(encoding="utf-8"))
    workbook = "monitoring_2_0_" + day.replace("-", "") + ".xlsx"
    if metadata.get("schemaVersion") != 1 or metadata.get("id") != path.name or metadata.get("day") != day:
        raise ValueError("Invalid snapshot identity")
    collected = datetime.fromisoformat(metadata["collectedAt"])
    if collected.tzinfo is None or collected.date().isoformat() != day:
        raise ValueError("Invalid snapshot timestamp")
    expected = {"index.html", workbook}
    if set(metadata.get("files", {})) != expected or {entry.name for entry in path.iterdir()} != expected | {"snapshot.json"}:
        raise ValueError("Incomplete snapshot or unexpected files; preserving it")
    for name in expected:
        file = managed_path(storage, path / name)
        if not file.is_file() or file.stat().st_size != metadata["files"][name]["size"] or digest(file) != metadata["files"][name]["sha256"]:
            raise ValueError("Snapshot checksum mismatch; preserving it")
    return metadata


def remove_snapshot(storage, path, day):
    metadata = snapshot_info(storage, path, day)
    # No recursive deletion: only the three known, verified files can go away.
    for name in (*metadata["files"], "snapshot.json"):
        managed_path(storage, path / name).unlink()
    path.rmdir()


def clean_abandoned_downloads(storage, now):
    """Clean only known temporary files left by a killed job, after 24 hours."""
    root = managed_path(storage, Path(storage) / ".staging")
    for path in root.iterdir():
        managed_path(storage, path)
        if not re.fullmatch(r"hourly-[a-z0-9_]{8}", path.name) or not path.is_dir() or path.stat().st_mtime >= now.timestamp() - 86400:
            continue
        files = list(path.iterdir())
        if any(not file.is_file() or file.is_symlink() or not (file.name in {"index.html", "snapshot.json"} or re.fullmatch(r"monitoring_2_0_\d{8}\.xlsx(?:\.tmp)?", file.name)) for file in files):
            print(f"Weekly history preserved unverified temporary directory={path}")
            continue
        for file in files:
            managed_path(storage, file).unlink()
        path.rmdir()


def archive_days(storage, today):
    """At rollover (even if download fails), preserve the last valid daily copy."""
    datetime.strptime(today, "%Y-%m-%d")
    storage = Path(storage).resolve()
    current, archive = storage / "current", storage / "archive"
    current.mkdir(parents=True, exist_ok=True)
    archive.mkdir(parents=True, exist_ok=True)
    for day_dir in sorted(current.iterdir()):
        if not DAY.fullmatch(day_dir.name) or day_dir.name >= today:
            continue
        managed_path(storage, day_dir)
        if not day_dir.is_dir():
            continue
        archive_day = managed_path(storage, archive / day_dir.name)
        archive_day.mkdir(mode=0o700, exist_ok=True)
        valid = []
        for parent in (day_dir, archive_day):
            for path in parent.iterdir():
                try:
                    info = snapshot_info(storage, path, day_dir.name)
                except (OSError, ValueError, KeyError, TypeError) as exc:
                    print(f"Weekly history preserved unverified path={path}: {exc}")
                    continue
                valid.append((datetime.fromisoformat(info["collectedAt"]), path))
        if not valid:
            continue
        _, latest = max(valid, key=lambda row: (row[0], row[1].name))
        destination = managed_path(storage, archive_day / latest.name)
        if latest != destination:
            if destination.exists():
                raise RuntimeError("Archive destination conflict; preserving all versions")
            os.replace(latest, destination)
        snapshot_info(storage, destination, day_dir.name)
        removed = 0
        for _, path in valid:
            if path != latest and path != destination:
                remove_snapshot(storage, path, day_dir.name)
                removed += 1
        if not any(day_dir.iterdir()):
            day_dir.rmdir()
        print(f"Weekly archive day={day_dir.name} kept={destination.name} removed={removed}")


def download_monitoring(target):
    # Reuse the main collector's export contract, but never its mutable global
    # paths, state, change log or run() function.
    from nashdom_checker import GSHEETS_EXPORT_URL, _validate_monitoring_export
    response = requests.get(GSHEETS_EXPORT_URL, timeout=120, allow_redirects=True)
    response.raise_for_status()
    if "accounts.google.com" in response.url or "text/html" in response.headers.get("content-type", "").lower():
        raise ValueError("Monitoring export returned a login/error HTML page")
    write_bytes_atomic(target, response.content, validate=_validate_monitoring_export)
    return GSHEETS_EXPORT_URL


def update(storage, server_time, *, static_root=None):
    started = datetime.fromisoformat(server_time)
    if started.tzinfo is None:
        raise ValueError("Server time must include its UTC offset")
    storage = Path(storage).resolve()
    storage.mkdir(parents=True, exist_ok=True)
    for name in ("current", "archive", ".staging"):
        path = managed_path(storage, storage / name)
        path.mkdir(mode=0o700, exist_ok=True)
        os.chmod(path, 0o700)
    clean_abandoned_downloads(storage, started)
    archive_days(storage, started.date().isoformat())
    with tempfile.TemporaryDirectory(prefix="hourly-", dir=storage / ".staging") as work:
        staging = Path(work)
        # A normal collector filename preserves canonical loader provenance.
        workbook = staging / ("monitoring_2_0_" + started.strftime("%Y%m%d") + ".xlsx")
        source_url = download_monitoring(workbook)
        collected = datetime.now(started.tzinfo)
        # Use the actual download date when a run crosses midnight.
        day = collected.date().isoformat()
        actual_name = "monitoring_2_0_" + collected.strftime("%Y%m%d") + ".xlsx"
        if workbook.name != actual_name:
            workbook = workbook.rename(staging / actual_name)
        static_root = Path(static_root or ("/opt/parser-seed" if Path("/opt/parser-seed/data").is_dir() else Path(__file__).resolve().parents[1]))
        access = DataAccess(DataContext(static_root, use_marts=False, require_marts=False))
        payload = build_payload({"load_monitoring_2_0": access.load_monitoring_2_0(source_path=workbook),
                                 "load_vvod_static": access.load_vvod_static()}, include_objects=True)
        payload["collectedAt"] = collected.isoformat(timespec="seconds")
        published = datetime.now(started.tzinfo)
        identifier = collected.strftime("%H%M%S_%f_") + uuid4().hex[:12]
        metadata = {"day": day, "id": identifier, "slot": published.replace(minute=0, second=0, microsecond=0).isoformat(),
                    "collectedAt": payload["collectedAt"], "generatedAt": payload["generatedAt"],
                    "sourceDate": payload["sourceDate"], "source": "monitoring-hourly"}
        html = render_page(payload, metadata)
        (staging / "index.html").write_text(html, encoding="utf-8")
        manifest = {"schemaVersion": 1, **metadata, "sourceUrl": source_url,
                    "files": {path.name: {"sha256": digest(path), "size": path.stat().st_size}
                              for path in (workbook, staging / "index.html")}}
        (staging / "snapshot.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        day_dir = managed_path(storage, storage / "current" / day)
        day_dir.mkdir(mode=0o700, exist_ok=True)
        destination = managed_path(storage, day_dir / identifier)
        os.replace(staging, destination)
        snapshot_info(storage, destination, day)
        write_page(storage / "index.html", html)
    archive_days(storage, published.date().isoformat())
    print(f"Weekly hourly published slot={metadata['slot']} snapshot={destination} source_date={payload['sourceDate']}")
    return metadata


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--storage", type=Path, default=Path("/app/state/weekly-screen"))
    parser.add_argument("--server-time", required=True, help="Host date -Is; preserves server timezone")
    parser.add_argument("--static-root", type=Path)
    args = parser.parse_args(argv)
    update(args.storage, args.server_time, static_root=args.static_root)


if __name__ == "__main__":
    main()
