"""Tests for exercise-level prescription-compliance tracking."""

from __future__ import annotations

from datetime import date

import pytest

from app.analytics import prescription_compliance as pc


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("täglich", 1),
        ("taeglich", 1),
        ("daily", 1),
        ("alle 2 Tage", 2),
        ("alle 3 Tage", 3),
        ("every 2 days", 2),
        ("2x/Woche", 5),
        ("3x/Woche", 4),
        ("1x/Woche", 8),
        ("wöchentlich", 8),
        ("woechentlich", 8),
        ("weekly", 8),
        ("gelegentlich mal", None),
        ("", None),
    ],
)
def test_parse_frequency(raw, expected):
    assert pc.parse_frequency(raw) == expected


def test_parse_prescriptions_strips_heading_documentation():
    md = (
        "### Single-Leg Hip Thrust (Kernlift-Option A)\n"
        "- **Soll-Frequenz:** 2x/Woche — Begründung nach dem Gedankenstrich\n"
        "### TRX Plank (Arme angewinkelt) — Physio-Protokoll ab 27.07.2026\n"
        "- **Soll-Frequenz:** alle 2 Tage\n"
        "### Ohne Deklaration\n"
        "- irgendeine Zeile\n"
    )
    got = pc.parse_prescriptions(md)
    assert [g["name"] for g in got] == ["Single-Leg Hip Thrust", "TRX Plank"]
    # Prose after the dash is documentation, not part of the cadence.
    assert got[0]["raw_frequency"] == "2x/Woche"
    assert got[0]["max_gap_days"] == 5
    assert got[1]["max_gap_days"] == 2


def test_umlaut_spellings_match_each_other():
    """Descriptions use real umlauts and ASCII digraphs interchangeably."""
    assert pc._normalise("TRX Rücken-Hochdrücken") == pc._normalise(
        "trx ruecken-hochdruecken"
    )


def _activity(day: str, names: list[str], workout_name: str = "session",
              activity_type: str = "WeightTraining") -> dict:
    """An intervals.icu activity whose description lists the given exercises."""
    return {
        "start_date_local": f"{day}T18:00:00",
        "name": workout_name,
        "type": activity_type,
        "description": "\n".join(f"{n}: 3x8 RPE 6" for n in names),
    }


MD = (
    "### Single-Leg Hip Thrust (Kernlift-Option A)\n"
    "- **Soll-Frequenz:** 2x/Woche\n"
)


def test_related_variant_never_counts_as_execution():
    """A related variant must not mark a different exercise as executed.

    An alias table collapses a single-leg glute bridge and a single-leg hip
    thrust under one key. Counting that as the prescribed hip thrust would
    report a never-executed prescription as satisfied — the one failure this
    checker must not have.
    """
    acts = [_activity("2026-07-30", ["Single-Leg Glute Bridge (neu)"])]

    findings = pc.compute_prescription_compliance(MD, date(2026, 7, 31), acts)
    assert len(findings) == 1
    assert findings[0]["status"] == "never"


def test_recent_execution_clears_the_finding():
    acts = [_activity("2026-07-30", ["Single-Leg Hip Thrust"])]

    assert pc.compute_prescription_compliance(MD, date(2026, 7, 31), acts) == []


def test_stale_execution_is_reported_with_the_gap():
    acts = [_activity("2026-07-20", ["Single-Leg Hip Thrust"])]

    findings = pc.compute_prescription_compliance(MD, date(2026, 7, 31), acts)
    assert len(findings) == 1
    assert findings[0]["status"] == "overdue"
    assert findings[0]["days_since"] == 11
    assert findings[0]["last_execution"] == "2026-07-20"


def test_no_declaration_means_no_tracking():
    md = "### Irgendeine Übung\n- **Aktueller Stand:** 3x10\n"
    assert pc.compute_prescription_compliance(md, date(2026, 7, 31), []) == []


def test_format_findings_is_none_when_clean():
    assert pc.format_findings([]) is None


BLOCK_MD = (
    "### Schulter-Mobilisation + Atemübungen — Physio-Protokoll\n"
    "- **Soll-Frequenz:** alle 2 Tage\n"
)


def test_block_prescription_counts_its_own_session():
    """A block-level prescription is executed when its session ran.

    The block's parts are logged under their own names; the block name only
    ever appears as the session name. Reading exercises alone reported a
    block run every other day as "never executed".
    """
    acts = [_activity(
        "2026-10-09",
        ["Open Book Seitenlage"],
        workout_name="Schulter-Mobilisation + Atemübungen (Urlaubsfassung)",
        activity_type="Workout",
    )]

    assert pc.compute_prescription_compliance(BLOCK_MD, date(2026, 10, 10), acts) == []


def test_session_name_needs_prefix_not_mention():
    """A session that only mentions the exercise in its title does not count."""
    acts = [_activity("2026-07-30", [], workout_name="Bein-Tag mit Single-Leg Hip Thrust")]

    findings = pc.compute_prescription_compliance(MD, date(2026, 7, 31), acts)
    assert len(findings) == 1
    assert findings[0]["status"] == "never"


def test_run_description_is_not_read_as_exercises():
    """Only strength sessions list exercises; a run description is prose."""
    acts = [_activity("2026-07-30", ["Single-Leg Hip Thrust"], activity_type="Run")]

    findings = pc.compute_prescription_compliance(MD, date(2026, 7, 31), acts)
    assert [f["status"] for f in findings] == ["never"]


def test_activity_outside_the_window_is_ignored():
    acts = [_activity("2026-05-01", ["Single-Leg Hip Thrust"])]

    findings = pc.compute_prescription_compliance(
        MD, date(2026, 7, 31), acts, lookback_days=28
    )
    assert [f["status"] for f in findings] == ["never"]


PARTS_MD = (
    "### Mobility Block — Protocol\n"
    "- **Soll-Frequenz:** alle 2 Tage\n"
    "- **Zählt als Ausführung:** Wall Angel, Banded No-Wall Slide — Rationale\n"
    "- **Tags:** mobility\n"
)


def test_parse_prescriptions_reads_aliases_and_tags():
    got = pc.parse_prescriptions(PARTS_MD)
    assert len(got) == 1
    assert got[0]["aliases"] == ["Wall Angel", "Banded No-Wall Slide"]
    assert got[0]["tags"] == ["mobility"]
    assert got[0]["max_gap_days"] == 2


def test_parse_prescriptions_lines_after_frequency_stay_with_entry():
    md = PARTS_MD + "### Next\n- **Soll-Frequenz:** täglich\n"
    got = pc.parse_prescriptions(md)
    assert [g["name"] for g in got] == ["Mobility Block", "Next"]
    assert got[1]["aliases"] == [] and got[1]["tags"] == []


def test_alias_in_exercise_list_counts():
    acts = [_activity("2026-10-09", ["Wall Angel"], workout_name="Core + Mobility")]
    assert pc.compute_prescription_compliance(PARTS_MD, date(2026, 10, 10), acts) == []


def test_alias_in_prose_description_of_non_strength_type_counts():
    acts = [{
        "start_date_local": "2026-10-09T18:00:00", "name": "Evening flow",
        "type": "Yoga", "description": "Wall Angel, No-Wall Slide 2x8",
    }]
    # "Wall Angel" is a declared part: any hit is enough.
    assert pc.compute_prescription_compliance(PARTS_MD, date(2026, 10, 10), acts) == []


def test_alias_mention_in_run_description_does_not_count():
    acts = [{
        "start_date_local": "2026-10-09T18:00:00", "name": "Easy run",
        "type": "Run", "description": "Skipped the wall angel work today.",
    }]
    findings = pc.compute_prescription_compliance(PARTS_MD, date(2026, 10, 10), acts)
    assert findings and findings[0]["status"] == "never"


def test_alias_outside_lookback_is_ignored():
    acts = [_activity("2026-07-01", ["Wall Angel"])]
    findings = pc.compute_prescription_compliance(
        PARTS_MD, date(2026, 10, 10), acts, lookback_days=28
    )
    assert findings and findings[0]["status"] == "never"


COVERAGE = [{
    "covers": {"mobility"},
    "tags_any": {"physio"},
    "match_re": None,
    "workout_re": __import__("re").compile("schulter|shoulder|mobility", 2),
}]


def test_external_session_with_scope_is_credited():
    acts = [{
        "start_date_local": "2026-10-09T10:00:00", "name": "Therapy (clinic)",
        "type": "Workout", "tags": ["mobility", "physio"], "description": "",
    }]
    assert pc.compute_prescription_compliance(
        PARTS_MD, date(2026, 10, 10), acts, coverage=COVERAGE
    ) == []


def test_external_session_not_credited_without_coverage_or_tags():
    acts = [{
        "start_date_local": "2026-10-09T10:00:00", "name": "Therapy (clinic)",
        "type": "Workout", "tags": ["mobility", "physio"], "description": "",
    }]
    assert pc.compute_prescription_compliance(
        PARTS_MD, date(2026, 10, 10), acts
    )[0]["status"] == "never"
    no_tags = PARTS_MD.replace("- **Tags:** mobility\n", "")
    assert pc.compute_prescription_compliance(
        no_tags, date(2026, 10, 10), acts, coverage=COVERAGE
    )[0]["status"] == "never"


def test_external_session_workout_match_must_fit_the_prescription():
    cov = [{**COVERAGE[0], "workout_re": __import__("re").compile("knee", 2)}]
    acts = [{
        "start_date_local": "2026-10-09T10:00:00", "name": "Therapy (clinic)",
        "type": "Workout", "tags": ["physio"], "description": "",
    }]
    assert pc.compute_prescription_compliance(
        PARTS_MD, date(2026, 10, 10), acts, coverage=cov
    )[0]["status"] == "never"


def test_load_external_coverage_reads_config(tmp_path, monkeypatch):
    import json

    cfg = tmp_path / "external_coverage.json"
    cfg.write_text(json.dumps({"sessions": [
        {"tags_any": ["physio"], "covers": ["mobility"], "workout_match": "shoulder"},
        {"covers": ["core"]},  # neither match nor tags_any: dropped
        {"match": "(", "covers": ["core"]},  # invalid regex: dropped
    ]}))
    monkeypatch.setattr(
        "app.utils.paths.resolve_config", lambda name: cfg, raising=True
    )
    got = pc.load_external_coverage()
    assert len(got) == 1 and got[0]["covers"] == {"mobility"}


# --- name tolerance (bracket suffixes, carrier titles, markdown) -----------

SIDE_PLANK_MD = (
    "### Side Plank mit Drehung nach unten (T-Reach)\n"
    "- **Soll-Frequenz:** alle 2 Tage\n"
)
MOBI_MD = (
    "### Schulter-Mobilisation + Atemübungen — Physio-Protokoll\n"
    "- **Soll-Frequenz:** alle 2 Tage\n"
)


def _act(day, name, description="", type_="WeightTraining"):
    return {
        "start_date_local": f"{day}T08:00:00",
        "name": name,
        "type": type_,
        "description": description,
    }


def test_side_plank_with_bracket_suffix_in_description():
    acts = [
        _act(
            "2026-11-27",
            "Schicht D – Seitkette vor dem Sweet Spot",
            "- Side Plank mit Drehung nach unten (T-Reach): 3x 12 Wdh je Seite",
        )
    ]
    assert (
        pc.compute_prescription_compliance(SIDE_PLANK_MD, date(2026, 11, 29), acts)
        == []
    )


def test_side_plank_with_markdown_bold_line():
    acts = [
        _act(
            "2026-11-27",
            "Schicht D – Seitkette vor dem Sweet Spot",
            "**Side Plank mit Drehung nach unten (T-Reach):** 3x 12 Wdh je Seite",
        )
    ]
    assert (
        pc.compute_prescription_compliance(SIDE_PLANK_MD, date(2026, 11, 29), acts)
        == []
    )


def test_carrier_title_with_shortened_exercise_name():
    acts = [_act("2026-11-28", "Schicht D – Side Plank mit Drehung")]
    assert (
        pc.compute_prescription_compliance(SIDE_PLANK_MD, date(2026, 11, 29), acts)
        == []
    )


def test_mobility_session_variant_title_counts():
    acts = [_act("2026-11-28", "Schulter-Mobilisation + Atmung", type_="Workout")]
    assert (
        pc.compute_prescription_compliance(MOBI_MD, date(2026, 11, 29), acts) == []
    )


def test_similar_title_with_other_exercise_does_not_count():
    md = "### Single-Leg Hip Thrust\n- **Soll-Frequenz:** alle 2 Tage\n"
    acts = [_act("2026-11-28", "Single-Leg Squat Tag")]
    findings = pc.compute_prescription_compliance(md, date(2026, 11, 29), acts)
    assert [f["status"] for f in findings] == ["never"]


def test_old_execution_still_overdue():
    acts = [_act("2026-11-13", "Schicht D – Side Plank mit Drehung")]
    findings = pc.compute_prescription_compliance(
        SIDE_PLANK_MD, date(2026, 11, 29), acts
    )
    assert findings and findings[0]["status"] == "overdue"


# --- regression t-2203: three stale 🔴 findings of 2026-12-04 ----------------

T2203_MD = (
    "### Schulter-Mobilisation + Atemübungen\n- **Soll-Frequenz:** alle 2 Tage\n\n"
    "### Side Plank mit Drehung nach unten (T-Reach)\n- **Soll-Frequenz:** alle 3 Tage\n\n"
    "### Single-Leg Hip Thrust\n- **Soll-Frequenz:** alle 7 Tage\n"
)


def test_t2203_three_stale_findings_resolved():
    acts = [
        _act("2026-12-03", "Schulter-Mobi + Atmung", type_="Workout"),
        _act(
            "2026-12-03",
            "Schicht D – Rumpf-Ausdauer ohne Beinlast",
            "Side Plank mit Drehung nach unten (T-Reach), Füße gestapelt: 3x12/Seite",
        ),
        _act(
            "2026-11-30",
            "Glute-Segment 1/2 KW49",
            "Single-Leg Hip Thrust: 3×8/Seite | RPE 7 | Hüfte oben halten",
        ),
    ]
    findings = pc.compute_prescription_compliance(T2203_MD, date(2026, 12, 4), acts)
    assert findings == []
