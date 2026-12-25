"""Warm-up overlap detector: real duplicates count, deliberate omissions do not."""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from check_warmup_overlap import detect_overlaps, find_drills  # noqa: E402


def test_dosed_drill_is_found() -> None:
    assert find_drills("Cat-Cow 2x8") == {"Cat-Cow"}


def test_prose_without_dose_is_ignored() -> None:
    assert find_drills("A-Skips folgen im Lauf-WU") == set()


def test_negated_reference_with_dose_is_ignored() -> None:
    text = (
        "WARM-UP (5 min)\n"
        "Cat-Cow und Glute Bridge laufen heute schon im Bein-Warm-up (5 min) — hier deshalb nicht doppelt\n"
        "Band Pull-Apart 2x15\n"
    )
    assert find_drills(text) == set()


def test_english_reference_is_ignored() -> None:
    assert find_drills("Leg Swings 2x10 already covered in the run warm-up") == set()


def test_overlap_only_from_prescriptions() -> None:
    workouts = [
        {"name": "Run", "description": "Cat-Cow 2x8\nA-Skips 2x20m"},
        {"name": "Core", "description": "Cat-Cow 2x8 läuft heute schon im Lauf-Warm-up — entfällt\nDead Bug 3x10"},
        {"name": "Legs", "description": "A-Skips 2x20m"},
    ]
    overlaps = detect_overlaps(workouts)
    assert overlaps == [{"drill": "A-Skips", "in_workouts": ["Run", "Legs"]}]


def test_a_skip_name_does_not_trip_reference_filter() -> None:
    # "Skip" must not be mistaken for an omission marker.
    assert find_drills("A-Skips 2x20m") == {"A-Skips"}


def test_only_warmup_sections_are_compared() -> None:
    text = (
        "STOPP: nach 2 min keine Besserung, Steigerungen streichen\n"
        "WARM-UP (1 min)\n"
        "Cat-Cow 2x8\n"
        "MAIN (10 min)\n"
        "Hip Flexor Stretch 2x30s\n"
        "COOL-DOWN (1 min)\n"
        "Schulterkreisen 1x10\n"
    )
    assert find_drills(text) == {"Cat-Cow"}


def test_interval_run_format_stops_at_main() -> None:
    text = "Warmup\n- Warmup 10m\n- A-Skips 2x20m\n\nMain\n- Easy 20m\n\nStrides 4x\n- Steigerung 20s\n"
    assert find_drills(text) == {"A-Skips"}


def test_activation_header_counts_as_warmup() -> None:
    text = "AKTIVIERUNG (5 min)\nA-Skips 2x20m\nBALANCE-HAUPTTEIL\nPogo Hops 2x10"
    assert find_drills(text) == {"A-Skips"}


def test_block_named_exercise_is_not_a_header() -> None:
    assert find_drills("WARM-UP\nBlock Pull 2x5\nCat-Cow 2x8") == {"Cat-Cow"}


def test_isometric_hip_flexor_hold_is_not_a_mobility_drill() -> None:
    assert find_drills("WARM-UP\nHüftbeuger-Halten im Stand an der Wand: 3x30s/Seite") == set()
    assert find_drills("Isometric hip flexor hold 3x30s") == set()


def test_hip_flexor_mobility_is_still_found() -> None:
    assert find_drills("WARM-UP\nHüftbeuger-Ausfallschritt 10x/Seite") == {"Hip Flexor Mobilität"}
    assert find_drills("Hip Flexor Stretch 30s halten") == {"Hip Flexor Mobilität"}


def test_drill_named_only_in_the_note_is_ignored() -> None:
    balance = (
        "AKTIVIERUNG (5 min)\n\n"
        "Becken-Kreise im Stand: 10×/Richtung | Ersatz für Beinpendel, solange die Leiste reizt\n\n"
        "Inchworm: 5× — aus dem Stand in die High-Plank\n\n"
        "BALANCE-HAUPTTEIL\n\n"
        "Inselpfad im Tempo: 3×30s"
    )
    run = "Warmup\n- Beinpendel 2m — 10x/Seite locker aus der Hüfte\n"
    workouts = [{"name": "Balance", "description": balance}, {"name": "Run", "description": run}]
    assert find_drills(run) == {"Beinpendel/Leg Swings"}
    assert detect_overlaps(workouts) == []


def test_drill_in_step_cue_is_ignored() -> None:
    assert find_drills("- Pelvis circles 1m — stands in for leg swings") == set()
    assert find_drills("- Hip Flexor 30s — per side") == {"Hip Flexor Mobilität"}
