"""Every "<Name>: <n>x<m>" line in MAIN lands in exercises_seen.

Regression: leg and groin sessions came back with `exercises_seen == []`
because only names from the keyword mapping were collected.
"""

from __future__ import annotations

from app.graphs.sub_workout_specialist.history_fetcher import _extract_exercises_seen

PLYO = """WARM-UP (5 min)

Armkreisen 10x, 6 Minisprünge leise.

MAIN (9 min)

60 s Pause zwischen allen Sätzen. STOPP: Schmerz über 2/10 → Block beenden.

Pogo Hops: 2x6 | RPE 5 | flach aus den Sprunggelenken

Squat Jump: 3x6 | RPE 5 | keine Max-Höhe

Box Jump (Stufen-Hochsprung): 3x5 | RPE 5 | still landen

FEEDBACK: morgen früh Treppe hoch.

COOL-DOWN (1 min)

Waden ausschütteln."""

LEGS = """WARM-UP (3 min)

Katze-Kuh 6x, Good Morning mit Besen 1x8

Goblet Squat: 1x5 @ 20 kg (1 KB) | RPE 4 | Aufwärmsatz

MAIN (27 min)

Pause: Wade 45 s, Abduktion 45 s. STOPP: Schmerz über 2/10 → Übung beenden.

Wadenheben einbeinig: 2x8/Seite @ 12 kg (1 KB, gleiche Hand), Tempo 3-0-3 | RPE 6

Side-Lying Hip Abduction: 3x10 rechts / 2x10 links @ 4 kg, Tempo 2-1-2 | RPE 6

LH Back Squat: 3x4 @ 40,5 kg | RPE 5-6 | Tiefe wie beim Goblet Squat

Single-Leg Hip Thrust: 3x6 rechts / 2x6 links @ Körpergewicht | RPE 6

-> Feedback: RPE 6

FEEDBACK: RPE pro Übung.

COOL-DOWN (1 min)

Locker gehen."""

GROIN = """MAIN (10 min)

Adduktoren-Squeeze isometrisch 45°: 3x45 s @ ~60–70 % | Roller zwischen den Knien

Hüftbeuger-Halten im Stand an der Wand: 3×30s/Seite @ ~50 %

Neue Übung (Variante B): 3–5×20–40s"""


def test_plyo_block():
    assert _extract_exercises_seen(PLYO) == ["Box Jump", "Pogo Hops", "Squat Jump"]


def test_leg_day_main_only_and_no_cue_matches():
    assert _extract_exercises_seen(LEGS) == [
        "LH Back Squat",
        "Side-Lying Hip Abduction",
        "Single-Leg Hip Thrust",
        "Wadenheben einbeinig",
    ]


def test_groin_block_and_unmapped_name():
    assert _extract_exercises_seen(GROIN) == [
        "Adduktoren-Squeeze",
        "Hüftbeuger-Halten",
        "Neue Übung",
    ]
