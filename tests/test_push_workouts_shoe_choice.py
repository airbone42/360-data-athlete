import asyncio

import pytest

from scripts import push_workouts as pw
from app.graphs.sub_athlete_context import context_builder as cb

CTX = {
    "shoes": [
        {"gear_key": "g1", "name": "Ride", "distance_km": 100},
        {"gear_key": "g2", "name": "Vapor", "distance_km": 50},
    ],
    "shoeRecommendation": {"primary": {"gear_id": "g2", "name": "Vapor"}},
}
RUN = [{"type": "Run", "workout_type": "INTERVALS"}]


def _enrich(monkeypatch, **kwargs):
    async def fake(*a, **k):
        return CTX

    monkeypatch.setattr(pw, "_recommend_shoes", fake)
    monkeypatch.setattr(pw.settings, "shoe_tracking_backend", "intervals")
    events = [{"type": "Run", "description": "x"}]
    asyncio.run(pw._enrich_with_shoes(events, RUN, "", "2026-01-01", **kwargs))
    return events[0]["description"]


@pytest.mark.parametrize("choice", ["g1", "ride"])
def test_choice_writes_footer_and_marker(monkeypatch, choice):
    desc = _enrich(monkeypatch, shoe=choice, shoe_reason="more cushion")
    assert "Shoe recommendation: Ride (100 km) — more cushion" in desc
    assert "[coach-gear:g1]" in desc and "[coach-gear-choice]" in desc
    assert "Vapor" not in desc


def test_unknown_shoe_aborts(monkeypatch):
    with pytest.raises(ValueError):
        _enrich(monkeypatch, shoe="nope")


def test_context_keeps_deliberate_choice_outside_advisor_filters():
    events = [{"type": "Run", "start_date_local": "2026-01-01T09:00:00",
               "description": "[coach-gear:g1]\\n[coach-gear-choice]"}]
    planned = cb._build_shoe_planned_workouts(events, "2026-01-01")
    ctx = {**CTX, "shoeRecommendation": {"primary": {"gear_id": "g2"}, "eligible": ["g2"]}}
    out = cb._apply_coach_gear_ssot(ctx, planned)
    assert out["shoeRecommendation"]["primary"]["gear_id"] == "g1"
