"""Shared date extraction for intervals.icu activity/event/note dicts."""

from __future__ import annotations

import re


def activity_date(a: dict) -> str:
    """Return the ISO ``YYYY-MM-DD`` date-of-activity/event, or ``""``.

    Canonical extraction: prefer ``start_date_local`` (athlete-local
    timestamp, present on activities and most events/notes), fall back to
    ``start_date`` (present on some events that lack a local timestamp),
    and finally ``""`` when neither is set. Callers that need a different
    default (e.g. today's date, or ``"-"``) or that key on a different
    field (e.g. wellness records keyed by ``"id"``) must not use this
    helper — it is specifically the ``start_date_local``/``start_date``
    fallback chain used across the intervals.icu cache and context layers.
    """
    return (a.get("start_date_local") or a.get("start_date") or "")[:10]


# Tricorder (the athlete's check-off app) appends one line to the planned
# event when the athlete ticks a session off. "Nicht gemacht" there means the
# session was deliberately skipped.
_SKIPPED_FEEDBACK = re.compile(r"->\s*feedback:\s*nicht gemacht", re.IGNORECASE)


def event_marks_skipped(event_description: str | None) -> bool:
    """True when the planned event carries a "Nicht gemacht" feedback line."""
    return bool(event_description and _SKIPPED_FEEDBACK.search(event_description))


def effective_description(activity: dict) -> str:
    """Workout text of an activity: its own description, else the paired event's.

    An activity created by ticking a session off without a recorded file
    (manual activity) has ``description = null`` — the text of what was
    planned and done lives only on the paired planned event
    (``event_description``, attached by the caller). Falling back to it keeps
    the exercise history and the prescription compliance from reading a
    manual activity as an empty session. An event marked "Nicht gemacht" is
    not an execution and yields ``""``.
    """
    own = activity.get("description")
    if own and str(own).strip():
        return str(own)
    event = activity.get("event_description")
    if not event or event_marks_skipped(event):
        return ""
    return str(event)
