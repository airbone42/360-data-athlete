"""Remember the description text the coach pushed for each planned event.

``scripts/sync_description_drift.py`` must tell an athlete edit apart from the
plan itself. The plan (e.g. a recovery-week dose of 2x8 against an anchor of
3x8) differs from ``exercise_progressions.md`` by design; only a description
that differs from the text we pushed is an edit. intervals.icu keeps no event
history, so the pushed text is recorded here at push time.

Storage: ``DATA_DIR/pushed_plans.json`` → ``{event_id: {"date": ISO, "description": str}}``,
pruned to the last ``KEEP_DAYS`` days. All functions are best-effort: a failure
here must never block a push or an analysis.
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

from app.utils import paths

KEEP_DAYS = 45


def _path() -> Path:
    return paths.DATA_DIR / "pushed_plans.json"


def _load() -> dict:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _match(events: list[dict], created: list[dict]) -> list[tuple[dict, dict]]:
    """Pair each created event with the event that was sent.

    The bulk response does not keep the request order (17.12.2026: the ride and
    the mobility block came back swapped, so each id got the other's text and the
    drift sync would have read a plan as an athlete edit). Pair by ``uid`` first,
    then by a unique (name, type); positional only when the response carries
    neither (test stubs). An event that cannot be paired is left out.
    """
    by_uid = {e["uid"]: e for e in events if e.get("uid")}
    by_key: dict[tuple, list[dict]] = {}
    for e in events:
        by_key.setdefault((e.get("name"), e.get("type")), []).append(e)
    if not any(g.get("uid") or g.get("name") for g in created):
        return list(zip(events, created)) if len(events) == len(created) else []
    pairs = []
    for got in created:
        ev = by_uid.get(got.get("uid")) if got.get("uid") else None
        if ev is None:
            same = by_key.get((got.get("name"), got.get("type"))) or []
            ev = same[0] if len(same) == 1 else None
        if ev is not None:
            pairs.append((ev, got))
    return pairs


def record(events: list[dict], created: list[dict], date_str: str) -> None:
    """Store the pushed description per created event id."""
    try:
        if not created:
            return
        pairs = _match(events, created)
        if not pairs:
            return
        data = _load()
        cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
        data = {k: v for k, v in data.items() if str(v.get("date", "")) >= cutoff}
        for ev, got in pairs:
            ev_id = got.get("id")
            desc = ev.get("description")
            if ev_id is None or not desc:
                continue
            data[str(ev_id)] = {"date": date_str, "description": desc}
        _path().parent.mkdir(parents=True, exist_ok=True)
        _path().write_text(
            json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    except Exception:  # noqa: BLE001 — bookkeeping only
        pass


def lookup(event_id: str | int | None) -> str | None:
    """Return the description pushed for ``event_id``, or None when unknown."""
    if event_id is None:
        return None
    entry = _load().get(str(event_id))
    if isinstance(entry, dict):
        return entry.get("description") or None
    return None
