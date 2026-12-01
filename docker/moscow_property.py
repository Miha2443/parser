"""Install the verified static workbook aggregate into an immutable release."""
import hashlib
import json
from pathlib import Path
import shutil

from pipeline.moscow_property import RELATIVE, SEED, WORKBOOK, validate

RAW_RELATIVE = RELATIVE.with_name("source.xlsx")


def _safe(root, relative):
    root = Path(root)
    path = root / relative
    if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
        raise RuntimeError("Unsafe Moscow property path")
    return path


def _verified(root, *, seed=False):
    path = _safe(root, SEED if seed else RELATIVE)
    if not path.is_file():
        return None
    content = path.read_bytes()
    data = validate(json.loads(content), allow_legacy=True)
    raw = _safe(root, WORKBOOK if seed else RAW_RELATIVE)
    if not raw.is_file() or hashlib.sha256(raw.read_bytes()).hexdigest() != data["source"]["sha256"]:
        raise ValueError("Moscow property original workbook checksum mismatch")
    return {"data": data, "path": path, "raw": raw, "sha256": hashlib.sha256(content).hexdigest()}


def select_source(candidate, previous=None, *, source=None, required=False):
    """The dated Git seed cannot replace a newer, already published workbook."""
    chosen, origin = None, None
    roots = [("current", candidate, False), ("previous", previous, False), ("seed", source, True)]
    for label, root, seed in roots:
        if root is None:
            continue
        try:
            item = _verified(root, seed=seed)
        except (ValueError, KeyError, TypeError, OSError, RuntimeError):
            if required and label == "seed":
                raise
            continue
        if item and (chosen is None or item["data"]["sourceDate"] > chosen["data"]["sourceDate"]
                     or label == "seed" and item["data"]["sourceDate"] == chosen["data"]["sourceDate"]
                     and item["data"]["version"] != chosen["data"]["version"]):
            chosen, origin = item, label
    if chosen is None:
        if required:
            raise RuntimeError("No verified Moscow property seed; run docker/bootstrap.sh first")
        # Only the private candidate is changed. An invalid optional static
        # input must not prevent unrelated successfully collected publications.
        for relative in (RELATIVE, RAW_RELATIVE):
            _safe(candidate, relative).unlink(missing_ok=True)
        return {"state": "unavailable", "reason": "static_workbook_missing"}
    for source_path, relative in ((chosen["path"], RELATIVE), (chosen["raw"], RAW_RELATIVE)):
        destination = _safe(candidate, relative)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if source_path.resolve() != destination.resolve():
            shutil.copy2(source_path, destination)
    from pipeline.moscow_property import REVISION, build
    if not chosen["data"]["version"].startswith(REVISION + "-"):
        # A newer operator workbook keeps its date and raw bytes while gaining
        # the current classification. Old archived release proofs stay readable.
        document = build(_safe(candidate, RAW_RELATIVE), source_date=chosen["data"]["sourceDate"])
        content = (json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode("utf-8")
        _safe(candidate, RELATIVE).write_bytes(content)
        chosen = {**chosen, "data": document, "sha256": hashlib.sha256(content).hexdigest()}
    return {"state": "available", "selection": origin, "sourceDate": chosen["data"]["sourceDate"],
            "version": chosen["data"]["version"], "file": RELATIVE.as_posix(),
            "sha256": chosen["sha256"], "workbookSha256": chosen["data"]["source"]["sha256"],
            "reason": "verified_static_workbook"}


def verify_snapshot(root, declaration):
    if not isinstance(declaration, dict) or declaration.get("state") not in {"available", "unavailable"}:
        raise RuntimeError("Invalid Moscow property declaration")
    if declaration["state"] == "unavailable":
        if (Path(root) / RELATIVE).exists():
            raise RuntimeError("Undeclared Moscow property source")
        return
    item = _verified(root)
    if (item is None or item["sha256"] != declaration.get("sha256")
            or item["data"]["source"]["sha256"] != declaration.get("workbookSha256")
            or item["data"]["version"] != declaration.get("version")
            or item["data"]["sourceDate"] != declaration.get("sourceDate")
            or declaration.get("file") != RELATIVE.as_posix()):
        raise RuntimeError("Published Moscow property differs from the verified seed")


def validate_api_payload(payload):
    import math
    if (payload.get("schemaVersion") != 1 or not payload.get("districts")
            or payload.get("selected", {}).get("id") != "city"
            or not math.isclose(sum(row["totalM2"] for row in payload["districts"]),
                                payload["city"]["totalM2"], rel_tol=1e-10, abs_tol=0.01)):
        raise RuntimeError("Moscow property API does not expose a balanced city snapshot")
