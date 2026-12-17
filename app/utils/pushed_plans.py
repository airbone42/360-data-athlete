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


def record(events: list[dict], created: list[dict], date_str: str) -> None:
    """Store the pushed description per created event id (bulk order = input order)."""
    try:
        if not created or len(created) != len(events):
            return
        data = _load()
        cutoff = (date.today() - timedelta(days=KEEP_DAYS)).isoformat()
        data = {k: v for k, v in data.items() if str(v.get("date", "")) >= cutoff}
        for ev, got in zip(events, created):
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
