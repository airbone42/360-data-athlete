"""A manual (Tricorder tick) activity has no description of its own.

The text of what was planned and done lives on the paired event. The type
history and the prescription compliance must read it from there, and an event
marked "Nicht gemacht" must not count as an execution.
"""
from __future__ import annotations

from datetime import date

from app.analytics import prescription_compliance as pc
from app.graphs.sub_workout_specialist import history_fetcher as hf
from app.utils.activity_helpers import effective_description

EVENT_TEXT = (
    "HAUPTTEIL\n"
    "Side Plank mit Drehung: 3x8 | RPE 6\n"
    "Dead Bug: 3x10 | RPE 5\n"
    "-> Feedback: Passt (Tricorder, 03.12. 18:02)\n"
)
SKIPPED_TEXT = EVENT_TEXT + "-> Feedback: Nicht gemacht (Tricorder, 03.12.): krank\n"


def _manual(event_description: str | None, **extra) -> dict:
    return {
        "id": "i1",
        "name": "Core",
        "type": "WeightTraining",
        "start_date_local": "2026-12-03T18:00:00",
        "description": None,
        "paired_event_id": 42,
        "event_description": event_description,
        **extra,
    }


def test_effective_description_prefers_own_text():
    act = _manual(EVENT_TEXT, description="own text")
    assert effective_description(act) == "own text"


def test_effective_description_falls_back_to_event():
    assert effective_description(_manual(EVENT_TEXT)) == EVENT_TEXT


def test_effective_description_ignores_skipped_event():
    assert effective_description(_manual(SKIPPED_TEXT)) == ""


def test_slim_activity_reads_exercises_and_feedback_from_event():
    slim = hf._slim_activity(_manual(EVENT_TEXT))
    assert "Side Plank" in slim["exercises_seen"]
    assert "Dead Bug" in slim["exercises_seen"]
    assert "Feedback: Passt" in slim["description"]  # escaped for the prompt
    assert slim["description_source"] == "paired_event"


def test_slim_activity_skipped_event_is_not_executed():
    slim = hf._slim_activity(_manual(SKIPPED_TEXT))
    assert slim["exercises_seen"] == []
    assert slim["description"] is None


def test_slim_activity_own_description_has_no_source_marker():
    slim = hf._slim_activity(_manual(None, description="Dead Bug: 3x10"))
    assert "description_source" not in slim


class _FakeClient:
    def __init__(self, events: dict, fail: set | None = None):
        self.events, self.fail, self.calls = events, fail or set(), []

    async def get_event(self, event_id: str) -> dict:
        self.calls.append(event_id)
        if event_id in self.fail:
            raise RuntimeError("boom")
        return self.events[event_id]


async def test_attach_fetches_only_when_description_empty_and_paired():
    client = _FakeClient({"42": {"description": EVENT_TEXT}}, fail={"7"})
    manual = _manual(None)
    own = _manual(None, id="i2", description="has text", paired_event_id=43)
    unpaired = _manual(None, id="i3", paired_event_id=None)
    broken = _manual(None, id="i4", paired_event_id=7)

    out = await hf._attach_event_descriptions(client, [manual, own, unpaired, broken])

    assert out[0]["event_description"] == EVENT_TEXT
    assert client.calls == ["42", "7"]
    assert out[1] is own and out[2] is unpaired
    assert out[3] is broken  # fail-soft


MD = (
    "### Side Plank mit Drehung\n"
    "- **Soll-Frequenz:** alle 2 Tage\n"
)


def test_compliance_counts_execution_from_paired_event():
    acts = [_manual(EVENT_TEXT)]
    assert pc.compute_prescription_compliance(MD, date(2026, 12, 4), acts) == []


def test_compliance_ignores_skipped_event():
    acts = [_manual(SKIPPED_TEXT)]
    findings = pc.compute_prescription_compliance(MD, date(2026, 12, 4), acts)
    assert [f["status"] for f in findings] == ["never"]
