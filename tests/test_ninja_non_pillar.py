"""Rehab/mobility blocks tagged upperbody must not count as ninja pillars."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.graphs.sub_athlete_context import context_builder as cb  # noqa: E402


def _band_ar(date="2026-12-05"):
    return {
        "name": "Band-Außenrotation",
        "tags": ["upperbody"],
        "start_date_local": f"{date}T07:00:00",
        "coaching_notes": "Band-Außenrotation 3x15, Ellbogen am Körper",
    }


def test_band_ar_sets_no_pillar(monkeypatch):
    monkeypatch.setattr(cb, "_NINJA_NON_PILLAR_NAMES", ["außenrotation"])
    assert cb._detect_ninja_pillar(_band_ar()) == []


def test_band_ar_absent_from_history(monkeypatch):
    monkeypatch.setattr(cb, "_NINJA_NON_PILLAR_NAMES", ["außenrotation"])
    assert "Band-Außenrotation" not in cb._compute_last_ninja_pillar_history([_band_ar()])


def test_real_upperbody_session_still_counts(monkeypatch):
    monkeypatch.setattr(cb, "_NINJA_NON_PILLAR_NAMES", ["außenrotation"])
    a = {"name": "Oberkörper A", "tags": ["upperbody"], "coaching_notes": ""}
    assert cb._detect_ninja_pillar(a) == ["Pull", "Push"]
