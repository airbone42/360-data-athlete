"""`exercises_seen` reads exercise names only, never cue or rationale text."""

from __future__ import annotations

from app.graphs.sub_workout_specialist.history_fetcher import _extract_exercises_seen

BALANCE = """BALANCE MAIN

Slackline walk: 3-5x20-40s, full rest | low tension. Hop paths and Lateral Bounds only after plyo clearance.

Stepping stones forward: 3-5x20-40 s | replaces Box Jump for now

Without a slackline use stepping stones; Pogo Hops come back later.
"""


def test_cue_and_prose_mentions_do_not_count():
    assert _extract_exercises_seen(BALANCE) == ["Slackline walk", "Stepping stones forward"]


def test_lines_without_set_format_still_count():
    text = """MAIN
Dead Bug 10x
- Bird Dog 30 s — slow, not a Side Plank
Band Pull-Apart 1×10 light band
"""
    assert _extract_exercises_seen(text) == ["Banded Pull-Apart", "Bird Dog", "Dead Bug"]


def test_name_with_dash_before_the_colon_is_kept():
    text = "MAIN\nShoulder — External Rotation: 3x12\n"
    assert "Schulter-Außenrotation Band" in _extract_exercises_seen(text)
