"""Read-only aggregate access; district selection never scans the large workbook."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import threading

from backend.profile_service import FilterUnavailable, SourceUnavailable
from pipeline.data_access import file_signature
from pipeline.moscow_property import RELATIVE, SEED, validate


def summary(row):
    return {key: value for key, value in row.items() if key not in {"categories", "types"}}


class MoscowPropertyService:
    def __init__(self, context):
        self.context = context
        self._lock = threading.Lock()
        self._signature = self._data = None

    def _load(self):
        path = self.context.root / RELATIVE
        # A development checkout can read its tracked aggregate directly. A
        # published release must contain its own pinned source, never image data.
        if not path.is_file() and self.context.root == Path(__file__).resolve().parents[1]:
            path = self.context.root / SEED
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(self.context.root):
            raise SourceUnavailable("Moscow property source has not been installed")
        with self._lock:
            signature = file_signature(path)
            if signature != self._signature:
                document = validate(json.loads(path.read_text(encoding="utf-8")))
                self._data, self._signature = document, signature
            return self._data

    def report(self, district=None):
        data = self._load()
        selected = data["city"] if district in {None, "city"} else next(
            (row for row in data["districts"] if row["id"] == district), None)
        if selected is None:
            raise FilterUnavailable("Unknown Moscow property district")
        return copy.deepcopy({"schemaVersion": 1, "version": data["version"],
                              "sourceDate": data["sourceDate"], "populationDate": data["populationDate"],
                              "source": data["source"], "validation": data["validation"],
                              "city": summary(data["city"]), "districts": [summary(row) for row in data["districts"]],
                              "selected": selected})
