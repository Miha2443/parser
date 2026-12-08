"""Exact calendar YTD comparisons from the same admitted commissioning rows."""
from bisect import bisect_right
from calendar import monthrange
from datetime import date
import math

from pipeline.weekly_commissioning import CATEGORIES, DATE, YEAR, _amount, _date


def add_comparisons(rv, series, *, source_date=None):
    """Attach aggregate-only comparisons; never approximate partial weeks."""
    needed = {int(year) - offset for year in series for offset in (0, 1)}
    groups = {year: {"exists": False, "events": [], "unknown": False} for year in needed}
    fields = [YEAR, DATE, *CATEGORIES.values()]
    # Match the published weekly totals' classified areas. A raw general-area
    # flag must not discard an otherwise admitted, finite category contribution.
    for row in rv[fields].itertuples(index=False, name=None):
        value = _amount(row[0])
        if value is None or not value.is_integer() or int(value) not in groups:
            continue
        year = int(value)
        group = groups[year]
        group["exists"] = True
        stamp = _date(row[1])
        areas = [_amount(value) for value in row[2:]]
        valid = all(value is not None for value in areas)
        nonzero = any(value not in (0, None) for value in areas)
        if stamp is None or stamp.year != year:
            group["unknown"] |= nonzero or not valid
            continue
        group["events"].append((stamp, sum(value or 0 for value in areas), not valid))
    for group in groups.values():
        group["events"].sort(key=lambda row: row[0])
        group["dates"], group["sums"], group["bad"] = [], [0.0], [0]
        for stamp, value, invalid in group.pop("events"):
            group["dates"].append(stamp)
            group["sums"].append(group["sums"][-1] + value)
            group["bad"].append(group["bad"][-1] + int(invalid))
    cutoff = date.fromisoformat(source_date) if source_date else None
    for year, metrics in series.items():
        year = int(year)
        for week in metrics["total"]["weeks"]:
            end = date.fromisoformat(week["end"])
            previous_end = date(year - 1, end.month, min(end.day, monthrange(year - 1, end.month)[1]))
            result = {"method": "calendar-ytd-v1", "status": "missing_year", "year": year - 1,
                      "currentStart": f"{year}-01-01", "currentEnd": end.isoformat(),
                      "previousStart": f"{year - 1}-01-01", "previousEnd": previous_end.isoformat(),
                      "currentM2": week["cumulativeM2"], "previousM2": None, "changePct": None}
            week["yearComparison"] = result
            current, previous = groups[year], groups[year - 1]
            if not previous["exists"]:
                continue
            if cutoff and cutoff < previous_end:
                result["status"] = "missing_period"
                continue
            if current["unknown"] or previous["unknown"]:
                result["status"] = "missing_dates"
                continue
            current_index = bisect_right(current["dates"], end)
            previous_index = bisect_right(previous["dates"], previous_end)
            if current["bad"][current_index] or previous["bad"][previous_index]:
                result["status"] = "missing_area"
                continue
            if abs(current["sums"][current_index] - week["cumulativeM2"]) > .02:
                result["status"] = "period_mismatch"
                continue
            previous_value = previous["sums"][previous_index]
            result["previousM2"] = previous_value
            if previous_value <= 0:
                result["status"] = "zero_base" if previous_value == 0 else "invalid_base"
                continue
            change = (week["cumulativeM2"] / previous_value - 1) * 100
            result["status"] = "available" if math.isfinite(change) else "invalid_base"
            if math.isfinite(change):
                result["changePct"] = change
