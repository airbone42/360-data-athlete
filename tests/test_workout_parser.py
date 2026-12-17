"""Smoke tests for workout_parser.parse_workouts()."""
from __future__ import annotations

import pytest

from app.graphs.main_daily_planner.workout_parser import (
    REQUIRED_FIELDS,
    VALID_TAGS,
    VALID_TYPES,
    VALID_WORKOUT_TYPES,
    parse_workouts,
    prepare_workout_events,
)

_MINIMAL = {
    "type": "Run",
    "name": "Testlauf",
    "duration_min": 45,
    "workout_type": "EASY",
}


def _full(**overrides: object) -> dict:
    return {**_MINIMAL, **overrides}


# ---------------------------------------------------------------------------
# Valid inputs
# ---------------------------------------------------------------------------


def test_dict_with_workouts_key() -> None:
    notes, ws = parse_workouts({"coaching_notes": "gut", "workouts": [_full()]})
    assert notes == "gut"
    assert len(ws) == 1
    assert ws[0]["type"] == "Run"


def test_bare_list() -> None:
    notes, ws = parse_workouts([_full(), _full(type="Ride", name="Rad")])
    assert notes == ""
    assert len(ws) == 2


def test_empty_list_returns_rest_day() -> None:
    _, ws = parse_workouts([])
    assert len(ws) == 1
    assert ws[0]["workout_type"] == "RECOVERY"


def test_all_valid_types() -> None:
    for t in VALID_TYPES:
        _, ws = parse_workouts([_full(type=t)])
        assert ws[0]["type"] == t


# ---------------------------------------------------------------------------
# Tag filtering
# ---------------------------------------------------------------------------


def test_valid_tags_kept() -> None:
    _, ws = parse_workouts([_full(tags=["core", "plyo"])])
    assert set(ws[0]["tags"]) == {"core", "plyo"}


def test_legs_and_beine_both_accepted() -> None:
    """Bilingual compat during the beine → legs migration: both forms parse."""
    _, ws_legs = parse_workouts([_full(tags=["legs"])])
    assert "legs" in ws_legs[0]["tags"]
    _, ws_beine = parse_workouts([_full(tags=["beine"])])
    assert "beine" in ws_beine[0]["tags"]


def test_invalid_tags_dropped(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    with caplog.at_level(logging.WARNING):
        _, ws = parse_workouts([_full(tags=["core", "bogustag"])])
    assert "bogustag" not in ws[0]["tags"]
    assert "bogustag" in caplog.text


def test_valid_tags_constant_complete() -> None:
    expected = {"run", "ride", "core", "legs", "beine", "plyo", "balance",
                "mobility", "intervals", "ninja", "grip", "upperbody"}
    assert VALID_TAGS == expected


# ---------------------------------------------------------------------------
# Missing REQUIRED_FIELDS
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("missing_field", REQUIRED_FIELDS)
def test_missing_required_field_raises(missing_field: str) -> None:
    bad = {k: v for k, v in _MINIMAL.items() if k != missing_field}
    with pytest.raises(ValueError, match=missing_field):
        parse_workouts([bad])


# ---------------------------------------------------------------------------
# Invalid type
# ---------------------------------------------------------------------------


def test_invalid_type_raises() -> None:
    with pytest.raises(ValueError, match="invalid type"):
        parse_workouts([_full(type="Swim")])


# ---------------------------------------------------------------------------
# workout_type — soft validation (warn, never reject)
# ---------------------------------------------------------------------------


def test_workout_type_enum_complete() -> None:
    assert VALID_WORKOUT_TYPES == {
        "EASY", "LONG", "INTERVALS", "STRENGTH", "RECOVERY", "RACE",
    }


@pytest.mark.parametrize("wt", sorted(VALID_WORKOUT_TYPES))
def test_known_workout_types_pass_silently(
    wt: str, caplog: pytest.LogCaptureFixture
) -> None:
    import logging
    with caplog.at_level(logging.WARNING):
        _, ws = parse_workouts([_full(workout_type=wt)])
    assert ws[0]["workout_type"] == wt
    assert "unknown workout_type" not in caplog.text


def test_unknown_workout_type_warns_but_keeps(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Legacy values (e.g. "WORKOUT") must not be rejected — soft validation
    only logs a warning and the value is passed through unchanged."""
    import logging
    with caplog.at_level(logging.WARNING):
        _, ws = parse_workouts([_full(workout_type="WORKOUT")])
    assert ws[0]["workout_type"] == "WORKOUT"
    assert "unknown workout_type" in caplog.text


# ---------------------------------------------------------------------------
# prepare_workout_events — workout_doc payload shape
# ---------------------------------------------------------------------------


def test_endurance_event_has_no_workout_doc() -> None:
    """Run/Ride events must not carry workout_doc.

    intervals.icu parses the description (intervals_icu syntax) server-side
    and writes the resulting structured steps into workout_doc itself —
    Garmin sync then reads those steps. A pre-populated workout_doc
    (even just {"locales": []}) is treated as authoritative and suppresses
    the parsing, leaving Garmin with a single "Run Until Lap Press" step.
    Regression guard for the 2026-05-19 → 2026-05-22 incident.
    """
    for endurance_type in ("Run", "Ride"):
        events = prepare_workout_events(
            [
                {
                    "type": endurance_type,
                    "name": "Testlauf",
                    "duration_min": 45,
                    "workout_type": "EASY",
                    "intensity": "Z2",
                    "intervals_icu": "Warmup\n- Easy 5m press lap\n\nMain\n- 30m 76-84% LTHR\n\nCool-down\n- Cool-down 5m press lap",
                }
            ],
            date="2026-01-01",
        )
        assert len(events) == 1
        assert "workout_doc" not in events[0], (
            f"{endurance_type} event must not pre-populate workout_doc"
        )


def test_non_endurance_event_has_workout_doc_with_locales() -> None:
    """WeightTraining / Workout events keep explicit workout_doc with locales=[]
    to suppress intervals.icu's language-detection heuristic (Tss! → ja)."""
    events = prepare_workout_events(
        [
            {
                "type": "WeightTraining",
                "name": "Ninja",
                "duration_min": 45,
                "workout_type": "WORKOUT",
                "intensity": "medium",
                "structure": [],
                "description": "Some text",
            }
        ],
        date="2026-01-01",
    )
    assert len(events) == 1
    doc = events[0].get("workout_doc")
    assert doc is not None
    assert doc.get("locales") == []


def test_complementary_split_blocks_are_adjacent() -> None:
    """A per-focus complementary split (e.g. shoulder / core / grip) carries
    no interference gap — the blocks are scheduled back-to-back so they read
    as one slot the athlete can work through or partially complete."""
    events = prepare_workout_events(
        [
            {"type": "Workout", "name": "Schulter", "duration_min": 15,
             "workout_type": "WORKOUT", "tags": ["upperbody"]},
            {"type": "Workout", "name": "Core", "duration_min": 15,
             "workout_type": "WORKOUT", "tags": ["core"]},
            {"type": "Workout", "name": "Grip", "duration_min": 10,
             "workout_type": "WORKOUT", "tags": ["grip"]},
        ],
        date="2026-01-01",
    )
    starts = [e["start_date_local"] for e in events]
    # 06:00 → +15m → 06:15 → +15m → 06:30 (no 2h interference gap stacked in)
    assert starts == [
        "2026-01-01T06:00:00",
        "2026-01-01T06:15:00",
        "2026-01-01T06:30:00",
    ]


def test_strength_to_run_keeps_interference_gap() -> None:
    """Strength → Run still gets the 3h (no leg tags) interference gap —
    the adjacency rule only applies between two non-endurance blocks."""
    events = prepare_workout_events(
        [
            {"type": "Workout", "name": "Grip", "duration_min": 20,
             "workout_type": "WORKOUT", "tags": ["grip"]},
            {"type": "Run", "name": "Easy", "duration_min": 40,
             "workout_type": "EASY", "intensity": "Z2"},
        ],
        date="2026-01-01",
    )
    starts = sorted(e["start_date_local"] for e in events)
    # 06:00 strength → +20m +180m gap → 09:20 run
    assert starts == ["2026-01-01T06:00:00", "2026-01-01T09:20:00"]


# ---------------------------------------------------------------------------
# Ordering: the session that carries the adaptation goes first
# ---------------------------------------------------------------------------


def test_quality_run_goes_before_strength() -> None:
    """A quality endurance session takes the first slot, strength follows 6h later.

    Running economy is degraded after leg strength, and the effect bites
    hardest above ~85 % VO2max — exactly where an INTERVALS session lives.
    The paradigms file used to demand strength-first unconditionally, which
    contradicted the framework's own research.
    """
    events = prepare_workout_events(
        [
            {"type": "WeightTraining", "name": "Bein-Kraft", "duration_min": 45,
             "workout_type": "STRENGTH", "tags": ["legs"]},
            {"type": "Run", "name": "HM-Pace", "duration_min": 70,
             "workout_type": "INTERVALS", "tags": ["run", "intervals"]},
        ],
        date="2026-01-01",
    )
    by_name = {e["name"]: e["start_date_local"] for e in events}
    assert by_name["HM-Pace"] == "2026-01-01T06:00:00"
    # 06:00 + 70min run + 360min gap = 13:10
    assert by_name["Bein-Kraft"] == "2026-01-01T13:10:00"


def test_intervals_tag_alone_marks_a_quality_run() -> None:
    """The `intervals` tag qualifies even without workout_type INTERVALS —
    a race-pace block inside a long run carries the tag, not the type."""
    events = prepare_workout_events(
        [
            {"type": "WeightTraining", "name": "Kraft", "duration_min": 30,
             "workout_type": "STRENGTH", "tags": ["legs"]},
            {"type": "Run", "name": "Long mit HM-Pace", "duration_min": 100,
             "workout_type": "LONG", "tags": ["run", "intervals"]},
        ],
        date="2026-01-01",
    )
    assert events[0]["name"] == "Long mit HM-Pace"


def test_easy_run_keeps_strength_first() -> None:
    """Below the economy-sensitive intensity the old order stands: strength
    first, run after the leg-spacing gap. A Z2 run on pre-loaded legs is a
    deliberate stimulus, not an accident."""
    events = prepare_workout_events(
        [
            {"type": "Run", "name": "Easy Z2", "duration_min": 60,
             "workout_type": "EASY", "tags": ["run"]},
            {"type": "WeightTraining", "name": "Bein-Kraft", "duration_min": 45,
             "workout_type": "STRENGTH", "tags": ["legs"]},
        ],
        date="2026-01-01",
    )
    by_name = {e["name"]: e["start_date_local"] for e in events}
    assert by_name["Bein-Kraft"] == "2026-01-01T06:00:00"
    assert by_name["Easy Z2"] == "2026-01-01T12:45:00"


def test_core_block_keeps_its_slot_before_a_quality_run() -> None:
    """The quality-first inversion is a *leg* interference rule.

    A core / anti-rotation block does not load the running muscles, so it
    does not degrade running economy and must not be pushed behind the
    quality session. The post-quality slot is the one athletes reliably
    skip, and a core block is exactly where progression steps live — so
    inverting the day for it costs a real stimulus and buys the run nothing.
    """
    events = prepare_workout_events(
        [
            {"type": "Run", "name": "Threshold", "duration_min": 70,
             "workout_type": "INTERVALS", "tags": ["run", "intervals"]},
            {"type": "Workout", "name": "Rumpf-Schicht D", "duration_min": 37,
             "workout_type": "STRENGTH", "tags": ["core"]},
        ],
        date="2026-01-01",
    )
    by_name = {e["name"]: e["start_date_local"] for e in events}
    assert by_name["Rumpf-Schicht D"] == "2026-01-01T06:00:00"
    # 06:00 + 37min core + 180min non-leg strength→endurance gap = 09:37
    assert by_name["Threshold"] == "2026-01-01T09:37:00"


def test_leg_block_on_the_same_day_restores_the_inversion() -> None:
    """One leg block on the day is enough: the economy rationale applies
    again, so the quality run reclaims the first slot and every strength
    block — core included — follows it."""
    events = prepare_workout_events(
        [
            {"type": "Workout", "name": "Rumpf-Schicht D", "duration_min": 37,
             "workout_type": "STRENGTH", "tags": ["core"]},
            {"type": "WeightTraining", "name": "Bein-Kraft", "duration_min": 45,
             "workout_type": "STRENGTH", "tags": ["legs"]},
            {"type": "Run", "name": "Threshold", "duration_min": 70,
             "workout_type": "INTERVALS", "tags": ["run", "intervals"]},
        ],
        date="2026-01-01",
    )
    assert events[0]["name"] == "Threshold"
    assert events[0]["start_date_local"] == "2026-01-01T06:00:00"


def test_stretch_cap_blocks_a_long_static_hold() -> None:
    """The >30s cap still fires when the step actually names a stretch."""
    with pytest.raises(ValueError, match="stretch hold time"):
        prepare_workout_events(
            [
                {"type": "Workout", "name": "Cool-down", "duration_min": 10,
                 "workout_type": "STRENGTH", "tags": ["mobility"],
                 "structure": [{"step": "Cool-down", "duration_min": 10,
                                "description": "Figure-4 Glute-Dehnung 60 s je Seite"}]},
            ],
            date="2026-01-01",
        )


def test_stretch_cap_lets_a_hip_flexor_reset_keep_its_prescribed_dose() -> None:
    """A body region is not a modality.

    The coupled hip-flexor reset holds a posterior pelvic tilt with the glute
    switched on — it is explicitly *not* a stretch, and its dose is prescribed.
    Triggering the static-stretch cap on the region name made the only way past
    the block a shortened prescription.
    """
    events = prepare_workout_events(
        [
            {"type": "Run", "name": "Quality", "duration_min": 70,
             "workout_type": "INTERVALS", "tags": ["run", "intervals"],
             "structure": [{"step": "Drills", "duration_min": 5,
                            "description": "Gekoppelter Hüftbeuger-Reset RECHTS 60 s, links 30 s — "
                                           "Becken posterior kippen, Po anspannen, nicht in die Dehnung ziehen"}]},
        ],
        date="2026-01-01",
    )
    assert len(events) == 1


def test_a_negated_stretch_note_does_not_block_the_push() -> None:
    """"heute kein Child's Pose" is the opposite of a stretch prescription.

    Cool-down notes routinely say what is *not* done, in the same step that
    carries a legitimate long hold. Matching the bare keyword made that note
    a hard block.
    """
    events = prepare_workout_events(
        [
            {"type": "Workout", "name": "Rumpf", "duration_min": 30,
             "workout_type": "STRENGTH", "tags": ["core"],
             "structure": [{"step": "Cool-down", "duration_min": 2,
                            "description": "Bauchatmung 90 s — heute kein Child's Pose, "
                                           "vor der Quality kein statisches Dehnen"}]},
        ],
        date="2026-01-01",
    )
    assert len(events) == 1


# ---------------------------------------------------------------------------
# Explicit within-day order / start_time
# ---------------------------------------------------------------------------

_LEG_STRENGTH = {"type": "WeightTraining", "name": "Legs", "duration_min": 45,
                 "workout_type": "STRENGTH", "tags": ["legs"]}
_EASY_RUN = {"type": "Run", "name": "Morning run", "duration_min": 40,
             "workout_type": "EASY", "tags": ["run"]}


def _starts(workouts: list[dict]) -> dict:
    events = prepare_workout_events(workouts, date="2026-01-01")
    return {e["name"]: e["start_date_local"] for e in events}


def test_default_order_unchanged_without_explicit_fields() -> None:
    by_name = _starts([dict(_EASY_RUN), dict(_LEG_STRENGTH)])
    # strength first, then run after the 6h leg gap
    assert by_name["Legs"] == "2026-01-01T06:00:00"
    assert by_name["Morning run"] == "2026-01-01T12:45:00"


def test_order_puts_run_before_leg_strength_with_run_to_strength_gap() -> None:
    by_name = _starts([
        {**_LEG_STRENGTH, "order": 2},
        {**_EASY_RUN, "order": 1},
    ])
    assert by_name["Morning run"] == "2026-01-01T06:00:00"
    # easy run -> strength: default 120 min gap (not the 360 of strength -> run)
    assert by_name["Legs"] == "2026-01-01T08:40:00"


def test_workouts_without_order_follow_ordered_ones() -> None:
    by_name = _starts([dict(_LEG_STRENGTH), {**_EASY_RUN, "order": 1}])
    assert by_name["Morning run"] == "2026-01-01T06:00:00"
    assert by_name["Legs"] > by_name["Morning run"]


def test_explicit_start_time_used_verbatim(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    with caplog.at_level(logging.WARNING):
        by_name = _starts([
            {**_EASY_RUN, "order": 1, "start_time": "07:30"},
            {**_LEG_STRENGTH, "order": 2, "start_time": "14:00"},
        ])
    assert by_name["Morning run"] == "2026-01-01T07:30:00"
    assert by_name["Legs"] == "2026-01-01T14:00:00"
    assert "kept as given" not in caplog.text


def test_start_time_violating_gap_warns_but_keeps(caplog: pytest.LogCaptureFixture) -> None:
    import logging
    with caplog.at_level(logging.WARNING):
        by_name = _starts([
            {**_EASY_RUN, "order": 1},
            {**_LEG_STRENGTH, "order": 2, "start_time": "07:00"},
        ])
    assert by_name["Legs"] == "2026-01-01T07:00:00"
    assert "kept as given" in caplog.text


def test_invalid_start_time_raises() -> None:
    with pytest.raises(ValueError, match="start_time"):
        prepare_workout_events([{**_EASY_RUN, "start_time": "25:99"}], date="2026-01-01")


def test_schema_keeps_order_and_start_time() -> None:
    from app.schemas import PlannedWorkout
    w = PlannedWorkout(**_MINIMAL, order=2, start_time="07:00")
    assert (w.order, w.start_time) == (2, "07:00")


# ---------------------------------------------------------------------------
# Description vs structure (17.12.2026: "(? min): (? min):" in intervals.icu)
# ---------------------------------------------------------------------------

_GLUTE_DESC = "WARM-UP (3 min)\n\nClamshell: 1x12/Seite\n\nMAIN (11 min)\n\nSingle-Leg Hip Thrust: 3x8 rechts / 2x8 links"


def _strength(**overrides: object) -> dict:
    return {
        "type": "WeightTraining",
        "name": "Glute-Segment",
        "duration_min": 14,
        "workout_type": "WORKOUT",
        "description": _GLUTE_DESC,
        **overrides,
    }


def test_structure_with_unknown_keys_does_not_replace_the_description(
    caplog: pytest.LogCaptureFixture,
) -> None:
    w = _strength(structure=[{"title": "WARM-UP", "minutes": 3}, {"title": "MAIN", "minutes": 11}])
    with caplog.at_level("WARNING"):
        events = prepare_workout_events([w], date="2026-12-17")
    desc = events[0]["description"]
    assert "(? min)" not in desc
    assert "Single-Leg Hip Thrust" in desc
    assert events[0]["workout_doc"]["steps"] == []
    assert "structure dropped" in caplog.text


def test_unusable_structure_without_description_raises() -> None:
    w = _strength(description="", structure=[{"title": "MAIN", "minutes": 11}])
    with pytest.raises(ValueError, match="structure unusable"):
        prepare_workout_events([w], date="2026-12-17")


def test_description_wins_over_a_valid_structure() -> None:
    w = _strength(structure=[
        {"step": "Warm-up", "duration_min": 3, "description": "Clamshell"},
        {"step": "Main", "duration_min": 11, "description": "Hip Thrust"},
    ])
    ev = prepare_workout_events([w], date="2026-12-17")[0]
    assert ev["description"].startswith("WARM-UP (3 min)")
    assert "Single-Leg Hip Thrust" in ev["description"]
    # the structure still drives the explicit step durations
    assert [s["duration"] for s in ev["workout_doc"]["steps"]] == [180, 660]
    assert ev["workout_doc"]["duration"] == 840


def test_valid_structure_without_description_still_renders() -> None:
    w = _strength(description="", structure=[{"step": "Main", "duration_min": 11, "description": "Hip Thrust"}])
    ev = prepare_workout_events([w], date="2026-12-17")[0]
    assert ev["description"] == "Main (11 min): Hip Thrust"
