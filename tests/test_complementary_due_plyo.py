"""A tagged plyo block resets the plyo due-counter, however short it is.

The planner tags a plyo block only when it is a real dose (warm-up jumps stay
untagged), and a fresh pogo / squat-jump block is often done in about ten
minutes. A duration floor hid it and reported a false "Plyo overdue".
"""

from datetime import date, timedelta

import pytest

from app.graphs.sub_athlete_context import context_builder

TODAY = date(2025, 3, 30)


def _act(days_ago: int, minutes: float, tag: str, type_: str = "WeightTraining") -> dict:
    day = TODAY - timedelta(days=days_ago)
    return {
        "start_date_local": f"{day.isoformat()}T09:00:00",
        "type": type_,
        "tags": [tag],
        "moving_time": int(minutes * 60),
    }


@pytest.fixture(autouse=True)
def _no_achilles_lock(monkeypatch):
    monkeypatch.setattr(context_builder, "_achilles_plyo_locked", lambda: False)


def _line(activities: list[dict], label: str) -> str:
    text = context_builder._compute_complementary_due(activities, TODAY) or ""
    return next((line for line in text.splitlines() if f" {label} " in line), "")


@pytest.mark.parametrize("type_", ["WeightTraining", "Workout"])
def test_short_plyo_block_counts_as_last_session(type_):
    line = _line([_act(11, 16, "plyo"), _act(3, 9.5, "plyo", type_)], "Plyo")
    assert "overdue" not in line
    assert (TODAY - timedelta(days=3)).isoformat() in line
    assert "3d ago" in line


@pytest.mark.parametrize("tag,label", [("mobility", "Mobility"), ("core", "Core"), ("balance", "Balance")])
def test_short_companion_block_still_does_not_count(tag, label):
    line = _line([_act(11, 20, tag), _act(1, 5, tag)], label)
    assert "overdue" in line
