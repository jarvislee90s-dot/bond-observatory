"""ChinaBond curve provider: public HTTP only, never Wind.

This deliberately reuses the mature query kernel in ``workflow/curve_chinabond.py``
(``post``, ``check_control``, the TREE/QUERY endpoints and the 31-day window rule) instead of
re-implementing the public endpoints. The provider adds the TET shape and maps the kernel's
rows onto ``curve_registry`` / ``benchmark_curves``.

Identity rules learned from the live official tree (2026-12-16):
  * local ``curve_id`` is a SHA-256-derived local key, never an official provider id;
  * the official tree has one leaf node per family name; resolve each registered family to
    that unique leaf's ``id`` and refuse missing/duplicate names;
  * a window request includes the positive-control day in the same ``searchYc`` date list
    and validates all returned rows against the stored baseline for that exact day;
  * every window must return rows for every requested trading date; an empty/partial
    response never advances coverage.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Any, ClassVar

from backend.app.providers.base import BaseProvider, NormalizedBatch, ProviderHealth
from workflow import curve_chinabond as kernel
from workflow.curve_chinabond import QUERY, TREE, check_control, post  # re-exported for tests

#: One official query per window; the public endpoint rejects ranges wider than 31 days.
MAX_WINDOW_DAYS = 31


def split_windows(start: str, end: str) -> list[tuple[str, str]]:
    """Split an inclusive range into consecutive <=31-day windows.

    The official endpoint rejects any single range wider than 31 days, so a 65-day request
    becomes 31 + 31 + 3 days (three windows) regardless of month boundaries.
    """
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if last < first:
        raise ValueError("end must not be before start")
    windows: list[tuple[str, str]] = []
    cursor = first
    while cursor <= last:
        stop = min(cursor + timedelta(days=MAX_WINDOW_DAYS - 1), last)
        windows.append((cursor.isoformat(), stop.isoformat()))
        cursor = stop + timedelta(days=1)
    return windows


def _tenors(raw: Any) -> list[float]:
    if isinstance(raw, str):
        import json
        raw = json.loads(raw)
    return sorted({round(float(value), 2) for value in raw or []})


def resolve_official_leaves(tree: Any, families: list[str]) -> dict[str, str]:
    """family name -> unique official leaf id; refuse missing or duplicated names."""
    leaves: dict[str, list[str]] = {}
    for node in tree or []:
        if not isinstance(node, dict):
            continue
        if str(node.get("isParent", "")).lower() != "false":
            continue
        name, identifier = node.get("name"), node.get("id")
        if isinstance(name, str) and isinstance(identifier, str) and identifier:
            leaves.setdefault(name, []).append(identifier)
    resolved: dict[str, str] = {}
    missing, duplicated = [], []
    for family in families:
        matches = leaves.get(family, [])
        if len(matches) == 1:
            resolved[family] = matches[0]
        elif not matches:
            missing.append(family)
        else:
            duplicated.append(family)
    if missing or duplicated:
        raise ValueError(f"登记家族与官方曲线树不匹配: missing={missing} duplicated={duplicated}")
    return resolved


class ChinaBondProvider(BaseProvider):
    """Fetch ChinaBond curves through the public endpoints."""

    name: ClassVar[str] = "chinabond"

    def __init__(self, registry: list[dict] | None = None, baseline: list[dict] | None = None,
                 control_day: str | None = None, timeout: int = 30) -> None:
        # ``registry`` rows carry the local family/curve_id/tenors; the official provider id
        # is resolved from the tree for each call, never assumed equal to curve_id/family.
        self.registry = list(registry or [])
        self.baseline = list(baseline or [])
        self.control_day = control_day
        self.timeout = timeout

    # ------------------------------------------------------------------ health
    def check_health(self) -> ProviderHealth:
        """A public HTTP endpoint needs no driver; report reachability cheaply."""
        import datetime as _dt

        try:
            tree = post(TREE)
            ok = isinstance(tree, list) and len(tree) > 0
            detail = f"官方曲线树 {len(tree)} 条" if ok else "官方曲线树为空"
        except Exception as exc:  # network failure must not raise from a status card
            ok, detail = False, f"{type(exc).__name__}: {str(exc)[:120]}"
        return ProviderHealth(
            available=ok,
            driver="http",
            detail=detail,
            checked_at=_dt.datetime.now(_dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        )

    # -------------------------------------------------------------------- TET
    def transform_query(self, params: dict) -> dict:
        start, end = params["start"], params["end"]
        control = params.get("control_day") or self.control_day
        families = params.get("families")
        selections = [row for row in self.registry if not families or row["family"] in families]
        return {
            "windows": split_windows(start, end),
            "control_day": control,
            "start": start,
            "end": end,
            "families": selections,
            "tenors": {row["family"]: _tenors(row.get("tenors")) for row in selections},
        }

    def extract_raw(self, query: dict) -> Any:
        """Read every window; no local files, no Wind.

        Each window's date list starts with its positive-control day (exactly one date
        list per curve/window, chunked at six dates as required by searchYc).  A control
        day is required and must precede the window start.
        """
        tree = post(TREE)
        families = [row["family"] for row in query["families"]]
        official = resolve_official_leaves(tree, families)
        control_day = query.get("control_day")
        payloads: list[dict] = []
        for start, end in query["windows"]:
            window_dates = [d.isoformat() for d in _date_range(start, end) if d.weekday() < 5]
            if not window_dates:
                continue
            if control_day:
                if control_day >= start:
                    raise ValueError("正控日必须早于窗口起始日")
                requested_days = [control_day, *window_dates]
            else:
                requested_days = list(window_dates)
            for row in query["families"]:
                code = official[row["family"]]
                for offset in range(0, len(requested_days), 6):
                    chunk = requested_days[offset:offset + 6]
                    params = dict(
                        xyzSelect="txym",
                        workTimes=",".join(chunk) + "," * (6 - len(chunk)),
                        dxbj="0",
                        qxll="0,",
                        yqqxN="N",
                        yqqxK="K",
                        ycDefIds=code + ",",
                        locale="CN",
                    )
                    payloads.append({
                        "family": row["family"], "curve_id": row["curve_id"], "code": code,
                        "start": start, "end": end, "days": chunk,
                        "control_day": control_day,
                        "requested_days": window_dates,
                        "data": post(QUERY, params=params),
                    })
        return {"tree": tree, "official": official, "payloads": payloads}

    @staticmethod
    def split_windows_for(query: dict) -> list[tuple[str, str]]:
        return query["windows"]

    def transform_data(self, raw: Any, query: dict) -> NormalizedBatch:
        """Aggregate all windows per family before validating completeness.

        Rules:
          * every family needs a stored baseline for the control day and must pass control;
          * every expected weekday through the overall requested end must be present for
            every family with a non-empty series containing all registered tenors;
          * only a trailing suffix of unpublished dates at the very end of the *overall*
            request may be absent (e.g. today before publication) — an interior gap, a
            missing window-end day that the next window recovers, partial tenors or an
            empty series fails the whole fetch and never advances coverage.
        """
        batch = NormalizedBatch()
        control_day = query.get("control_day")
        if not control_day:
            raise ValueError("缺少正控日")
        baseline_by_family: dict[str, list[dict]] = {}
        for node in self.baseline:
            if node.get("date") == control_day:
                baseline_by_family.setdefault(node["family"], []).append(node)
        missing_baseline = [row["family"] for row in query["families"]
                            if not baseline_by_family.get(row["family"])]
        if missing_baseline:
            raise ValueError(f"历史正控基线缺失: {missing_baseline}")

        # Group by family across every 31-day window.
        families: dict[str, dict[str, Any]] = {}
        for payload in raw["payloads"]:
            family = payload["family"]
            item = families.setdefault(family, {
                "family": family, "curve_id": payload["curve_id"], "code": payload["code"],
                "windows": [], "requested_days": [], "rows": {},
            })
            for day in payload["requested_days"]:
                if day not in item["requested_days"]:
                    item["requested_days"].append(day)
            item["windows"].append({"start": payload["start"], "end": payload["end"]})
            for row in payload.get("data") or []:
                if not isinstance(row, dict) or row.get("ycDefId") != payload["code"]:
                    continue
                day = row.get("worktime")
                if isinstance(day, str) and isinstance(row.get("seriesData"), list):
                    item["rows"].setdefault(day, row)
        for row in query["families"]:
            families.setdefault(row["family"], {
                "family": row["family"], "curve_id": row["curve_id"], "code": None,
                "windows": [], "requested_days": [], "rows": {},
            })

        expected_days: list[str] = sorted({
            day for item in families.values() for day in item["requested_days"]
        })
        # Positive control first for every family.
        for family, item in families.items():
            old = baseline_by_family.get(family) or []
            control = item["rows"].get(control_day)
            if control is None or check_control(old, control.get("seriesData") or []):
                raise ValueError(f"{family} 历史正控失败")
        # Overall trailing-only unpublished check + per-day/per-tenor completeness.
        overall_missing = [day for day in expected_days if all(day not in item["rows"] for item in families.values())]
        if overall_missing == expected_days:
            raise ValueError("整个同步区间无任何曲线响应日期")
        if overall_missing:
            trailing = expected_days[len(expected_days) - len(overall_missing):]
            if overall_missing != trailing:
                raise ValueError(f"同步区间内出现中间缺失日期: {overall_missing[:5]}")
        for family, item in families.items():
            published_days = [day for day in expected_days if day not in overall_missing]
            missing = [day for day in published_days if day not in item["rows"]]
            if missing:
                raise ValueError(f"{family} 缺失应发布日响应: {missing[:5]}")
            for day in published_days:
                series = item["rows"][day].get("seriesData") or []
                if not series:
                    raise ValueError(f"{family} {day} seriesData 为空")
                values = {round(float(k), 2): float(v) for k, v in series}
                missing_tenors = [t for t in query["tenors"].get(family, []) if round(t, 2) not in values]
                if missing_tenors:
                    raise ValueError(f"{family} {day} 缺少期限节点: {missing_tenors[:5]}")

        seen: set[tuple] = set()
        for family, item in families.items():
            code = item["code"]
            for day in expected_days:
                if day in overall_missing:
                    continue
                series = item["rows"][day].get("seriesData") or []
                values = {round(float(k), 2): float(v) for k, v in series}
                for tenor in query["tenors"].get(family, []):
                    value = values.get(round(float(tenor), 2))
                    if value is None:
                        continue
                    key = (item["curve_id"], day, round(float(tenor), 2))
                    if key in seen:
                        continue
                    seen.add(key)
                    batch.benchmark_curves.append({
                        "curve_id": item["curve_id"],
                        "trade_date": day,
                        "tenor_years": float(tenor),
                        "yield_pct": value,
                    })
        for row in query["families"]:
            family = row["family"]
            item = families.get(family) or {}
            item_days = {
                r["trade_date"] for r in batch.benchmark_curves
                if r["curve_id"] == row["curve_id"]
            }
            covered_days = sorted(item_days)
            # Advance only to the last date that every family actually covered; a family
            # missing an interior/earlier day keeps the shared boundary conservative.
            shared = set.intersection(*[
                {r["trade_date"] for r in batch.benchmark_curves if r["curve_id"] == other["curve_id"]}
                for other in query["families"]
            ]) if query["families"] else set()
            batch.curve_registry.append({
                "curve_id": row["curve_id"],
                "family": family,
                "curve_type": row.get("curve_type"),
                "tenors_json": str(sorted(query["tenors"].get(family, []))),
                "coverage_end": max(shared) if shared else None,
            })
        return batch


def _date_range(start: str, end: str):
    cursor, last = date.fromisoformat(start), date.fromisoformat(end)
    while cursor <= last:
        yield cursor
        cursor += timedelta(days=1)


__all__ = ["ChinaBondProvider", "MAX_WINDOW_DAYS", "QUERY", "TREE", "check_control", "post",
           "split_windows", "resolve_official_leaves"]
