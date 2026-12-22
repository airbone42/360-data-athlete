"""Mechanical plan validator — checks planned workouts against training paradigms.

Plugin architecture: each rule is a function `check_<name>(workouts, ctx) -> list[Finding]`.
Register new rules in `RULES`.

Input: JSON array (workouts with description/intervals_icu) via --file or stdin.
Output: JSON with findings[].
Exit code: 1 if ERROR finding present, else 0.

Usage:
    echo '[{...}]' | python3 scripts/validate_plan.py --date YYYY-MM-DD
    python3 scripts/validate_plan.py --date YYYY-MM-DD --file /tmp/workouts.json
    python3 scripts/validate_plan.py --date YYYY-MM-DD --file plan.json --json   # JSON output instead of plain text
    python3 scripts/validate_plan.py --date YYYY-MM-DD --file plan.json --rule R001   # run a single rule
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import dataclass, field, asdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Callable

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.api.intervals_client import IntervalsClient
from app.config import settings
from app.utils.activity_helpers import activity_date
from app.utils.impact_load import LONG_RUN_MIN_MINUTES, compute_run_day_streak
from app.utils.load_progression import (
    HARD_SIGNATURE_RE,
    compute_deload_due,
    is_quality_run,
    is_race,
    longest_run_30d,
    parse_load_rules,
    quality_density,
    recovery_block_active,
    session_spike,
    step_duration_seconds as _step_duration_seconds,
)
from app.utils.date_parse import parse_config_date
from app.utils.recovery_week import parse_recovery_week


SEVERITY_ERROR = "ERROR"
SEVERITY_WARNING = "WARNING"
SEVERITY_INFO = "INFO"


@dataclass
class Finding:
    rule_id: str
    severity: str
    workout: str
    message: str
    suggestion: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Context:
    target_date: str
    athlete_static: str = ""
    athlete_status: str = ""
    training_paradigms: str = ""
    exercise_progressions: str = ""
    competition_plan: str = ""
    recent_notes: list[dict] = field(default_factory=list)
    recent_activities: list[dict] = field(default_factory=list)
    sport_settings: list[dict] = field(default_factory=list)
    injury_locks: dict[str, list[str]] = field(default_factory=dict)
    # R024 — per-tag exercise whitelist + minimum count (config/exercise_tag_mapping.json)
    tag_content_map: dict[str, dict] = field(default_factory=dict)
    # Per-zone allow-patterns (regex strings) that exempt a matching exercise
    # line from the zone's lock — athlete-specific clearances documented in
    # config/injury_locks.json (e.g. a cleared passive Dead Hang). The
    # framework default (config.example) keeps these empty so a fresh user
    # starts fully locked.
    injury_lock_allows: dict[str, list[str]] = field(default_factory=dict)
    # Per-zone block-patterns (regex strings) of exercises blocked while the
    # zone's lock is active. Zone "shoulder" falls back to the built-in
    # SHOULDER_LOCK_PATTERNS when absent.
    injury_lock_blocks: dict[str, list[str]] = field(default_factory=dict)
    weekly_hard_reize_balance: str = ""
    # Longer run history (~10 weeks) for R035's calendar-deload walk; only
    # fetched when `deload_every_n_weeks` is configured. Falls back to
    # recent_activities when empty.
    load_history_activities: list[dict] = field(default_factory=list)
    # Days until the next race (RACE_A/B/C on the calendar), None when none is
    # scheduled within the lookahead or the fetch failed. Used by R025 to keep
    # a sauna out of the pre-race dehydration window.
    race_days_ahead: int | None = None
    # Current fitness (CTL) — fetched fail-soft from intervals.icu wellness;
    # None when offline / fetch failed. Used by R014 to map onto the
    # per-phase easy-run band in competition_plan.md.
    ctl: float | None = None
    # WARNING findings from failed remote fetches in load_context() —
    # surfaced by run_validation() so rules that silently self-deactivate
    # on missing context (R004/R006/R014/R017) are visible as degraded.
    load_warnings: list[Finding] = field(default_factory=list)
    # Planned workouts on the day after target_date (calendar WORKOUT events),
    # None when not fetched. Used by R041 (PAP lock needs a quality today or
    # tomorrow).
    tomorrow_workouts: list[dict] | None = None
    # R042 — which external session covers which stimulus
    # (config/external_coverage.json, empty = rule off), plus the external
    # sessions on target_date: calendar WORKOUT events (None when not
    # fetched) and agenda-feed appointments (None when not fetched).
    external_coverage: list[dict] = field(default_factory=list)
    day_calendar_events: list[dict] | None = None
    day_appointments: list[dict] | None = None


# ─────────────────────────── Helpers ───────────────────────────

# Exercises where >15 reps are explicitly allowed (iso-holds, mobility, plyo-hops, activation).
HIGH_REP_WHITELIST = [
    r"\bpogo[-\s]?(hop|jump)",
    r"\bjumping jack",
    r"\bhampelmann",
    r"\bhigh knee", r"\bkniehub",
    r"\bbutt kick", r"\banfersen",
    r"\ba-?skip", r"\bb-?skip",
    r"\bbeinpendel", r"\bleg swing",
    r"\bschulterkreis", r"\barm-?pendel",
    r"\bhandgelenk", r"\bfingerstreck",
    r"\bcat-?cow",
    r"\bhip\s*flexor", r"\bhip\s*car",
    r"\bplank", r"\bhollow", r"\bside\s*plank",
    r"\bdead\s*hang",
    r"\bfarmer", r"\bbottom-?up", r"\bbottoms-?up",
    r"\btowel\s*(pinch|wrap)", r"\bgripmaster",
    r"\bwand-?slide", r"\bwall\s*slide",
    r"\bscapula",
    # Rotator-cuff internal-rotation band work is a low-load endurance/
    # fatigue protocol (high reps by design, e.g. a physio-prescribed 3x25
    # to fatigue the internal rotators) — not a hypertrophy lift. External
    # rotation stays in the override cap list (typically prescribed ≤15).
    r"\binnenrotat", r"\binternal\s*rotat",
    r"\bbalance\s*board",
    r"\beinbeinstand", r"\bsingle.?leg\s*stand",
    r"\bdehnung", r"\bstretch",
    r"\bfoam\s*roll",
    r"\bface\s*pull",  # special case: R001 additionally checks reps for these
]

# For Face Pulls + similar hypertrophy/stability exercises: check >15 reps despite whitelist match
HYPERTROPHY_REPS_CAP_OVERRIDES = [
    r"\bface\s*pull",
    r"\by-?raise", r"\bw-?raise", r"\bt-?raise",
    r"\baußenrotat", r"\bexternal\s*rotat",
    r"\bcurl\b", r"\bbizep", r"\btrizep",
    r"\bfly\b", r"\bbutterfly",
    r"\brear\s*delt",
    r"\b(latzug|lat-?pulldown|lat\s*pull-?down)",
    r"\brow\b", r"\brudern",
    r"\bsquat\b", r"\bkniebeug",
    r"\brdl\b", r"\bromanian\s*deadlift",
    r"\bhip\s*thrust", r"\bglute\s*bridge",
    r"\bstep-?up",
    r"\boverhead\s*press", r"\bschulterpress",
    r"\bbench\s*press", r"\bbankdrück",
    r"\bdeadlift",
    r"\bpull-?up", r"\bklimmzug",
    r"\bdip\b",
    r"\bpush-?up", r"\bliegestütz",
]

# Shoulder lock: exercises blocked when shoulder restriction is active (per athlete_static.md + injury_locks.json)
SHOULDER_LOCK_PATTERNS = [
    r"\bpull-?up", r"\bklimmzug",
    r"\brope\s*climb", r"\bseilklettern",
    r"\bbar\s*traverse",
    r"\bcampus\s*board",
    r"\bmuscle-?up",
    r"\bdead\s*hang",
    # Bare "hang"/"hanging" (e.g. "Bar Hang 30s", "Hanging Leg Raise") — but
    # NOT hang-position lift variants ("hang power clean", "hang snatch"),
    # which start from a hang position and are no bar hangs. "overhang" is
    # excluded by the leading \b.
    r"\bhang(?:ing)?\b(?!\s*(?:power\s+)?(?:clean|snatch))",
]

# Heavy overhead push — barbell overhead is heavy by construction; named
# overhead-press variants count as heavy from HEAVY_OVERHEAD_MIN_KG
# (exception: light KB OHP at rehab loads, e.g. 4 kg). The weight-bound
# pattern follows the canonical specialist inline format
# `Name: SxR Wkg | RPE` — the load may sit anywhere after the exercise
# name on the line (but not past a `|` separator or a line break).
HEAVY_OVERHEAD_BARBELL_RE = re.compile(
    r"\b(?:barbell|langhantel)\s*overhead", re.IGNORECASE
)
HEAVY_OVERHEAD_WEIGHTED_RE = re.compile(
    r"\b(?:overhead\s*press|schulterpress\w*|military\s*press)\b"
    r"[^|\n]*?\b(\d{1,3}(?:[.,]\d+)?)\s*kg\b",
    re.IGNORECASE,
)
HEAVY_OVERHEAD_MIN_KG = 10.0


def _is_heavy_overhead(line: str) -> bool:
    """True when the line prescribes a heavy overhead push (R002)."""
    if HEAVY_OVERHEAD_BARBELL_RE.search(line):
        return True
    m = HEAVY_OVERHEAD_WEIGHTED_RE.search(line)
    if m:
        return float(m.group(1).replace(",", ".")) >= HEAVY_OVERHEAD_MIN_KG
    return False


# Dead-hang exception (R002): holds of 2-5 s are rehab-tier and allowed.
_DEAD_HANG_RE = re.compile(r"\bdead\s*hang\b", re.IGNORECASE)
_HOLD_SECONDS_RE = re.compile(r"(\d+(?:[.,]\d+)?)\s*s(?:ec|ek)?\b", re.IGNORECASE)


def _dead_hang_allowed(line: str) -> bool:
    """True when the line is a dead hang whose hold times are all 2-5 s.

    The seconds are parsed numerically — substring matches like the `5s`
    inside `15s`/`45s` must NOT pass as allowed holds.
    """
    m = _DEAD_HANG_RE.search(line)
    if not m:
        return False
    secs = [
        float(x.replace(",", "."))
        for x in _HOLD_SECONDS_RE.findall(line[m.end():])
    ]
    return bool(secs) and all(2 <= s <= 5 for s in secs)

# Hard glute exercises (for DOMS check)
HARD_GLUTE_PATTERNS = [
    r"\brdl\b.*\d+\s*kg",
    r"\bromanian\s*deadlift",
    r"\bhip\s*thrust",
    r"\bdeadlift\s*\d+\s*kg",
    r"\bsquat\s*\d{2,}\s*kg",
]

# Plyo-Patterns
PLYO_PATTERNS = [
    r"\bpogo[-\s]?(hop|jump)",
    r"\bbox\s*jump",
    r"\bdrop\s*jump",
    r"\bsprung",
    r"\blateral\s*bound",
    r"\bdepth\s*jump",
]

# Exercise line: must contain quantity (otherwise prose text)
_QUANT_LINE = re.compile(r"\d+\s*[x×]\s*\d+|\d+\s*(?:s|sec|sek|min|m\b)", flags=re.IGNORECASE)

# Extract reps from an exercise line: "3×17" or "3x17" → (sets=3, reps=17)
# The unit lookahead sits behind `(?!\d)` and an optional range tail, so a
# timed range ("3–5×20–40 s") or a long number ("3×160s") is not cut back to a
# shorter number that happens to lack the unit.
_SETS_REPS = re.compile(
    r"\b(\d+)\s*[x×]\s*(\d+)(?!\d)"
    r"(?!(?:\s*[–-]\s*\d+)?\s*(?:s|sec|sek|min|m\b|kg))"
)


def _exercise_lines(description: str) -> list[str]:
    """Return strip()ed lines that look like exercise instructions."""
    if not description:
        return []
    out = []
    for line in description.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        if not _QUANT_LINE.search(stripped):
            continue
        # Filter section headers like "WARM-UP (5 min)"
        if re.match(r"^(WARM-?UP|HAUPTTEIL|HAUPT-TEIL|COOL-?DOWN|AKTIVIERUNG|BLOCK\b|FINISHER\b|MAIN\b)", stripped, flags=re.IGNORECASE):
            continue
        out.append(stripped)
    return out


def _matches_any(line: str, patterns: list[str]) -> bool:
    return any(re.search(p, line, flags=re.IGNORECASE) for p in patterns)


def _workout_name(w: dict) -> str:
    return w.get("name") or "(unnamed)"


def _description(w: dict) -> str:
    return (w.get("description") or w.get("intervals_icu") or "").strip()


# intervals_icu step helpers (shared by R012 and R031).
_LAP_PRESS_RE = re.compile(r"\bpress\s+lap\b", re.IGNORECASE)


# ─────────────────────────── Rules ───────────────────────────

def check_reps_ceiling(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R001 — Reps ceiling 15 on strength exercises.

    **What the cap is and is not.** It is a proxy for the *character* of the
    set: past ~15 reps a strength exercise shifts toward strength endurance,
    the per-set connective-tissue and forearm volume rises, and the session
    stops being the stimulus it was prescribed as. It is **not** a
    hypertrophy boundary — hypertrophy is largely rep-range independent as
    long as sets are taken close to failure, so "leaves the hypertrophy zone"
    was the wrong justification for a cap that is otherwise sensible.

    Exception: whitelist (iso-holds, mobility, plyo-hops). Override: HYPERTROPHY_REPS_CAP_OVERRIDES
    lists explicit hypertrophy exercises that are checked for >15 reps DESPITE whitelist match
    (e.g. Face Pulls).

    Sport-science anchor: `framework/research/hypertrophy-rep-ranges.md`
    """
    findings = []
    for w in workouts:
        name = _workout_name(w)
        for line in _exercise_lines(_description(w)):
            for m in _SETS_REPS.finditer(line):
                reps = int(m.group(2))
                if reps <= 15:
                    continue
                is_override = _matches_any(line, HYPERTROPHY_REPS_CAP_OVERRIDES)
                is_whitelisted = _matches_any(line, HIGH_REP_WHITELIST)
                if is_whitelisted and not is_override:
                    continue
                findings.append(Finding(
                    rule_id="R001",
                    severity=SEVERITY_WARNING,
                    workout=name,
                    message=f"Reps {reps} > 15 — shifts the set toward strength endurance and raises tendon volume. Line: «{line[:80]}»",
                    suggestion="Reduce reps to 12-15 and increase load (heavier band/weight) or add tempo stimulus (3-4s eccentric + hold).",
                ))
    return findings


def check_injury_locks(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R002 — Injury locks: block exercise classes for every configured lock zone.

    `config/injury_locks.json` holds one entry per body zone. Per zone:
    - `activation_keywords`: case-insensitive substrings matched against
      `athlete_static.md`; if ANY matches, the lock is active (a zone without
      keywords never activates). A legacy `zone: [keywords]` list is accepted.
    - `block_patterns`: regexes of blocked exercise lines. Zone `shoulder`
      falls back to the built-in `SHOULDER_LOCK_PATTERNS` when it has none.
    - `allow_patterns`: regexes that exempt a cleared exercise at any dosage
      (e.g. a physio-cleared passive Dead Hang). Empty by default, so a fresh
      user starts fully locked.

    An ACTIVE zone with neither configured nor built-in block patterns cannot
    be enforced; that yields a WARNING instead of silence.

    Shoulder-specific extras (built-in, zone `shoulder` only):
    - Dead Hang with hold times of 2-5 s is allowed as a rehab-tier
      decompression hold even without an allow_pattern; longer holds stay
      blocked unless an allow_pattern clears them.
    - Hang-position lift variants (hang power clean, hang snatch) are not bar
      hangs. Scapular Pullups (no elbow flexion) are rehab-tier, not a
      prohibited pull-up.
    - Heavy overhead press (barbell overhead, or named press >= 10 kg) is an
      ERROR while the shoulder lock is active.
    Hard stop (ERROR) on clear injury violations.
    """
    findings: list[Finding] = []
    static_lower = ctx.athlete_static.lower()
    for zone, keywords in ctx.injury_locks.items():
        if not keywords:
            continue
        if not any(kw.lower() in static_lower for kw in keywords):
            continue
        is_shoulder = zone == "shoulder"
        block_patterns = ctx.injury_lock_blocks.get(zone) or (
            SHOULDER_LOCK_PATTERNS if is_shoulder else []
        )
        if not block_patterns:
            findings.append(Finding(
                rule_id="R002",
                severity=SEVERITY_WARNING,
                workout="(all)",
                message=(
                    f"Injury lock zone '{zone}' is active but has no block_patterns "
                    "— not enforced"
                ),
                suggestion=(
                    f"Add 'block_patterns' (regex list) to zone '{zone}' in "
                    "config/injury_locks.json."
                ),
            ))
            continue
        allows = ctx.injury_lock_allows.get(zone, [])
        label = "Shoulder" if is_shoulder else f"Injury ({zone})"
        for w in workouts:
            name = _workout_name(w)
            for line in _exercise_lines(_description(w)):
                if _matches_any(line, block_patterns):
                    # Config-driven clearance (allow_patterns), e.g. a passive
                    # Dead Hang that is physio-cleared at any hold time. Other
                    # blocked patterns stay blocked unless separately allowed.
                    if allows and _matches_any(line, allows):
                        continue
                    if is_shoulder:
                        if _dead_hang_allowed(line):
                            continue
                        if re.search(r"\b(scapular?|skapula(r|re|ren)?)\s*pull[-\s]?ups?", line, flags=re.IGNORECASE):
                            continue
                    findings.append(Finding(
                        rule_id="R002",
                        severity=SEVERITY_ERROR,
                        workout=name,
                        message=f"{label} lock violated — blocked exercise: «{line[:80]}»",
                        suggestion=(
                            "Replace with allowed variant (TRX Row instead of Pull-up, Face Pull instead of Hang, etc.) or remove."
                            if is_shoulder
                            else "Replace with an exercise outside the locked class or remove."
                        ),
                    ))
                if is_shoulder and _is_heavy_overhead(line):
                    findings.append(Finding(
                        rule_id="R002",
                        severity=SEVERITY_ERROR,
                        workout=name,
                        message=f"Heavy overhead press despite shoulder restriction: «{line[:80]}»",
                        suggestion="Reduce load to rehab level (KB OHP 4kg = OK) or remove exercise.",
                    ))
    return findings


# Backward-compatible alias (pre-generalisation name).
check_injury_locks_shoulder = check_injury_locks


def check_surface_required(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R003 — Run/Ride must have a surface field (shoe advisor depends on it).

    Valid values are the canonical tokens from `app.utils.surface`
    (`asphalt | forest-path | trail | track | treadmill`); legacy spellings
    (e.g. `forstweg`) stay accepted as read-aliases.
    """
    from app.utils.surface import CANONICAL_SURFACES, normalize_surface

    findings = []
    for w in workouts:
        if w.get("type") not in ("Run", "Ride"):
            continue
        if w.get("indoor"):
            continue  # indoor = treadmill/turbo, no surface needed
        surface = w.get("surface")
        if not surface:
            findings.append(Finding(
                rule_id="R003",
                severity=SEVERITY_ERROR,
                workout=_workout_name(w),
                message="Run/Ride missing surface field — shoe advisor cannot reliably recommend.",
                suggestion=f"Set surface: one of {sorted(CANONICAL_SURFACES)}",
            ))
        elif normalize_surface(surface) is None:
            findings.append(Finding(
                rule_id="R003",
                severity=SEVERITY_WARNING,
                workout=_workout_name(w),
                message=f"surface='{surface}' not in standard set — shoe advisor uses heuristic.",
                suggestion=f"Standardize: {sorted(CANONICAL_SURFACES)}",
            ))
    return findings


def check_glute_doms(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R004 — Active glute DOMS note in the last 3 days + hard glute exercises today.

    Sport-science anchor: `framework/research/doms-peak-timing.md`
    """
    findings = []
    cutoff = (datetime.fromisoformat(ctx.target_date) - timedelta(days=3)).date()
    has_active_doms = False
    for note in ctx.recent_notes:
        note_date = note.get("start_date_local", "")[:10]
        try:
            nd = datetime.fromisoformat(note_date).date()
        except Exception:
            continue
        if nd < cutoff:
            continue
        desc = (note.get("description") or "").lower()
        if "glute" in desc and ("doms" in desc or "schmerz" in desc or "angeschlagen" in desc or "spürbar" in desc):
            # Only "still active" if not explicitly resolved
            if "aufgehoben" in desc or "weg" in desc or "deutlich besser" in desc:
                continue
            has_active_doms = True
            break
    if not has_active_doms:
        return findings
    for w in workouts:
        for line in _exercise_lines(_description(w)):
            if _matches_any(line, HARD_GLUTE_PATTERNS):
                findings.append(Finding(
                    rule_id="R004",
                    severity=SEVERITY_WARNING,
                    workout=_workout_name(w),
                    message=f"Hard glute exercise despite active DOMS note (≤3d): «{line[:80]}»",
                    suggestion="Significantly reduce load or remove exercise until glute is symptom-free.",
                ))
    return findings


def check_achilles_plyo_surface(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R005 — Achilles Phase 3 + hard plyo + asphalt/track → suggest softer surface.

    Sport-science anchor: `framework/research/achilles-rehab-phases.md`,
                          `framework/research/plyometrics-frequency-recovery.md`,
                          `framework/research/plyometric-exercise-catalog-and-progression.md`
                          (§7: which plyo exercises stay available under a
                          tendon freeze — concentric slow-SSC — vs. contraindicated)
    """
    findings = []
    if "Phase 3" not in ctx.athlete_static:
        return findings
    has_plyo = False
    plyo_workout = None
    for w in workouts:
        for line in _exercise_lines(_description(w)):
            if _matches_any(line, PLYO_PATTERNS):
                has_plyo = True
                plyo_workout = _workout_name(w)
                break
        if has_plyo:
            break
    if not has_plyo:
        return findings
    for w in workouts:
        if w.get("type") not in ("Run",):
            continue
        surface = (w.get("surface") or "").lower()
        if surface in ("asphalt", "track"):
            findings.append(Finding(
                rule_id="R005",
                severity=SEVERITY_INFO,
                workout=_workout_name(w),
                message=f"Plyo block ({plyo_workout}) + hard surface ({surface}) on the same day during Achilles Phase 3.",
                suggestion="Prefer forest path/trail if possible, or move plyo to a different day.",
            ))
    return findings


def check_lthr_settings_drift(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R006 — Sport-settings LTHR must match athlete_status.md.

    Historical finding: intervals.icu Run-LTHR diverged from status.md → %lthr steps wrong.
    """
    findings = []
    # Extract expected LTHR from athlete_status.md (supports both German "aktuell" and English "current")
    m = re.search(r"LTHR\s*(?:aktuell|current)[:\*\s]*?(\d{2,3})\s*bpm", ctx.athlete_status)
    if not m:
        return findings
    expected_lthr = int(m.group(1))
    for s in ctx.sport_settings:
        types = s.get("types") or []
        if "Run" not in types:
            continue
        actual_lthr = s.get("lthr")
        if actual_lthr and actual_lthr != expected_lthr:
            findings.append(Finding(
                rule_id="R006",
                severity=SEVERITY_ERROR,
                workout="(global)",
                message=f"intervals.icu Run-LTHR ({actual_lthr}) ≠ athlete_status.md LTHR ({expected_lthr}) — %lthr steps + load calculation wrong.",
                suggestion=f"PUT /api/v1/athlete/{settings.intervals_icu_athlete_id or '<athlete-id>'}/sport-settings/{s.get('id')} with lthr={expected_lthr}",
            ))
    return findings


def check_pillar_rotation(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R007 — Ninja pillar rotation: Pull+Push on the same day = WARNING (pillar double).

    A single session tagged ``upperbody`` combines pull and push on purpose
    (~2:1 pull:push, ``agents/specialist-ninja.md``) and is exempt. Pull in
    one session and push in another still warns, upperbody tag or not.
    """
    pull_re = [r"\bpull-säule", r"\bpull\s*block", r"\btrx row", r"\bface\s*pull", r"\brudern\b"]
    # Push indicators (excluding rehab OHP)
    push_re = [r"\bpush-?up", r"\bdip\b", r"\bbench\s*press", r"\bpush-säule", r"\bpush\s*block"]
    pulls: list[tuple[int, dict]] = []
    pushes: list[tuple[int, dict]] = []
    for i, w in enumerate(workouts):
        if "ninja" not in (w.get("tags") or []):
            continue
        desc = _description(w).lower()
        if any(re.search(p, desc, flags=re.IGNORECASE) for p in pull_re):
            pulls.append((i, w))
        if any(re.search(p, desc, flags=re.IGNORECASE) for p in push_re):
            pushes.append((i, w))
    for i, pw in pulls:
        for j, qw in pushes:
            if i == j and "upperbody" in [str(t).lower() for t in (pw.get("tags") or [])]:
                continue
            return [Finding(
                rule_id="R007",
                severity=SEVERITY_WARNING,
                workout=f"{_workout_name(pw)} + {_workout_name(qw)}",
                message="Pull and Push pillar on the same day — pillar rotation violated.",
                suggestion=(
                    "Move one pillar to a different day (pillar history in "
                    "planningConstraints), or combine both in one session tagged "
                    "upperbody when the day asks for it."
                ),
            )]
    return []


def check_intervals_lthr_format(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R008 — When a workout uses %lthr steps, verify values match the athlete's LTHR.

    Example: with LTHR 166, '93-99% lthr' = 154-164 bpm. If the coach writes '90-95% lthr'
    but expects Z4 stimulus (154-166), that is inconsistent.
    """
    findings = []
    m = re.search(r"LTHR\s*(?:aktuell|current)[:\*\s]*?(\d{2,3})\s*bpm", ctx.athlete_status)
    if not m:
        return findings
    lthr = int(m.group(1))
    z4_lower = lthr * 0.93  # ~ untere Z4
    z4_upper = lthr  # = LTHR = obere Z4
    for w in workouts:
        intervals = w.get("intervals_icu") or ""
        for match in re.finditer(r"(\d+)-(\d+)\s*%\s*lthr", intervals, flags=re.IGNORECASE):
            lo_pct = int(match.group(1))
            hi_pct = int(match.group(2))
            lo_bpm = lthr * lo_pct / 100
            hi_bpm = lthr * hi_pct / 100
            # Expected Z4: cap should be <= LTHR, lower bound >= 0.93*LTHR
            if hi_bpm > lthr + 0.5:
                findings.append(Finding(
                    rule_id="R008",
                    severity=SEVERITY_WARNING,
                    workout=_workout_name(w),
                    message=f"%lthr cap ({hi_pct}%={hi_bpm:.0f}bpm) > LTHR ({lthr}bpm) — above threshold, risky for build-up.",
                    suggestion="Cap at 99-100% lthr (Z4 threshold stimulus, not VO2max).",
                ))
            if lo_bpm < lthr * 0.85:
                findings.append(Finding(
                    rule_id="R008",
                    severity=SEVERITY_INFO,
                    workout=_workout_name(w),
                    message=f"%lthr range starts at {lo_pct}% ({lo_bpm:.0f}bpm) — below Z3, imprecise for Z4 stimulus.",
                    suggestion="Set lower range >= 92% LTHR for a clean Z4 stimulus range.",
                ))
    return findings


def check_hr_range_consistency(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R009 — HR range consistency between description and intervals_icu code.

    When the description names a BPM range (e.g. 'HR 120-130' or '120-130 bpm'),
    the intervals_icu code must set that BPM range explicitly — not use 'Z<n> HR'.
    'Z<n> HR' pushes the full zone on Garmin sync, which for cross-zone ranges
    (e.g. Z1-upper + Z2-lower = 120-130) or partial-zone ranges leads to the wrong
    target. The athlete sees the sync code on the watch, not the description.

    Historical bug: description 'HR 120-130', intervals_icu '50m Z1 HR' →
    athlete gets Z1 range (1-125) instead of 120-130 on the watch.
    """
    findings = []
    bpm_pattern = re.compile(
        r"\bHR\s*(\d{2,3})[-–](\d{2,3})\b|\b(\d{2,3})[-–](\d{2,3})\s*bpm\b",
        flags=re.IGNORECASE,
    )
    zone_only_pattern = re.compile(r"\bZ\d+\s*HR\b", flags=re.IGNORECASE)
    for w in workouts:
        if (w.get("type") or "").lower() not in ("run", "ride"):
            continue
        desc = _description(w)
        intervals = w.get("intervals_icu") or ""
        if not intervals:
            continue
        # Does description have a BPM range NOT also present in intervals_icu code?
        desc_bpm_matches = list(bpm_pattern.finditer(desc))
        if not desc_bpm_matches:
            continue
        intervals_bpm_matches = list(bpm_pattern.finditer(intervals))
        zone_only_matches = list(zone_only_pattern.finditer(intervals))
        # If intervals_icu contains "Z<n> HR" AND no explicit BPM range
        if zone_only_matches and not intervals_bpm_matches:
            # Extract range from description for the hint text
            for m in desc_bpm_matches:
                lo = m.group(1) or m.group(3)
                hi = m.group(2) or m.group(4)
                findings.append(Finding(
                    rule_id="R009",
                    severity=SEVERITY_WARNING,
                    workout=_workout_name(w),
                    message=(
                        f"Description names HR range {lo}-{hi}, but intervals_icu code "
                        f"uses '{zone_only_matches[0].group(0)}'. Athlete sees the full "
                        f"zone on the watch, not the specific BPM range."
                    ),
                    suggestion=(
                        f"Replace '{zone_only_matches[0].group(0)}' in "
                        f"intervals_icu code with the explicit range in "
                        f"allowed grammar: convert {lo}-{hi} bpm to %LTHR "
                        f"and write 'XXm YY-ZZ% LTHR' (YY/ZZ = bound ÷ LTHR "
                        f"× 100). Arbitrary BPM suffixes are silently "
                        f"dropped by intervals.icu (see R012)."
                    ),
                ))
                break  # ein Treffer pro Workout reicht
    return findings


def check_run_hr_zone_target(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R020 — Run HR targets must use `% LTHR`, not `Zn HR`.

    A `Z<n> HR` step is resolved by the athlete's device against ITS OWN
    HR-zone config (frequently a %HRmax model), NOT the intervals.icu
    LTHR-based zones. When the two diverge, the on-watch target and the
    audible alarm are wrong — the classic case: device Z2 = 60-70 % HRmax
    sits well below the LTHR-based Z2, so an easy/recovery run runs "in
    zone" on the watch (no alarm) while intervals.icu calls it Z1. `% LTHR`
    resolves to explicit bpm the device follows verbatim, independent of its
    zone config. WARNING (a given athlete's device zones may happen to
    match); applies to every run type incl. easy/recovery — the regression
    pattern is easy runs falling back to `Zn HR` while quality uses `% LTHR`.
    """
    findings = []
    zone_only_pattern = re.compile(r"\bZ\d+\s*HR\b", flags=re.IGNORECASE)
    for w in workouts:
        if (w.get("type") or "").lower() != "run":
            continue
        intervals = w.get("intervals_icu") or ""
        matches = zone_only_pattern.findall(intervals)
        if not matches:
            continue
        findings.append(Finding(
            rule_id="R020",
            severity=SEVERITY_WARNING,
            workout=_workout_name(w),
            message=(
                f"Run HR step uses '{matches[0].strip()}' — the watch resolves the "
                f"zone against its own device HR-zone config (often %HRmax), not the "
                f"intervals.icu LTHR zones. If they diverge, the on-watch target and "
                f"alarm are wrong (e.g. an easy run never alarms)."
            ),
            suggestion=(
                "Emit the HR target as '% LTHR' so intervals.icu resolves it to "
                "explicit bpm the device follows verbatim: 'XXm YY-ZZ% LTHR' "
                "(YY/ZZ = corridor bound / LTHR * 100). Applies to every run type "
                "incl. easy/recovery."
            ),
        ))
    return findings


def check_easy_hr_ceiling(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R010 — Easy/Recovery run must not let the HR ceiling creep upward.

    **Two ceilings, because they are two intensity classes.** An EASY run is
    capped at the Z2 upper bound; a RECOVERY run is capped at the Z1 upper
    bound. Recovery is not a slow easy run — the framework defines it as its
    own class whose target is upper Z1, *below* the Z2 floor, and the
    coach-analyst treats "HR drifted into Z2/Z3 on a recovery run" as the
    cardinal finding. Validating both classes against the same Z2 ceiling
    made that exact error invisible to the mechanical check: a recovery run
    prescribed at the full Z2 bound passed without a word.

    Both bounds are read from the zone table in athlete_status.md. Where the
    table yields no Z1 bound the recovery ceiling falls back to the Z2 one —
    the previous behaviour, so an athlete without a parseable zone line is
    not suddenly flagged.

    Detected ceiling notations:
    - explicit BPM ranges: `120-145 bpm` and `HR 120-145` (no `bpm` literal)
    - %LTHR / %HR ranges: `84-90% LTHR` — the upper bound is converted via
      the LTHR from athlete_status.md; when no LTHR is available, a WARNING
      surfaces instead of silently skipping the check
    - zone targets in intervals_icu steps: `Z3 HR` (or higher, or a
      cross-zone range ending Z3+) on an easy/recovery run → direct ERROR

    Historical bug: recovery run with HR 110-145 — 145 was mid-Z3
    (Z2 upper bound 139). Athlete corrected it manually; validator had
    no rule for it.

    Sport-science anchor: `framework/research/polarized-training-seiler.md`
    """
    findings = []
    # Extract Z2 upper bound from athlete_status.md — format:
    # "Z1 1–125 | Z2 126–139 | Z3 140–153 | ..."
    m = re.search(
        r"Z1[^|]*?(\d{2,3})\s*\|\s*Z2[^|]*?\d{2,3}\s*[-–—]\s*(\d{2,3})",
        ctx.athlete_status,
    )
    if not m:
        return findings
    z1_upper = int(m.group(1))
    z2_upper = int(m.group(2))
    lthr_match = re.search(
        r"LTHR\s*(?:aktuell|current)[:\*\s]*?(\d{2,3})\s*bpm", ctx.athlete_status
    )
    lthr = int(lthr_match.group(1)) if lthr_match else None

    bpm_range_pattern = re.compile(
        r"\b(\d{2,3})\s*[-–—]\s*(\d{2,3})\s*bpm\b"
        r"|\bHR\s*(\d{2,3})\s*[-–—]\s*(\d{2,3})\b",
        flags=re.IGNORECASE,
    )
    pct_range_pattern = re.compile(
        r"\b(\d{2,3})\s*[-–—]\s*(\d{2,3})\s*%\s*(?:LTHR|HR)\b",
        flags=re.IGNORECASE,
    )
    zone_hr_pattern = re.compile(
        r"\bZ(\d)(?:\s*[-–]\s*Z?(\d))?\s*HR\b", flags=re.IGNORECASE
    )

    for w in workouts:
        if (w.get("type") or "").lower() != "run":
            continue
        wt = (w.get("workout_type") or "").upper()
        if wt not in ("EASY", "RECOVERY"):
            continue
        # Recovery has its own, lower ceiling (upper Z1). See docstring.
        ceiling = z1_upper if wt == "RECOVERY" else z2_upper
        ceiling_label = "Z1 upper bound" if wt == "RECOVERY" else "Z2 upper bound"
        # Search both intervals_icu code and description; at most one
        # finding per source (first violating notation wins). Use the raw
        # description field here — _description() falls back to
        # intervals_icu when description is empty, which would re-scan the
        # same text and double-count a single ceiling violation.
        sources = [
            ("intervals_icu", w.get("intervals_icu") or ""),
            ("description", (w.get("description") or "").strip()),
        ]
        for source_name, text in sources:
            finding: Finding | None = None
            # (a) explicit BPM ceilings — `120-145 bpm` or `HR 120-145`
            for match in bpm_range_pattern.finditer(text):
                hi = int(match.group(2) or match.group(4))
                if hi > ceiling:
                    finding = Finding(
                        rule_id="R010",
                        severity=SEVERITY_ERROR,
                        workout=_workout_name(w),
                        message=(
                            f"{wt} run has HR ceiling {hi} bpm in {source_name} — "
                            f"exceeds {ceiling_label} ({ceiling} bpm) "
                            f"and creeps into Z3 (tempo). Easy/recovery workouts must "
                            f"never push into Z3+."
                        ),
                        suggestion=(
                            f"Set HR ceiling to max {ceiling} bpm — "
                            f"for recovery character prefer 5-10 bpm buffer below."
                        ),
                    )
                    break
            # (b) %LTHR / %HR ranges — convert the upper bound via LTHR
            if finding is None:
                for match in pct_range_pattern.finditer(text):
                    hi_pct = int(match.group(2))
                    if lthr is None:
                        finding = Finding(
                            rule_id="R010",
                            severity=SEVERITY_WARNING,
                            workout=_workout_name(w),
                            message=(
                                f"{wt} run uses %LTHR/%HR range "
                                f"'{match.group(0)}' in {source_name}, but no "
                                f"LTHR was found in athlete_status.md — cannot "
                                f"verify the ceiling against the {ceiling_label} "
                                f"({ceiling} bpm)."
                            ),
                            suggestion=(
                                "Add 'LTHR current: NNN bpm' to athlete_status.md "
                                "so easy-run ceilings in %LTHR can be verified."
                            ),
                        )
                        break
                    hi_bpm = lthr * hi_pct / 100
                    if hi_bpm > ceiling:
                        finding = Finding(
                            rule_id="R010",
                            severity=SEVERITY_ERROR,
                            workout=_workout_name(w),
                            message=(
                                f"{wt} run has HR ceiling {hi_pct}% LTHR "
                                f"≈ {hi_bpm:.0f} bpm in {source_name} — "
                                f"exceeds {ceiling_label} ({ceiling} bpm) "
                                f"and creeps into Z3 (tempo). Easy/recovery "
                                f"workouts must never push into Z3+."
                            ),
                            suggestion=(
                                f"Cap the range at {ceiling / lthr * 100:.0f}% LTHR "
                                f"(= {ceiling_label} {ceiling} bpm) — for recovery "
                                f"character prefer a buffer below."
                            ),
                        )
                        break
            # (c) zone targets Z3+ on intervals_icu steps → direct ERROR
            # (intervals_icu only — description prose may legitimately say
            # "stay below Z3 HR")
            if finding is None and source_name == "intervals_icu":
                # A `Z2 HR` step is correct on an easy run and wrong on a
                # recovery one, where the target is upper Z1 — so the zone
                # a step may reach follows the class, like the bpm ceiling.
                max_allowed_zone = 1 if wt == "RECOVERY" else 2
                for match in zone_hr_pattern.finditer(text):
                    zmax = max(int(g) for g in match.groups() if g)
                    if zmax > max_allowed_zone:
                        finding = Finding(
                            rule_id="R010",
                            severity=SEVERITY_ERROR,
                            workout=_workout_name(w),
                            message=(
                                f"{wt} run step targets '{match.group(0)}' in "
                                f"intervals_icu — above Z{max_allowed_zone}, "
                                f"which is the ceiling for this class "
                                f"(recovery targets upper Z1, easy Z2). "
                                f"Neither may push into tempo/threshold."
                            ),
                            suggestion=(
                                f"Use a zone target of at most "
                                f"Z{max_allowed_zone} HR (or a %LTHR range whose "
                                f"ceiling stays at or below the {ceiling_label}, "
                                f"{ceiling} bpm) on {wt.lower()} steps."
                            ),
                        )
                        break
            if finding is not None:
                findings.append(finding)
    return findings


def check_intervals_duration_sanity(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R011 — intervals_icu computed total must match duration_min.

    Historical bug: `Strides 4x 100m` in intervals_icu was interpreted by
    intervals.icu as 4 × 100 minutes (instead of 4 × 100m distance),
    resulting moving_time 9450s (157 min) for a workout planned as 65 min.

    This rule parses intervals_icu with the same heuristic (loop header `Nx`,
    step lines with Xm/Xs) and compares with workout.duration_min. Deviation
    >50% → ERROR (certainly a format bug), >25% → WARNING (probably press-lap
    or unparseable steps, but worth reviewing).

    The linter already blocks `distance instead of time` format
    (e.g. `100m`), but R011 also catches other parser discrepancies.
    """
    from app.utils.intervals_icu_linter import compute_intervals_total_seconds

    findings = []
    for w in workouts:
        icu = w.get("intervals_icu") or ""
        if not icu.strip():
            continue
        duration_min = w.get("duration_min")
        if not duration_min or duration_min <= 0:
            continue
        planned_s = int(duration_min) * 60
        computed_s = compute_intervals_total_seconds(icu)
        if computed_s == 0:
            # No parseable durations — can't compare. Skip silently.
            continue
        # press-lap steps have no duration → low computed_s is OK,
        # only upward deviation (>50%) is certainly a bug.
        ratio = computed_s / planned_s
        if ratio > 1.5:
            findings.append(Finding(
                rule_id="R011",
                severity=SEVERITY_ERROR,
                workout=_workout_name(w),
                message=(
                    f"intervals_icu computed total {computed_s}s ({computed_s//60} min) "
                    f"is >{(ratio-1)*100:.0f}% above planned duration_min {duration_min} min. "
                    f"Likely a format bug (e.g. `100m` parsed as minutes instead of distance, or "
                    f"wrong loop multiplier)."
                ),
                suggestion=(
                    "Check intervals_icu steps: write strides as `- Xs` (seconds), "
                    "no distance notation (`100m`, `200m`) — intervals.icu interprets "
                    "`m` as minutes. Distance only in description prose, not in "
                    "intervals_icu code."
                ),
            ))
        elif ratio > 1.25:
            findings.append(Finding(
                rule_id="R011",
                severity=SEVERITY_WARNING,
                workout=_workout_name(w),
                message=(
                    f"intervals_icu computed total {computed_s}s ({computed_s//60} min) "
                    f"deviates +{(ratio-1)*100:.0f}% from duration_min {duration_min} min — "
                    f"review recommended."
                ),
                suggestion="Check steps and loop multiplier.",
            ))
    return findings


def check_intervals_step_targets(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R012 — intervals_icu steps must each carry a valid target.

    Two incident classes this rule prevents:

    (A) **Silent drop on arbitrary BPM ranges (all types, ERROR).**
        intervals.icu does not support `XX-YYbpm` syntax — the step is
        created but the target suffix is ignored, leaving the step without
        an HR anchor in `workout_doc`. Athlete gets no HR display on the
        watch. → Allowed HR tokens: `Zn HR`, `Zn-Zm HR`,
        `XX% LTHR`, `XX-YY% LTHR`, `XX% HR`, `XX-YY% HR`.

    (B) **Wahoo 422 for Ride steps without target (Ride only, ERROR).**
        Wahoo plan upload validates more strictly than intervals.icu and fails
        with `"each interval that is not of type 'repeat' must have a valid
        'targets' array"` when a Ride step only carries cadence (`110rpm`) or
        nothing at all. Spin-ups, cool-downs and recovery-pause steps must
        ALWAYS have a power/HR target.

    Run drills (hip-flexor, A-skips, leg swings etc.) are intentionally
    target-free — interpreted as cue steps. Therefore for Run:
    only main-set steps (duration ≥ 3 min) without target → WARNING.

    Both incident classes documented from real usage, details in
    `framework/research/intervals-icu-workout-syntax.md`.
    """
    import re

    # Tokens that count as a "real" target.
    # For Z-zone notation we split Power vs HR/Pace because intervals.icu
    # interprets bare `Zn` as a POWER-zone reference — on Run/VirtualRun
    # there is no power zone, so `Zn` alone is silently dropped and the
    # step ends up without a target. Always require the explicit `HR` or
    # `Pace` suffix on Run steps.
    TARGET_PATTERNS_COMMON = [
        r"\d+(?:-\d+)?w\b",                  # 220w, 200-240w
        r"\d+(?:-\d+)?%\s*(?:ftp|map|mmp|lthr|hr|pace)?\b",  # 75%, 95-105% LTHR
        r"\bZ\d(?:-Z\d)?\s+(?:HR|Pace)\b",   # Z2 HR, Z2-Z3 HR, Z2 Pace — explicit suffix
        r"\d+:\d+/(?:km|100m)\s*Pace",       # 5:00/km Pace
        r"\bramp\s+\d+",                     # ramp 50%-75%
        r"\bfreeride\b",
    ]
    TARGET_PATTERNS_RIDE = TARGET_PATTERNS_COMMON + [
        r"\bZ\d(?:-Z\d)?\b",                 # Z2 (bare) is power zone on bike — valid
    ]
    # Power-bearing targets for a Ride. A Ride step needs at least ONE of
    # these — an HR-only target (`Z1 HR`, `% LTHR`, `% HR`) passes the
    # generic has_target check but Wahoo's smart-trainer plan upload rejects
    # it with the same 422. Bare `%` defaults to %FTP (power); `% LTHR/HR/
    # Pace` are explicitly NOT power.
    POWER_PATTERNS_RIDE = [
        r"\d+(?:-\d+)?w\b",                          # 220w, 200-240w
        r"\d+(?:-\d+)?%\s*(?:ftp|map|mmp)\b",        # 95% FTP, 105% MAP
        r"\d+(?:-\d+)?%(?!\s*(?:ftp|map|mmp|lthr|hr|pace))",  # bare 75% = %FTP power
        r"\bZ\d(?:-Z\d)?\b(?!\s+(?:HR|Pace))",       # bare Zn = power zone
        r"\bramp\s+\d+",
        r"\bfreeride\b",
    ]
    BARE_ZONE_RE = re.compile(r"\bZ\d(?:-Z\d)?\b(?!\s+(?:HR|Pace))", re.IGNORECASE)
    # A bare percent (`90%`, `95%`, `80-90%`) WITHOUT a unit suffix. On a
    # Run/VirtualRun there is no power meter, so intervals.icu reads it as a
    # %FTP POWER target and drops a meaningless watt goal on the watch — the
    # classic stride trap `- Stride 20s 95%`. The explicit forms (`% LTHR`,
    # `% HR`, `% Pace`, `% FTP/MAP/MMP`) are excluded by the negative
    # lookahead, so only the unit-less percent trips this.
    BARE_PCT_RUN_RE = re.compile(
        r"\d+(?:-\d+)?%(?!\s*(?:ftp|map|mmp|lthr|hr|pace))", re.IGNORECASE
    )
    # Arbitrary BPM targets — with literal `bpm` suffix, or as `HR lo-hi`
    # without the literal (both silently dropped by intervals.icu).
    BAD_BPM_RE = re.compile(
        r"\b\d+(?:-\d+)?\s*bpm\b|\bHR\s*\d{2,3}\s*[-–]\s*\d{2,3}\b",
        re.IGNORECASE,
    )
    # Explicit sanity-cap syntax: a single bpm value introduced by a cap word
    # (`HR cap 131 bpm`, `HF-Deckel 131 bpm`, `max 131 bpm`, `<131 bpm`). It is
    # a ceiling cue, not a target — intervals.icu parses and ignores the bpm
    # suffix (Trap A), so it is harmless as long as the step carries a real
    # target. Ranges (`126-135 bpm`) never qualify.
    SANITY_CAP_RE = re.compile(
        r"(?:\b(?:hr|hf)[-\s]?(?:cap|max|decke|deckel|ceiling|limit)\b|\bmax\.?|\bcap\b|[≤<])"
        r"\s*:?\s*(?<![\d-])\d{2,3}\s*bpm\b",
        re.IGNORECASE,
    )
    LAP_PRESS_RE = _LAP_PRESS_RE
    LOOP_HEADER_RE = re.compile(r"\b\d+x\b", re.IGNORECASE)

    findings = []
    for w in workouts:
        icu = w.get("intervals_icu") or ""
        if not icu.strip():
            continue
        wtype = (w.get("type") or "").strip()
        is_ride = wtype in {"Ride", "VirtualRide"}

        for raw_line in icu.split("\n"):
            line = raw_line.strip()
            if not line or not line.startswith("-"):
                continue
            content = line.lstrip("-").strip()

            # A sanity cap is stripped before the BPM check when what is left
            # still carries a real target; otherwise it stays and errors.
            capless = SANITY_CAP_RE.sub("", content)
            if capless != content:
                cap_patterns = TARGET_PATTERNS_RIDE if is_ride else TARGET_PATTERNS_COMMON
                if any(re.search(p, capless, re.IGNORECASE) for p in cap_patterns):
                    content = capless

            # Bad-BPM-Range first — produces silent drop on ALL types
            if BAD_BPM_RE.search(content):
                findings.append(Finding(
                    rule_id="R012",
                    severity=SEVERITY_ERROR,
                    workout=_workout_name(w),
                    message=(
                        f"intervals_icu step `{content[:80]}` uses "
                        f"arbitrary BPM range — intervals.icu silently drops "
                        f"the suffix, step ends up without HR target."
                    ),
                    suggestion=(
                        "Write HR targets as `Zn HR`, `XX-YY% LTHR` or "
                        "`XX-YY% HR`. Example conversion with "
                        "LTHR 166: 126-135 bpm = 76-81% LTHR."
                    ),
                ))
                continue

            # Skip until-lap-press steps (no target needed)
            if LAP_PRESS_RE.search(content):
                continue

            # Skip loop headers without their own duration
            if LOOP_HEADER_RE.search(content) and not re.search(r"\d+[ms]\b", content.lower()):
                continue

            target_patterns = TARGET_PATTERNS_RIDE if is_ride else TARGET_PATTERNS_COMMON
            has_target = any(re.search(p, content, re.IGNORECASE) for p in target_patterns)

            # Run/VirtualRun-specific catch: a bare percent (`90%`, `95%`) is
            # silently parsed by intervals.icu as a %FTP POWER target — junk on
            # a Run (no power meter), lands as a meaningless watt goal on the
            # watch. Classic on strides written as `- Stride 20s 95%`. A stride
            # takes NO target; the effort cue (Mile-/1km race pace) belongs in
            # the workout description. `has_target` is True here (the bare % is
            # matched as a target token), so this catch runs regardless of it.
            if not is_ride and BARE_PCT_RUN_RE.search(content):
                findings.append(Finding(
                    rule_id="R012",
                    severity=SEVERITY_ERROR,
                    workout=_workout_name(w),
                    message=(
                        f"intervals_icu step `{content[:80]}` (Run) carries a "
                        f"bare percent — intervals.icu reads it as %FTP power "
                        f"and drops a junk watt target on the watch. Runs have "
                        f"no power zone."
                    ),
                    suggestion=(
                        "Strides/surges take NO target: write `- Stride 20s` "
                        "and put the effort cue (`Mile-/1km race pace, fast "
                        "feet, no HR chasing`) in the workout description. For a "
                        "sustained effort use `% LTHR` / `Zn HR` / `m:ss/km "
                        "Pace`, never a bare percent."
                    ),
                ))
                continue

            # Run/VirtualRun-specific catch: `Zn` or `Zn-Zm` WITHOUT a `HR`/`Pace`
            # suffix is silently dropped or mis-tagged on Run. The intervals.icu
            # server parser is greedy and tags `Z4` ANYWHERE on the step line as a
            # power-zone target, including inside cue free text after an em-dash.
            # Drift incident pattern: `- Calf raises easy 1m — neuromuskuläre
            # Wake-up vor Z4` landed in workout_doc as
            # `{text: 'Calf raises easy', power: {units: 'power_zone', value: 4}}`
            # — a nonsensical Power-Z4 target on a Run step.
            # → Scan the entire content (em-dash is NOT a parser boundary on the
            # intervals.icu side).
            if not is_ride and BARE_ZONE_RE.search(content) and not has_target:
                dur_s = _step_duration_seconds(content)
                if dur_s >= 60:  # short cue steps (< 1 min) tolerated
                    findings.append(Finding(
                        rule_id="R012",
                        severity=SEVERITY_ERROR,
                        workout=_workout_name(w),
                        message=(
                            f"intervals_icu step `{content[:80]}` (Run) uses "
                            f"bare `Zn` notation — intervals.icu interprets that "
                            f"as a Power zone and silently drops it on Run. "
                            f"Step ends up without HR target on the watch."
                        ),
                        suggestion=(
                            "Append the explicit suffix: `Z2 HR`, `Z1-Z2 HR`, "
                            "`Z4 HR`. Or use `% LTHR` / `% HR` notation. "
                            "Bare `Zn` is valid only on Ride/VirtualRide (Power zone)."
                        ),
                    ))
                    continue

            # Ride-specific: a step whose ONLY target is HR/pace (no power)
            # passes intervals.icu but Wahoo's smart-trainer plan upload
            # rejects it with the same 422 (`valid 'targets' array`) — a Ride
            # step needs a POWER target. Recurrence pattern: warm-up / set-rest
            # / cool-down written as `Z1 HR` on an indoor Ride — validator
            # passed (HR counts as a target), Wahoo 422'd. After a hard
            # interval an HR-Z1 target is physiologically pointless anyway
            # (HR lags the effort by 5-10 min). Details in
            # `framework/research/intervals-icu-workout-syntax.md` Trap B.
            if is_ride and has_target:
                has_power = any(
                    re.search(p, content, re.IGNORECASE) for p in POWER_PATTERNS_RIDE
                )
                if not has_power:
                    findings.append(Finding(
                        rule_id="R012",
                        severity=SEVERITY_ERROR,
                        workout=_workout_name(w),
                        message=(
                            f"intervals_icu step `{content[:80]}` (Ride) carries "
                            f"only an HR/pace target (no watts, no %FTP, no power "
                            f"zone). Wahoo plan upload rejects HR-only targets on a "
                            f"smart-trainer ride with the same 422."
                        ),
                        suggestion=(
                            "Give every Ride step a POWER target. Convert HR steps "
                            "to watts: warm-up/recovery/cool-down → e.g. `9m 150W "
                            "90rpm`, `3m 150W`, `8m 130W`. Cadence/HR may stay as "
                            "secondary, but watts must lead on an indoor ride."
                        ),
                    ))
                    continue

            if has_target:
                continue

            # Step has duration but no target — flag based on workout type
            if is_ride:
                findings.append(Finding(
                    rule_id="R012",
                    severity=SEVERITY_ERROR,
                    workout=_workout_name(w),
                    message=(
                        f"intervals_icu step `{content[:80]}` (Ride) has no "
                        f"target (no watts, no HR zone, no % anchor). "
                        f"Wahoo plan upload will fail with 422."
                    ),
                    suggestion=(
                        "Ride steps ALWAYS need a target (including spin-ups, "
                        "recovery pauses, cool-downs). Examples: spin-up → "
                        "`15s 240W 110rpm`; recovery pause → `60s 150W`; "
                        "cool-down → `6m 130W 85rpm`."
                    ),
                ))
            else:
                # Run/other: drills (< 3 min) without target are OK,
                # longer main-set steps without target → WARNING. A treadmill
                # step dosed by an explicit belt speed (`11.8 km/h`) is
                # deliberately target-less (R031: no watch alarm against the
                # stride-derived treadmill pace) — not a missing anchor.
                dur_s = _step_duration_seconds(content)
                if dur_s >= 180 and not (
                    _R031_BELT_KMH_RE.search(content) and _is_belt_run(w)
                ):
                    findings.append(Finding(
                        rule_id="R012",
                        severity=SEVERITY_WARNING,
                        workout=_workout_name(w),
                        message=(
                            f"intervals_icu step `{content[:80]}` (Run) "
                            f"has {dur_s//60} min duration but no target "
                            f"— likely main-set without HR/pace anchor."
                        ),
                        suggestion=(
                            "Run drills < 3 min without target are OK (cue steps). "
                            "But main-set / longer steps need a target: "
                            "`Z2 HR`, `85-90% LTHR`, or `5:00/km Pace`."
                        ),
                    ))
    return findings


def check_intervals_repeat_block_adjacency(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R013 — Repeat block header (`Nx`) and its `-` items must be adjacent.

    intervals.icu's server parser only recognises a repeat block when the
    header (`Strides 5x`, `Set1 8x`, `Main Set 5x`) and its item lines
    are separated by simple newlines (`\\n`) — NO blank line.

    Incident pattern from real usage: strides block with blank line between
    `Strides 5x` and the `- Stride ...` items was parsed as `reps=1`
    instead of `reps=5`. Athlete got only 1 stride on the watch instead of
    5. Silent drift, no server error. Details:
    `framework/research/intervals-icu-workout-syntax.md` (trap C-bis).
    """
    import re

    # Repeat header: must NOT start with a `-` (dash = list item, not a header).
    # Optional leading cue (e.g. `Strides`, `Main Set`) followed by `Nx`.
    REPEAT_HEADER_RE = re.compile(r"^\s*(?:[A-Za-zÄÖÜäöüß0-9 _]+\s+)?\d+x\s*$", re.IGNORECASE)
    # Dash-prefixed pseudo-header (`- 4x` alone on a line) — silent drift:
    # intervals.icu treats this as a list item, not a repeat header.
    DASH_PSEUDO_HEADER_RE = re.compile(r"^\s*-\s*\d+x\s*$", re.IGNORECASE)
    findings = []
    for w in workouts:
        icu = w.get("intervals_icu") or ""
        if not icu.strip():
            continue
        lines = icu.split("\n")
        for idx, raw in enumerate(lines):
            line = raw.rstrip()
            if DASH_PSEUDO_HEADER_RE.match(line):
                findings.append(Finding(
                    rule_id="R013",
                    severity=SEVERITY_ERROR,
                    workout=_workout_name(w),
                    message=(
                        f"Repeat block header `{line.strip()}` is dash-prefixed "
                        f"— intervals.icu parses this as a list item, NOT as a "
                        f"repeat header. The following `- ` items are treated as "
                        f"adjacent steps, not loop body. Step count silently "
                        f"degrades to reps=1."
                    ),
                    suggestion=(
                        f"Drop the leading `- `. Header must be standalone: "
                        f"`{line.strip().lstrip('-').strip()}` (just `Nx` or "
                        f"`<Cue> Nx`)."
                    ),
                ))
                continue
            if not REPEAT_HEADER_RE.match(line):
                continue
            # Header found — look at the next non-blank line. If there is a blank
            # line between header and the first `-` item, the parser will drop
            # the repeat semantics.
            next_idx = idx + 1
            if next_idx >= len(lines):
                continue
            if lines[next_idx].strip() == "":
                # Blank line right after header — check if a `-` item follows
                later_idx = next_idx + 1
                while later_idx < len(lines) and lines[later_idx].strip() == "":
                    later_idx += 1
                if later_idx < len(lines) and lines[later_idx].strip().startswith("-"):
                    findings.append(Finding(
                        rule_id="R013",
                        severity=SEVERITY_ERROR,
                        workout=_workout_name(w),
                        message=(
                            f"Repeat block header `{line.strip()}` has a "
                            f"blank line before the `-` items — intervals.icu "
                            f"silently drops the repeat (reps=1 instead of N)."
                        ),
                        suggestion=(
                            f"Remove blank line between `{line.strip()}` and the "
                            f"first `-` item. Header and items must be adjacent "
                            f"(only `\\n`), blank line (`\\n\\n`) ONLY between "
                            f"different blocks."
                        ),
                    ))
    return findings


def _parse_exercise_progressions(text: str) -> dict[str, dict]:
    """Parse ``exercise_progressions.md`` into {name → current-state dict}.

    Returns a mapping where each value carries the documented numeric
    anchors derived from the most recent ``- **Aktueller Stand**`` line
    under a ``### <Exercise Name>`` heading:

    - ``hold_s``  — first ``\\d+s Hold`` (or ``\\d+ s Hold``) match
    - ``weight_kg`` — first ``\\d+(?:[.,]\\d+)? kg`` match
    - ``reps``    — second integer in a ``\\d+ × \\d+`` (sets × reps)
    - ``sets``    — first integer in a ``\\d+ × \\d+``
    - ``per_side`` — whether the ``Aktueller Stand`` line carries
      ``je Seite`` / ``/Seite`` / ``per side``

    Exercises whose Aktueller Stand reads "unbekannt"/"noch nicht
    isoliert"/"-" produce a stub with all numeric fields = None. R016
    skips those silently.
    """
    out: dict[str, dict] = {}
    if not text:
        return out
    HEADING_RE = re.compile(r"^###\s+(.+?)\s*$", re.MULTILINE)
    matches = list(HEADING_RE.finditer(text))
    for i, m in enumerate(matches):
        name = m.group(1).strip()
        body_start = m.end()
        body_end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[body_start:body_end]
        # Find Aktueller Stand line
        stand_match = re.search(
            r"^\s*-?\s*\*\*Aktueller Stand[^*]*\*\*\s*:?\s*(.*?)$",
            body,
            re.MULTILINE,
        )
        if not stand_match:
            continue
        stand_line = stand_match.group(1).strip()
        if not stand_line or stand_line.lower().startswith(("unbekannt", "noch nicht", "—", "-")):
            out[name] = {"sets": None, "reps": None, "weight_kg": None, "hold_s": None, "per_side": False, "raw": stand_line}
            continue
        # Parse values from stand_line
        sets_reps = re.search(r"(\d+)\s*[×xX]\s*(\d+)", stand_line)
        weight = re.search(r"(\d+(?:[.,]\d+)?)\s*kg\b", stand_line)
        hold = re.search(r"(\d+)\s*s\s*Hold\b", stand_line)
        per_side = bool(re.search(r"(?:je\s*Seite|/\s*Seite|per\s*side)", stand_line, re.IGNORECASE))
        out[name] = {
            "sets": int(sets_reps.group(1)) if sets_reps else None,
            "reps": int(sets_reps.group(2)) if sets_reps else None,
            "weight_kg": float(weight.group(1).replace(",", ".")) if weight else None,
            "hold_s": int(hold.group(1)) if hold else None,
            "per_side": per_side,
            "raw": stand_line,
        }
    return out


def _parse_workout_exercise_line(line: str) -> dict | None:
    """Parse a workout-description exercise line into numeric anchors.

    Recognises the conventional shape ``<Name>: <sets>x<reps>[/Seite]
    [<weight>kg] [Xs Hold] | <rest>``. Returns ``None`` when the line
    doesn't look like an exercise (no colon, or only metadata).
    """
    s = line.strip()
    if not s or s.startswith(("#", "[", "—", "-", "•")):
        return None
    # Expect a leading "<Name>:" — fall through if absent
    head_match = re.match(r"^([A-Za-zÄÖÜäöüß0-9 ()\-'\.&+/]+?)\s*:\s+(.*)$", s)
    if not head_match:
        return None
    name = head_match.group(1).strip()
    rest = head_match.group(2)
    if len(name) < 3 or len(name) > 80:
        return None
    sets_reps = re.search(r"(\d+)\s*[xX×]\s*(\d+)", rest)
    weight = re.search(r"(\d+(?:[.,]\d+)?)\s*kg\b", rest)
    hold = re.search(r"(\d+)\s*s\s*Hold\b", rest)
    return {
        "name": name,
        "sets": int(sets_reps.group(1)) if sets_reps else None,
        "reps": int(sets_reps.group(2)) if sets_reps else None,
        "weight_kg": float(weight.group(1).replace(",", ".")) if weight else None,
        "hold_s": int(hold.group(1)) if hold else None,
        "raw": s,
    }


def _estimate_session_seconds(description: str) -> tuple[int, int] | None:
    """Estimate the realistic duration (s) of a non-endurance session from
    its description exercise lines, for the R018 plausibility check.

    Handles the conventional shapes the specialists emit:
      ``3x35s/Seite``            → 3 sets × 35 s hold, bilateral (×2)
      ``3x8/Seite``              → 3 sets × 8 reps, bilateral
      ``3x7/Richtung Tempo 3-0-3`` → bilateral (per Richtung), 6 s/rep
      ``3x10/Seite 9s Hold``     → 3 sets × 10 reps × 9 s hold, bilateral

    The two error classes this catches are the ones that produced a
    half-length estimate in real use: (a) per-side / per-direction work
    not doubled, (b) isometric hold-time × reps × sets not summed.

    Conservative by design — work time plus a modest inter-set rest, so the
    R018 threshold (declared < 0.6 × estimate) only trips on gross
    underestimates, not ±20 % noise. Returns ``(seconds, exercise_count)``
    or ``None`` when no exercise line parsed.
    """
    if not description:
        return None
    DEFAULT_REP_S = 4          # a controlled rep with no tempo/hold given
    REST_PER_SET_S = 25        # inter-set reset + setup, conservative
    total = 0
    n_ex = 0
    for raw in description.split("\n"):
        line = raw.strip()
        # sets × N, capturing whether N is a timed hold ("35s") vs reps
        # Ranges ("3–5×20–40s") take their lower bound — the estimate only
        # has to catch gross underestimates. A trailing unit says what N is:
        # `s` = timed hold, `m` = distance walked (about a second per metre
        # at drill pace), no unit = reps.
        m = re.search(
            r"(\d+)(?:\s*[–-]\s*\d+)?\s*[xX×]\s*(\d+)(?:\s*[–-]\s*\d+)?"
            r"\s*(?:(s|sec|sek)\b|(m)\b)?",
            line,
        )
        if not m:
            continue
        sets = int(m.group(1))
        n = int(m.group(2))
        timed = m.group(3) is not None or m.group(4) is not None
        if sets < 1 or sets > 20:
            continue
        per_side = bool(re.search(
            r"(?:je\s*(?:Seite|Richtung)|/\s*(?:Seite|Richtung)|per\s*side)",
            line, re.IGNORECASE))
        sides = 2 if per_side else 1
        if timed:
            # N is the hold duration in seconds; one hold per set
            set_work = n
        else:
            reps = n
            tempo = re.search(r"Tempo\s*(\d+)\s*-\s*(\d+)\s*-\s*(\d+)", line)
            hold = re.search(r"(\d+)\s*s\s*Hold\b", line)
            if tempo:
                rep_s = sum(int(tempo.group(i)) for i in (1, 2, 3))
            elif hold:
                rep_s = int(hold.group(1)) + 2  # hold + lift/lower
            else:
                rep_s = DEFAULT_REP_S
            set_work = reps * rep_s
        total += sets * set_work * sides + sets * REST_PER_SET_S
        n_ex += 1
    if n_ex == 0:
        return None
    return total, n_ex


_REGRESSION_EXEMPTION_RE = re.compile(
    r"\b(?:deload|recovery\s*week|race[-\s]*week|taper|"
    r"symptom[-\s]*(?:stop|onset)|regression|"
    r"volumen[-\s]*(?:cut|decke)|"
    r"rhr[-\s]*(?:drift|anstieg|\+\d|hoch|peak)|"
    r"joint[-\s]*signal|last[-\s]*cap|cap[-\s]*aktiv|"
    r"stop[-\s]*kriterium\s*aktiv|"
    r"hold[-\s]*back\s+wegen|reduziert\s+wegen)\b",
    re.IGNORECASE,
)


def _match_exercise_name(planned_name: str, documented_names: list[str]) -> str | None:
    """Match a workout-line name against documented progression headings.

    The plan free-text may carry variants ("Farmer's Hold KB einarmig"
    vs the heading "Farmer's Hold (KB, einarmig)"). Strategy: exact
    case-insensitive substring in either direction, then a token-jaccard
    fallback for variant punctuation.
    """
    planned_norm = re.sub(r"[\s,'()\-]+", " ", planned_name).strip().lower()
    if not planned_norm:
        return None
    best = None
    best_score = 0.0
    for doc in documented_names:
        doc_norm = re.sub(r"[\s,'()\-]+", " ", doc).strip().lower()
        if not doc_norm:
            continue
        if planned_norm == doc_norm:
            return doc
        if doc_norm in planned_norm or planned_norm in doc_norm:
            score = min(len(doc_norm), len(planned_norm)) / max(
                len(doc_norm), len(planned_norm)
            )
            if score > best_score:
                best, best_score = doc, score
            continue
        # token-jaccard fallback
        a = set(planned_norm.split())
        b = set(doc_norm.split())
        if not a or not b:
            continue
        jacc = len(a & b) / len(a | b)
        if jacc >= 0.6 and jacc > best_score:
            best, best_score = doc, jacc
    return best


def check_exercise_regression(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R016 — Hold-time / load regression on rotation-cadence exercises.

    Catches the silent regression class where today's plan drops a
    numeric anchor (Hold-Seconds, Weight-kg, Reps) **below** the value
    documented as ``- **Aktueller Stand**`` in
    ``config/exercise_progressions.md``, without an explicit
    regression-justifying keyword in the exercise line or the workout's
    coaching_notes.

    Anchor for the canonical case: McGill Curl-up was at 8 s Hold per
    21.05. (athlete-confirmed schmerzfrei RPE 6-7). Today's plan
    proposed 7 s — silent regression that landed in the pushed event
    until the athlete spotted it. Root cause was a type-history
    tag-filter coverage gap: the 21.05.-session was tagged
    ``legs, plyo, core`` and didn't appear in the
    ``--tags ninja,grip`` history fetch the specialist relied on.

    Trigger conditions (per exercise line in each workout's
    description):

    1. A documented Aktueller Stand exists in ``exercise_progressions``
       for an exercise name matched by ``_match_exercise_name``.
    2. The planned numeric anchor (hold_s OR weight_kg OR reps) is
       strictly less than the documented value.
    3. Neither the line itself nor the workout's coaching_notes
       contain a regression-exempting keyword (deload / recovery week /
       taper / symptom / regression / Volumen-Cut / RHR-Drift /
       joint-signal / last-cap / cap aktiv / monitoring / stop-
       kriterium / on-cadence halten).

    The "exempt by keyword" path keeps legitimate volume-cuts and
    joint-cap holds out of the error stream — they must be visible in
    the plan to be respected.
    """
    documented = _parse_exercise_progressions(ctx.exercise_progressions or "")
    if not documented:
        return []
    doc_names = list(documented.keys())
    findings: list[Finding] = []
    for w in workouts:
        desc = w.get("description") or ""
        if not desc:
            continue
        coaching_notes = w.get("coaching_notes") or ""
        notes_exempt = bool(_REGRESSION_EXEMPTION_RE.search(coaching_notes))
        for raw_line in desc.split("\n"):
            parsed = _parse_workout_exercise_line(raw_line)
            if not parsed:
                continue
            match_name = _match_exercise_name(parsed["name"], doc_names)
            if not match_name:
                continue
            doc = documented[match_name]
            # Check each numeric anchor for a regression
            regressions: list[tuple[str, float, float]] = []
            for key in ("hold_s", "weight_kg", "reps"):
                doc_val = doc.get(key)
                planned_val = parsed.get(key)
                if doc_val is None or planned_val is None:
                    continue
                if planned_val < doc_val:
                    regressions.append((key, planned_val, doc_val))
            if not regressions:
                continue
            # Line-level exemption check (e.g. "Last-Cap @ 9 kg", "Cap aktiv")
            line_exempt = bool(_REGRESSION_EXEMPTION_RE.search(parsed["raw"]))
            if notes_exempt or line_exempt:
                # Document as INFO so the regression is still visible
                # in the audit trail without blocking the push.
                tags_msg = ", ".join(
                    f"{k} {planned}<{doc_val}" for k, planned, doc_val in regressions
                )
                findings.append(Finding(
                    rule_id="R016",
                    severity=SEVERITY_INFO,
                    workout=_workout_name(w),
                    message=(
                        f"Documented regression on '{match_name}' "
                        f"({tags_msg}) accepted via exemption keyword "
                        f"({'workout coaching_notes' if notes_exempt else 'exercise line'})."
                    ),
                    suggestion="No action required — keep the exemption phrase visible.",
                ))
                continue
            tags_msg = ", ".join(
                f"{k} {planned}<{doc_val}" for k, planned, doc_val in regressions
            )
            findings.append(Finding(
                rule_id="R016",
                severity=SEVERITY_ERROR,
                workout=_workout_name(w),
                message=(
                    f"Silent regression on '{match_name}': "
                    f"{tags_msg} (documented Aktueller Stand: "
                    f"{doc.get('raw') or '?'}). The plan drops a value "
                    f"below the documented current state without a "
                    f"regression-justifying keyword."
                ),
                suggestion=(
                    "Either (a) raise the planned value to the documented "
                    "Aktueller Stand, or (b) add an explicit reason to "
                    "the exercise line / workout coaching_notes — "
                    "e.g. 'Last-Cap aktiv', 'RHR-Drift +X bpm', "
                    "'Volumen-Cut wegen Y', 'Symptom-Stop seit Datum', "
                    "'Deload', 'Recovery week active', 'Taper window'."
                ),
            ))
    return findings


def check_intervals_repeat_press_lap(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R015 — Interval-recovery steps inside a repeat block may not be press_lap.

    `press lap` makes a step athlete-controlled (athlete presses the lap
    button to advance). That is the correct pattern for **warm-up** and
    **cool-down** (HF-Drift / kalter Start, athlete decides when to start
    the main set), but NOT for **interval-recovery** between repeats
    (e.g. Trab-Pause zwischen Threshold-Reps oder Stride-Recoveries).

    Inside a repeat block, every step needs a defined duration so the
    timer advances deterministically; otherwise the recovery becomes a
    lottery and the entire repeat structure loses its prescribed
    spacing.

    Drift incident pattern: A Long-Z2 plan had `Optional Surges 3x`
    followed by `- Stride 25s 80%` and `- Easy 90s press lap`. The
    `press lap` on the recovery caused the timer to wait for a manual
    lap-press between strides, instead of running the prescribed 90s
    Z1-Trab. The athlete spotted the inconsistency before the run.

    Rule: lines inside a repeat block (items starting with `- ` after a
    `Nx` header) may not contain the case-insensitive substring
    `press lap`.
    """
    REPEAT_HEADER_RE = re.compile(r"^\s*(?:[A-Za-zÄÖÜäöüß0-9 _]+\s+)?(\d+)x\s*$", re.IGNORECASE)
    PRESS_LAP_RE = re.compile(r"press\s*lap", re.IGNORECASE)
    findings = []
    for w in workouts:
        icu = w.get("intervals_icu") or ""
        if not icu.strip():
            continue
        lines = icu.split("\n")
        idx = 0
        while idx < len(lines):
            line = lines[idx].rstrip()
            m = REPEAT_HEADER_RE.match(line)
            if not m:
                idx += 1
                continue
            # Found a repeat header — walk subsequent `-` items until a blank
            # line or non-dash line.
            header_text = line.strip()
            body_idx = idx + 1
            # Skip a single blank line right after the header — R013 catches
            # that as a parser bug separately; here we still want to detect
            # press_lap if items follow further down.
            while body_idx < len(lines) and lines[body_idx].strip() == "":
                body_idx += 1
            while body_idx < len(lines):
                body_line = lines[body_idx].rstrip()
                stripped = body_line.strip()
                if not stripped:
                    break  # blank line ends the repeat body
                if not stripped.startswith("-"):
                    break  # non-dash line ends the repeat body
                if PRESS_LAP_RE.search(stripped):
                    findings.append(Finding(
                        rule_id="R015",
                        severity=SEVERITY_ERROR,
                        workout=_workout_name(w),
                        message=(
                            f"`press lap` inside repeat block `{header_text}` — "
                            f"item: `{stripped}`. Interval-recovery must have a "
                            f"defined duration; press_lap turns the timer into "
                            f"an athlete-controlled wait and breaks repeat "
                            f"spacing."
                        ),
                        suggestion=(
                            "Replace `press lap` with a deterministic recovery "
                            "spec: `Easy {N}s Z1 HR` (locker traben) for a "
                            "fixed-duration trab between Strides/intervals, or "
                            "an explicit zone target. `press lap` is reserved "
                            "for warm-up/cool-down (athlete-controlled start of "
                            "the next block, OK due to HF-Drift)."
                        ),
                    ))
                body_idx += 1
            idx = body_idx
    return findings


def check_press_lap_duration_cue(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R023 — A `press lap` step must state its intended duration in the cue text.

    The `Xm` in `- Easy 20m press lap` is intervals.icu's **plan-view
    default only**. Garmin receives the step as athlete-controlled and
    displays the **cue text**, not that number. A `press lap` step whose
    cue text carries no duration therefore reaches the watch as an
    open-ended "run until you press lap" with no indication of how long
    "until" is — the one piece of information the athlete needs in order
    to press it at the right moment.

    This is not cosmetic. Warm-up length is what positions a quality
    block in the day: overrunning it by ten minutes moves the main set
    ten minutes later into rising heat or falling light, and the block
    then reports conditions the plan never intended.

    Drift incident pattern: a race-pace session prescribed
    `- Easy 20m press lap` with no cue text. On the watch the athlete
    saw an open-ended easy step, could not tell how far along he was,
    and pressed lap at 30 min. The quality block started ten minutes
    later than planned and ran into direct sun that the earlier slot
    would have avoided; pace in the closing windows was governed by heat
    rather than by the prescription.

    Rule: any step containing `press lap` must carry a duration mention
    in the text that follows the target tokens — e.g.
    `- Easy 20m press lap — Ziel ~20 min, dann Lap drücken`.
    """
    PRESS_LAP_RE = re.compile(r"press\s*lap", re.IGNORECASE)
    # A duration mention in the cue: "20 min", "20min", "~20 min", "3-5 min",
    # "90 s", "20 Minuten". Deliberately permissive — any explicit time hint
    # in the cue satisfies the rule.
    DURATION_CUE_RE = re.compile(
        r"\d+\s*(?:[–\-]\s*\d+\s*)?(?:m\b|min\b|minute|minuten|s\b|sec|sek)",
        re.IGNORECASE,
    )
    findings = []
    for w in workouts:
        if w.get("type") not in ("Run", "Ride"):
            continue
        icu = w.get("intervals_icu") or ""
        if not icu.strip():
            continue
        for raw in icu.split("\n"):
            line = raw.strip()
            if not line.startswith("-"):
                continue
            m = PRESS_LAP_RE.search(line)
            if not m:
                continue
            cue = line[m.end():].lstrip(" \t—–-:•")
            if DURATION_CUE_RE.search(cue):
                continue
            findings.append(Finding(
                rule_id="R023",
                severity=SEVERITY_WARNING,
                workout=_workout_name(w),
                message=(
                    f"press-lap step `{line[:70]}` has no duration in its cue text — "
                    "the `Xm` prefix is an intervals.icu plan-view default and is NOT "
                    "shown on the watch, so the athlete sees an open-ended step."
                ),
                suggestion=(
                    "Append the intended duration as cue text, e.g. "
                    "`- Easy 20m press lap — Ziel ~20 min, dann Lap drücken`."
                ),
            ))
    return findings


# ── Phase-band anchor for R014 (competition_plan.md "Lauf-Dauer-Logik pro Phase") ──
# Canonical easy-run-duration anchor: the per-phase band keyed by CTL, NOT a
# rolling-median heuristic. A markdown table whose rows carry a `CTL lo–hi`
# label and an easy-run `lo–hi min` cell defines the band; the first
# `lo–hi min` cell in the row is the Easy/Z2 column (the Long-Run column that
# follows uses larger numbers and frequently an arrow `→`, not a dash). The
# floor (band lower bound) is the threshold below which an easy run is
# over-conservative unless a documented recovery trigger applies.
_PHASE_CTL_RANGE_RE = re.compile(r"CTL\s*(\d+)\s*[–\-]\s*(\d+)", re.IGNORECASE)
_EASY_BAND_MIN_RE = re.compile(r"(\d+)\s*[–\-]\s*(\d+)\s*min", re.IGNORECASE)


def _easy_run_phase_floor(ctx: Context) -> int | None:
    """Lower bound (min) of the current phase's easy-run band, or None.

    Returns None when competition_plan.md carries no parseable phase-band
    table, or when CTL is unavailable (offline / fetch failed) — in which
    case R014 falls back to the rolling-median heuristic. Opt-in: athletes
    without a documented phase-band table are unaffected.
    """
    if ctx.ctl is None or not ctx.competition_plan:
        return None
    best: tuple[int, int, int] | None = None  # (lo, hi, easy_floor)
    last: tuple[int, int, int] | None = None
    for line in ctx.competition_plan.splitlines():
        if "|" not in line:
            continue
        m_ctl = _PHASE_CTL_RANGE_RE.search(line)
        if not m_ctl:
            continue
        m_easy = _EASY_BAND_MIN_RE.search(line)
        if not m_easy:
            continue
        lo, hi = int(m_ctl.group(1)), int(m_ctl.group(2))
        easy_floor = int(m_easy.group(1))
        last = (lo, hi, easy_floor)
        if lo <= ctx.ctl < hi:
            best = (lo, hi, easy_floor)
            break
    chosen = best or (last if (last and ctx.ctl >= last[1]) else None)
    return chosen[2] if chosen else None


# Active taper window as written in athlete_status / training_paradigms
# (shared by R014 and R017 so both read the same marker).
_TAPER_ACTIVE_RE = re.compile(
    r"\btaper\s+(?:active|aktiv|window\s*(?:open|aktiv))\b|"
    r"\brace[-\s]?week\s+(?:active|aktiv)\b",
    re.IGNORECASE,
)


def _recovery_week_active_on(ctx: Context) -> bool:
    """True when the recovery-week block in athlete_status.md covers
    ``ctx.target_date`` (``aktiv: ja``, start <= date <= planned end).

    The block is the athlete-confirmed state that ``planningConstraints``
    shows as RECOVERY WEEK ACTIVE; reading it here keeps R014 from
    disagreeing with the context the coach planned against. A start date
    after the target date keeps a future-dated block from exempting today.
    """
    try:
        day = date.fromisoformat(ctx.target_date)
    except (TypeError, ValueError):
        return False
    state = parse_recovery_week(ctx.athlete_status or "")
    if not recovery_block_active(state, day):
        return False
    start = parse_config_date(state.get("start"))
    return start is None or start <= day


def _taper_window_active(ctx: Context) -> bool:
    return bool(
        _TAPER_ACTIVE_RE.search(ctx.athlete_status or "")
        or _TAPER_ACTIVE_RE.search(ctx.training_paradigms or "")
    )


def check_easy_run_conservatism(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R014 — Easy/Z2-Run Conservatism Guard.

    Primary anchor (when available): the per-phase easy-run band in
    `competition_plan.md` keyed by current CTL ("Lauf-Dauer-Logik pro
    Phase"). An easy run shorter than the phase-band floor with no
    documented recovery/symptom trigger is an ERROR (the canonical anchor
    per the `No silent conservatism` rule — duration is derived from the
    phase band, not a per-day default or a recent-session median).

    Fallback anchor (no phase-band table or CTL offline): the rolling
    easy-run median of the last ~30 days; an easy run below 70 % of it
    with no documented trigger is a WARNING.

    Drift incident pattern: an easy run was set well below the documented
    Aufbau-II phase floor (60 min) on a green-physiology day; the
    median-only guard computed 86 % of the recent median and stayed
    silent, so a sub-phase-floor run passed unflagged.
    """
    findings = []
    easy_runs = [
        w for w in workouts
        if w.get("type") == "Run"
        and (
            (w.get("workout_type") or "").upper() == "EASY"
            or (w.get("intensity") or "").lower() == "low"
        )
    ]
    if not easy_runs:
        return findings

    # \b only around the word alternatives: an emoji is not a word character,
    # so "🔴" surrounded by spaces has no word boundary and would never match.
    RECOVERY_REASON_RE = re.compile(
        r"🔴|"
        r"\b(recovery\s*week|deload|taper\w*|active\s*injury|symptom|"
        r"erholungs\s*woche\w*|entlastung\w*|"
        r"acute\s*fatigue|abandoned|red[-\s]*flag|reha\s*phase|"
        r"phase\s*[123]\s*aufbau|achilles[-\s]*schutz|"
        r"morgensteifigkeit|nach\s*quality|post[-\s]*quality)\b",
        re.IGNORECASE,
    )

    recovery_active = _recovery_week_active_on(ctx)
    taper_active = _taper_window_active(ctx)

    def _is_exempt(w: dict) -> bool:
        """Indoor / brick / recovery runs have their own duration roles
        (competition_plan.md) and are exempt from the easy-run floor."""
        if w.get("indoor"):
            return True
        name = (w.get("name") or "").lower()
        notes = " ".join(
            str(w.get(k) or "") for k in ("focus", "description", "coaching_notes")
        )
        if "brick" in name or "brick" in notes.lower():
            return True
        if RECOVERY_REASON_RE.search(notes):
            return True
        # Structural trigger: an active recovery-week block or taper window
        # in the context exempts the run, with or without a keyword.
        return recovery_active or taper_active

    # ── Primary anchor: per-phase band floor (ERROR) ──
    phase_floor = _easy_run_phase_floor(ctx)
    if phase_floor is not None:
        for w in easy_runs:
            planned = w.get("duration_min") or 0
            if planned <= 0 or _is_exempt(w):
                continue
            if planned < phase_floor:
                findings.append(Finding(
                    rule_id="R014",
                    severity=SEVERITY_ERROR,
                    workout=_workout_name(w),
                    message=(
                        f"Easy run {planned} min is below the phase floor "
                        f"({phase_floor} min, current CTL {ctx.ctl:.1f}) — "
                        f"competition_plan.md derives easy-run duration from "
                        f"the per-phase band, not a per-day default."
                    ),
                    suggestion=(
                        "Raise the easy run to at least the phase-band floor "
                        "(CLAUDE.md §No silent conservatism). Heat is a reason "
                        "to run slower (HR-capped), not shorter. Shorten below "
                        "the floor only with a documented trigger in "
                        "coaching_notes/description (recovery week, red-flag "
                        "wellness, achilles morning stiffness, acute symptom) "
                        "or mark the run indoor/brick."
                    ),
                ))
        return findings

    # ── Fallback anchor: rolling easy-run median (WARNING) ──
    # Baseline aus den letzten 21 Tagen Easy-Runs (Long-Runs/Quality ausgeschlossen)
    recent_easy_durations = []
    for a in (ctx.recent_activities or [])[-30:]:
        if a.get("type") != "Run":
            continue
        dur = a.get("duration_min") or 0
        if dur < 20:
            continue  # too short for easy baseline
        # Exclude long runs and quality runs (training_load >70) from the
        # easy baseline. The long-run cut is the framework's shared constant,
        # not a second local number — a 80-minute run used to be a long run
        # here and an ordinary one to the impact-streak rule.
        if dur >= LONG_RUN_MIN_MINUTES:
            continue
        if (a.get("training_load") or 0) > 70:
            continue
        recent_easy_durations.append(dur)
    if len(recent_easy_durations) < 3:
        return findings  # insufficient baseline

    recent_easy_durations.sort()
    median_dur = recent_easy_durations[len(recent_easy_durations) // 2]

    for w in easy_runs:
        planned = w.get("duration_min") or 0
        if planned <= 0:
            continue
        if not median_dur:
            continue
        ratio = planned / median_dur
        if ratio >= 0.7:
            continue  # within 30% of baseline
        if _is_exempt(w):
            continue
        findings.append(Finding(
            rule_id="R014",
            severity=SEVERITY_WARNING,
            workout=_workout_name(w),
            message=(
                f"Easy run {planned} min = {int(ratio*100)}% of 30d easy median "
                f"({median_dur} min) — no explicit recovery triggers in the plan."
            ),
            suggestion=(
                "Over-conservatism suspect (CLAUDE.md §No silent conservatism). "
                "Either raise duration toward baseline or document a concrete "
                "recovery reason in coaching_notes/description "
                "(recovery week, red-flag wellness, acute symptom, rehab phase, "
                "achilles protection)."
            ),
        ))
    return findings


def check_weekly_hardreize_cap(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R017 — Weekly Hard-Reize cap (cross-training-slot semantics).

    Errors when today's plan contains structured Z4+ intervals in a system
    whose Hard-Reiz is already logged in the rolling 7d window per
    `context.weeklyHardReizeBalance`, with no active taper window to
    legitimise an extra Quality session.

    Cross-training-slot semantics (CLAUDE.md Pre-planning health check §4):
    a cross-training slot exists *for* cross-training (sparing
    tendons/joints, varying the metabolic vector). When the athlete waives
    the cross-training Reiz of the week, the open slot **defers** to the
    next week — it does not substitute into the primary system as a
    second same-system Hard-Reiz.

    Trigger conditions (all must hold for ERROR):
    1. `ctx.weekly_hard_reize_balance` is present.
    2. That balance shows `✓` for the workout's system (Run or Ride).
    3. The workout has a Hard-Reiz signature: `intervals` tag OR
       intervals_icu text contains `Z4 HR`/`Z5 HR` OR `% LTHR` ≥ 95.
    4. No per-workout macro-block override in `coaching_notes`
       (`R017-override: <reason>` or `macro-block active`); an override
       turns the ERROR into an INFO naming the reason.
    5. No active taper window detected in `athlete_status` or
       `training_paradigms` (regex: `taper\\s+(active|aktiv|window\\s*open)`
       OR `RACE_A\\s*in\\s*\\d+d` with `d ≤ taper_length_default`).

    The rule is opt-in via the presence of `weeklyHardReizeBalance` —
    athletes without a defined Hard-Reize-Strategy (signal absent or
    empty) bypass this check silently.

    Drift incident pattern: athlete waived cross-training Hard-Reiz of
    the week ("rather run today, weather is too good"); head coach
    repurposed the open slot into a second Run-Z4 Quality despite
    Run-Threshold already logged earlier in the same rolling 7d window.
    The athlete caught the double-load.
    """
    findings = []
    balance = (ctx.weekly_hard_reize_balance or "").strip()
    if not balance:
        return findings  # signal absent → rule does not fire (opt-in)

    # Parse the balance string for completed Hard-Reize per system.
    run_done = False
    ride_done = False
    for line in balance.splitlines():
        s = line.strip()
        if s.startswith("✓") and "run" in s.lower():
            run_done = True
        elif s.startswith("✓") and ("bike" in s.lower() or "ride" in s.lower()):
            ride_done = True

    if not (run_done or ride_done):
        return findings  # nothing in the week to cap against

    # Taper-window override: if athlete_status / training_paradigms / coaching
    # notes acknowledge an active taper, the cap is waived for race-spec work.
    if _taper_window_active(ctx):
        return findings

    HARD_SIG_RE = HARD_SIGNATURE_RE  # shared with the quality-run definition (R034)
    # Macro-block override (per workout, in coaching_notes): either
    # "R017-override: <reason of at least a few words>" or
    # "macro-block active" / "Makro-Block aktiv".
    macro_override_re = re.compile(
        r"\bR017[-\s]?override\s*:\s*(?P<reason>\S.{9,}?)\s*(?:$|\n)|"
        r"\bma[ck]ro[-\s]?block\s+(?:active|aktiv)\b",
        re.IGNORECASE,
    )

    for w in workouts:
        w_type = (w.get("type") or "")
        tags = [str(t).lower() for t in (w.get("tags") or [])]
        intervals_text = w.get("intervals_icu") or ""
        coaching_notes = (w.get("coaching_notes") or "")

        # Per-workout taper acknowledgment (head coach documents the override)
        if _TAPER_ACTIVE_RE.search(coaching_notes):
            continue

        is_intervals = "intervals" in tags
        is_z4_plus = bool(HARD_SIG_RE.search(intervals_text))
        if not (is_intervals or is_z4_plus):
            continue

        is_run = w_type in {"Run", "VirtualRun"}
        is_ride = w_type in {"Ride", "VirtualRide"}

        # Per-workout macro-block override: an athlete-confirmed block that
        # deliberately carries an extra same-system Hard-Reiz (e.g. a paired
        # race-pace build). Waives only R017 for this workout, unlike
        # --skip-validation which drops every rule; the finding stays
        # visible as INFO with the documented reason.
        override = macro_override_re.search(coaching_notes)
        if override and ((is_run and run_done) or (is_ride and ride_done)):
            reason = (override.group("reason") or override.group(0)).strip()
            findings.append(Finding(
                rule_id="R017",
                severity=SEVERITY_INFO,
                workout=_workout_name(w),
                message=f"Weekly Hard-Reiz cap waived by documented override: {reason}",
                suggestion="",
            ))
            continue

        if is_run and run_done:
            findings.append(Finding(
                rule_id="R017",
                severity=SEVERITY_ERROR,
                workout=_workout_name(w),
                message=(
                    "Second Run Hard-Reiz in rolling 7d — primary-system "
                    "Hard-Reiz already logged this week per "
                    "weeklyHardReizeBalance. The cross-training-slot "
                    "semantics rule (CLAUDE.md Pre-planning health check §4) "
                    "says: defer, don't substitute."
                ),
                suggestion=(
                    "Move structured Z4+ Run-block to next week as that "
                    "week's Hard-Reiz. Today: replace with Z2/Long/Recovery "
                    "in the run, or swap into a Ride-VO2max if the "
                    "cross-training slot is what's open. If a true taper "
                    "window is active, document it in athlete_status.md or "
                    "the workout's coaching_notes (regex: "
                    "`taper active`/`race-week active`). An athlete-confirmed "
                    "macro block waives only this rule via coaching_notes "
                    "`R017-override: <reason>` or `macro-block active`."
                ),
            ))
        elif is_ride and ride_done:
            findings.append(Finding(
                rule_id="R017",
                severity=SEVERITY_ERROR,
                workout=_workout_name(w),
                message=(
                    "Second Ride Hard-Reiz in rolling 7d — primary-system "
                    "Hard-Reiz already logged this week per "
                    "weeklyHardReizeBalance."
                ),
                suggestion=(
                    "Move structured Z4+ Ride-block to next week. Today: "
                    "replace with Z2/Endurance or swap to Run-Threshold if "
                    "that slot is open. Taper override via coaching_notes "
                    "if applicable."
                ),
            ))
    return findings


# Plugin registry: register new rules here as explicit (rule_id, check_fn)
# pairs. `--rule` selection matches on the rule_id, not on docstring
# substrings — keep ids unique (enforced by tests/test_validate_plan_registry.py).
def check_duration_plausibility(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R018 — Non-endurance duration_min must roughly match the structure.

    Endurance sessions are duration-checked by R011 (intervals_icu total).
    Strength / core / reha sessions had no equivalent guard, so an
    eyeballed ``duration_min`` could land at half the real time — the
    intervals.icu time block then lies, and the athlete plans the day
    around a wrong number.

    The estimator (``_estimate_session_seconds``) sums sets × reps ×
    (tempo|hold seconds) with explicit ×2 for per-Seite / per-Richtung
    work plus inter-set rest. WARNING (not ERROR) when the declared time
    is below 60 % of the estimate — it is an estimate, the athlete may
    train faster, but a 2× gap is a planning bug worth surfacing.
    """
    findings: list[Finding] = []
    for w in workouts:
        if (w.get("type") or "") in ("Run", "Ride", "VirtualRun", "VirtualRide"):
            continue  # covered by R011 + intervals_icu carries its own duration
        declared_min = w.get("duration_min") or 0
        if not declared_min:
            continue  # rest day / no time block
        est = _estimate_session_seconds(w.get("description") or "")
        if not est:
            continue
        est_s, n_ex = est
        if n_ex < 2 or est_s < 12 * 60:
            continue  # too small / too little structure to estimate reliably
        if declared_min * 60 < 0.6 * est_s:
            est_min = round(est_s / 60)
            findings.append(Finding(
                rule_id="R018",
                severity=SEVERITY_WARNING,
                workout=_workout_name(w),
                message=(
                    f"Declared duration {declared_min} min is implausibly short vs "
                    f"the structure estimate ~{est_min} min ({n_ex} exercises, "
                    f"per-Seite/Richtung doubled + holds summed). intervals.icu "
                    f"will display a too-short time block."
                ),
                suggestion=(
                    f"Set duration_min ≈ {est_min}. Compute bottom-up: per exercise "
                    f"sets × reps × (Tempo- or Hold-Sekunden), ×2 for /Seite or "
                    f"/Richtung, plus inter-set rest. Isometric holds and bilateral "
                    f"doubling dominate core/reha sessions — they are the usual cause "
                    f"of a half-length estimate."
                ),
            ))
    return findings


def check_quality_warmup_priming(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R019 — VO2max short-interval sessions must prime the warm-up.

    A pure easy warm-up does not prime VO2 on-kinetics: the first work reps
    run under a slow primary-VO2 response and fall below the
    time-above-90%-VO2max window — which for short-rep formats (30/15,
    30/30) is the entire stimulus. Evidence + protocol:
    ``framework/research/warmup-priming-intervals.md``.

    Scope: only VO2max-SHORT sessions (a loop body with a work rep ≤ 45 s
    carrying a target) — there priming is MANDATORY. Threshold / long-rep
    interval sessions have minutes-long reps where priming is merely
    optional, so they are skipped. The warm-up region (everything before
    the first loop header) must contain at least one priming spike: a
    short step (10–120 s) that carries an intensity target. Missing → a
    WARNING (advisory, overridable via ``priming-exempt`` in
    ``coaching_notes``), never a hard block.
    """
    import re

    DUR_MIN = re.compile(r"\b(\d+)m\b", re.IGNORECASE)
    DUR_SEC = re.compile(r"\b(\d+)s\b", re.IGNORECASE)
    LOOP = re.compile(r"\b\d+x\b", re.IGNORECASE)
    PRESS = re.compile(r"\bpress\s+lap\b", re.IGNORECASE)
    TARGET = re.compile(
        r"\d+(?:-\d+)?w\b"            # watts: 330w, 300-340w
        r"|\d+(?:-\d+)?\s*%"          # any percentage: 95%, 90% FTP, 95-99% LTHR
        r"|\bZ\d(?:-Z\d)?\b"          # zone: Z2, Z4-Z5
        r"|\d+:\d+/(?:km|100m)",      # pace: 4:05/km
        re.IGNORECASE,
    )

    def _dur_s(text: str) -> int:
        secs = 0
        m = DUR_MIN.search(text)
        if m:
            secs += int(m.group(1)) * 60
        s = DUR_SEC.search(text)
        if s:
            secs += int(s.group(1))
        return secs

    findings: list[Finding] = []
    for w in workouts:
        if (w.get("type") or "") not in ("Run", "Ride", "VirtualRun", "VirtualRide"):
            continue
        icu = w.get("intervals_icu") or ""
        if not icu.strip():
            continue
        lines = icu.split("\n")

        # First standalone loop header (`Nx`) marks the start of the main set.
        first_loop = None
        for i, raw in enumerate(lines):
            ls = raw.strip()
            if ls and not ls.startswith("-") and LOOP.search(ls):
                first_loop = i
                break
        if first_loop is None:
            continue  # no rep loop → not an interval session

        # VO2max-SHORT? loop body (dash lines right after the header) has a
        # work step ≤ 45 s with a target.
        is_short = False
        for raw in lines[first_loop + 1:]:
            ls = raw.strip()
            if ls == "" or not ls.startswith("-"):
                break  # end of the loop body
            content = ls.lstrip("-").strip()
            d = _dur_s(content)
            if 0 < d <= 45 and TARGET.search(content):
                is_short = True
                break
        if not is_short:
            continue  # threshold / long-rep → priming optional, skip

        notes = ((w.get("coaching_notes") or "") + " " + (w.get("description") or "")).lower()
        if "priming-exempt" in notes:
            continue

        # Warm-up region = everything before the first loop header. Look for
        # at least one short heavy spike (press-lap and target-free drills
        # do not count).
        has_spike = False
        for raw in lines[:first_loop]:
            ls = raw.strip()
            if not ls.startswith("-"):
                continue
            content = ls.lstrip("-").strip()
            if PRESS.search(content):
                continue
            d = _dur_s(content)
            if 10 <= d <= 120 and TARGET.search(content):
                has_spike = True
                break

        if not has_spike:
            findings.append(Finding(
                rule_id="R019",
                severity=SEVERITY_WARNING,
                workout=_workout_name(w),
                message=(
                    "VO2max short-interval session has no priming spike in the "
                    "warm-up — the first work reps run under a slow primary-VO2 "
                    "response and fall below the time-above-90%-VO2max window."
                ),
                suggestion=(
                    "Add 2-3 short heavy spikes before the first work rep "
                    "(Ride e.g. `- Spike 60s 330W`; Run e.g. `- Stride 20s` — "
                    "fast, effort cue in the description, NO bare percent), "
                    "60-90s easy between, then 3-5 min easy into Set 1. See "
                    "research/warmup-priming-intervals.md. Override with "
                    "`priming-exempt` in coaching_notes if intentional."
                ),
            ))
    return findings


def check_stride_block_order(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R021 — Strides repeat block must follow the configured within-block order.

    The within-block ordering (recovery-jog-before-stride vs stride-before-
    recovery) is athlete-configurable via a machine-readable key in
    ``config/athlete_status.md``::

        stride_block_order: recovery-first     # or: stride-first

    When the key is absent the rule is a no-op — the framework default leaves
    the order unconstrained, so a fresh plugin user is never blocked. This
    keeps the *rule* generic (framework) while the concrete *preference* lives
    in the wrapper config, the same split as R002 (injury_locks.json).

    Why a mechanical gate: the ordering used to be left to LLM discretion
    against a stride-first example in the specialist prompt, so it oscillated
    across sessions even though the preference was documented in prose. This
    rule turns the configured order into a hard block at push time.
    """
    import re

    # Tolerate markdown around the key (config uses `**stride_block_order:**`),
    # same approach as R006's LTHR parse.
    m = re.search(
        r"stride_block_order[:\*\s=]*(recovery-first|stride-first)",
        ctx.athlete_status,
        re.IGNORECASE,
    )
    if not m:
        return []
    pref = m.group(1).lower()

    REPEAT_HEADER_RE = re.compile(
        r"^\s*(?:[A-Za-zÄÖÜäöüß0-9 _]+\s+)?\d+x\s*$", re.IGNORECASE
    )
    STRIDE_RE = re.compile(r"(?:stride|steigerung|surge)", re.IGNORECASE)
    RECOVERY_RE = re.compile(r"(?:\beasy\b|\btrab\b|\bjog\b|recovery|\bfloat\b)", re.IGNORECASE)

    findings: list[Finding] = []
    for w in workouts:
        icu = w.get("intervals_icu") or ""
        if not icu.strip():
            continue
        lines = icu.split("\n")
        for idx, raw in enumerate(lines):
            if not REPEAT_HEADER_RE.match(raw.rstrip()):
                continue
            header = raw.strip()
            # Collect the contiguous loop-body items (`-` lines) after the header.
            items: list[str] = []
            j = idx + 1
            while j < len(lines) and lines[j].strip().startswith("-"):
                items.append(lines[j].strip())
                j += 1
            if len(items) < 2:
                continue
            stride_pos = next(
                (k for k, it in enumerate(items) if STRIDE_RE.search(it)), None
            )
            rec_pos = next(
                (k for k, it in enumerate(items) if RECOVERY_RE.search(it)), None
            )
            # Only a genuine stride+recovery block qualifies — this skips
            # work-interval sets (Work/Brisk 30/15 etc.) that carry no Stride
            # item and may legitimately be work-first.
            if stride_pos is None or rec_pos is None or stride_pos == rec_pos:
                continue
            actual = "stride-first" if stride_pos < rec_pos else "recovery-first"
            if actual == pref:
                continue
            first_item = "recovery jog (Easy/Trab)" if pref == "recovery-first" else "Stride"
            findings.append(Finding(
                rule_id="R021",
                severity=SEVERITY_ERROR,
                workout=_workout_name(w),
                message=(
                    f"Strides block `{header}` is {actual}, but "
                    f"config/athlete_status.md sets stride_block_order: {pref}. "
                    f"Within the repeat the {first_item} must come first."
                ),
                suggestion=(
                    "Reorder the loop body — for recovery-first write "
                    "`- Easy 90s Z1 HR` then `- Stride 20s` (block ends on the "
                    "last stride, no trailing recovery)."
                ),
            ))
    return findings



def check_impact_day_streak(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R022 — Impact-load streak guard (consecutive running days).

    Running is the only modality in a typical endurance plan that transmits
    ground impact; bike / swim / trainer work does not. Bone, tendon and
    fascia adapt on a slower clock than the cardiovascular system, so an
    athlete can be green on every autonomic marker (HRV above baseline, RHR
    below it, TSB positive) and still be stacking structural load purely
    because the runs sit on consecutive days.

    Nothing else in the context catches that pattern:

    - ``lastRestDay`` counts *any* logged activity as a training day, so a
      mobility block masks a rest day and a bike day is indistinguishable
      from a run day.
    - ``daysSinceIntense`` is backward-looking and about intensity, not
      about the impact pattern the *planned* day would create.
    - R014 pushes easy runs *up* toward the phase floor, so it argues in
      the opposite direction and will happily wave through an nth
      consecutive running day.

    Drift incident pattern: three running days in the week (including a
    >90-min long run) plus a planned easy run, with the week's quality
    session scheduled for the following day — four consecutive impact days
    bracketing both a long run and a quality session, on an athlete whose
    documented limiters were impact-driven. Every individual signal was
    green and the plan passed every rule; the athlete had to spot the
    pattern and ask for a cross-training swap.

    The rule never blocks: a four-day streak is normal for a high-volume
    runner and the tolerance is athlete-specific (it belongs in the
    consumer's ``config/``, not here). It only forces the decision to be
    conscious — either the swap happens, or the reason is written down.
    A rationale documented in the run's notes downgrades it to INFO.
    """
    # Framework default: only the strict consecutive-day axis, at a
    # generous threshold. The density axis is opt-in, because tolerance is
    # athlete-specific — a 6x/week runner would get a finding almost daily
    # and learn to ignore the rule. Both are configurable in
    # config/athlete_status.md (machine-readable keys, same split as R021's
    # stride_block_order and R002's injury_locks.json):
    #
    #     impact_streak_max: 4        # consecutive run days (default 4)
    #     impact_density_max_5d: 4    # run days per trailing 5d (default off)
    #
    STREAK_THRESHOLD = 4
    density_threshold = None

    m = re.search(r"impact_streak_max[:\*\s=]*(\d+)", ctx.athlete_status or "", re.IGNORECASE)
    if m:
        STREAK_THRESHOLD = int(m.group(1))
    m = re.search(r"impact_density_max_5d[:\*\s=]*(\d+)", ctx.athlete_status or "", re.IGNORECASE)
    if m:
        density_threshold = int(m.group(1))

    planned_runs = [
        w for w in workouts
        if (w.get("type") or "") in ("Run", "VirtualRun", "TrailRun")
    ]
    if not planned_runs:
        return []

    try:
        today = date.fromisoformat(ctx.target_date)
    except (TypeError, ValueError):
        return []

    streak = compute_run_day_streak(ctx.recent_activities or [], today)
    prospective = streak["prospective_days"]
    prospective_5d = streak["prospective_5d"]

    streak_hit = prospective >= STREAK_THRESHOLD
    density_hit = density_threshold is not None and prospective_5d >= density_threshold
    if not (streak_hit or density_hit):
        return []

    # Which axis tripped decides how the finding reads. Density is the axis a
    # single off-day hides: runs on Tue/Thu/Fri/Sat are four impact days in
    # five while the consecutive counter never passes three.
    if streak_hit:
        pattern = f"impact day {prospective} in a row"
    else:
        pattern = (
            f"impact day {prospective_5d} within 5 days "
            f"(consecutive streak only {prospective}, so an off-day masks it)"
        )

    # An acknowledged streak is a coaching decision, not a finding. Keep the
    # keyword list narrow so a passing mention of "Lauftag" does not count.
    ACK_RE = re.compile(
        r"impact[-\s]*streak|lauftage? in folge|consecutive run day|"
        r"impact[-\s]*tage? in folge|streak (?:acknowledged|bewusst)|"
        r"cross[-\s]*training (?:gepr[uü]ft|verworfen|considered)",
        re.IGNORECASE,
    )

    findings = []
    for w in planned_runs:
        notes = (w.get("coaching_notes") or "") + " " + (w.get("description") or "")
        acknowledged = bool(ACK_RE.search(notes))
        risky = streak["contains_long_run"] or streak["contains_quality"]

        if acknowledged:
            severity = SEVERITY_INFO
        elif risky or prospective >= STREAK_THRESHOLD + 2:
            severity = SEVERITY_WARNING
        else:
            severity = SEVERITY_INFO

        inside = []
        if streak["contains_long_run"]:
            inside.append("a long run")
        if streak["contains_quality"]:
            inside.append("a quality session")
        inside_txt = f" The streak already contains {' and '.join(inside)}." if inside else ""

        findings.append(Finding(
            rule_id="R022",
            severity=severity,
            workout=_workout_name(w),
            message=(
                f"This run would be {pattern} "
                f"({streak['message']}).{inside_txt}"
                + (" Rationale documented in the plan." if acknowledged else "")
            ),
            suggestion=(
                "Structural tissue adapts slower than the cardiovascular "
                "system, so green HRV/RHR/TSB do not clear an impact streak. "
                "Either move the day onto a non-impact modality (bike / swim "
                "— keeps the aerobic load, drops the impact), or state in the "
                "run's coaching_notes why the streak is deliberate. Note that "
                "R014 argues the other way (easy-run floor); when both fire, "
                "the impact pattern is the constraint and the aerobic volume "
                "belongs on the bike."
            ),
        ))
    return findings



def check_tag_content_adequacy(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R024 — Tag-content adequacy: a tagged pillar must be covered by content.

    The pillar-rotation checks answer "which pillar is due today"; nothing
    verified that the workout CONTENT actually delivers the tagged pillar
    (canonical incident: `tags=[core, grip]` with a single Farmer Hold as
    the only grip exercise — the athlete spotted it, no validator did).

    Config: `config/exercise_tag_mapping.json` maps a tag to a whitelist of
    exercise names and a minimum count of DISTINCT whitelist entries that
    must appear (case-insensitive substring) in the workout description.
    Tags absent from the config are not checked; the framework default is
    an empty map, so the rule is opt-in per athlete. Advisory WARNING —
    content adequacy is a quality signal, not a safety gate.
    """
    findings: list[Finding] = []
    tag_map = ctx.tag_content_map or {}
    if not tag_map:
        return findings
    for w in workouts:
        desc = _description(w) or ""
        if not desc.strip():
            continue
        desc_low = desc.lower()
        for tag in (w.get("tags") or []):
            cfg = tag_map.get(str(tag).lower())
            if not isinstance(cfg, dict):
                continue
            whitelist = [str(e) for e in (cfg.get("exercises") or []) if str(e).strip()]
            if not whitelist:
                continue
            min_n = int(cfg.get("min_exercises", 1))
            hits = sorted({e for e in whitelist if e.lower() in desc_low})
            if len(hits) < min_n:
                findings.append(Finding(
                    rule_id="R024",
                    severity=SEVERITY_WARNING,
                    workout=_workout_name(w),
                    message=(
                        f"Tag '{tag}' claims the pillar, but only "
                        f"{len(hits)}/{min_n} whitelisted exercise(s) found "
                        f"in the description"
                        + (f" ({', '.join(hits)})" if hits else "")
                        + "."
                    ),
                    suggestion=(
                        f"Add exercises from the '{tag}' whitelist in "
                        "config/exercise_tag_mapping.json, extend the "
                        "whitelist if a legitimate exercise is missing from "
                        "it, or drop the tag so the pillar rotation does "
                        "not count this session as covered."
                    ),
                ))
    return findings


SAUNA_PATTERNS = [
    r"\bsauna\b",
    r"\bbanya\b",
    r"\bhot\s*water\s*immersion\b",
    r"\bheat\s*acclimat",
]

# A session whose readiness a sauna within 12 h would measurably cost.
QUALITY_PATTERNS = [
    r"\b(?:interval|intervall)",
    r"\bthreshold\b|\bschwelle",
    r"\bvo2\s*max\b",
    r"\btempo\b",
    r"\brace[-\s]?pace\b|\brenntempo\b",
    r"\bl(?:ong|ang)[-\s]?run\b",
]


def _is_sauna(w: dict) -> bool:
    haystack = f"{_workout_name(w)} {' '.join(str(t) for t in (w.get('tags') or []))}"
    return _matches_any(haystack, SAUNA_PATTERNS)


def _is_quality(w: dict) -> bool:
    if _is_sauna(w):
        return False
    wt = str(w.get("workout_type") or "")
    if wt.upper() in {"THRESHOLD", "VO2MAX", "LONG", "RACE"}:
        return True
    haystack = f"{_workout_name(w)} {' '.join(str(t) for t in (w.get('tags') or []))}"
    return _matches_any(haystack, QUALITY_PATTERNS)


# A load figure written into a plan is a TARGET. It becomes a MEASUREMENT only
# when the athlete says what was actually on the bar. These patterns are how a
# description asks for that.
_LOAD_REPORT_REQUEST = [
    r"gefahrene[nsr]?\s+(?:last|gewicht)",
    r"tats(?:ä|ae)chliche[nsr]?\s+(?:last|gewicht)",
    r"aufgelegte[nsr]?\s+(?:last|gewicht)",
    r"welche[smn]?\s+(?:last|gewicht)",
    r"wie\s+viel\s+(?:kg|gewicht)",
    r"(?:last|gewicht|kg)\s+melden",
    r"melde[nt]?\s+(?:bitte\s+)?(?:die\s+|das\s+)?(?:last|gewicht|kg)",
    r"mit\s+welchem\s+gewicht",
    r"actual\s+(?:load|weight)",
    r"(?:load|weight)\s+used",
    r"report\s+(?:the\s+)?(?:load|weight)",
    r"which\s+(?:load|weight)",
]

def check_load_report_requested(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R026 — a loaded exercise must have its executed load asked for.

    **The failure this catches is a closed loop, not a typo.** The plan writes
    the target load into the description; the description is also what gets
    parsed back after the session; and the athlete answers with a bare RPE.
    Nothing in that loop ever establishes what was actually lifted, so the
    planned figure is booked as the result and the anchor moves on a number
    nobody measured. It looks identical to a real data point in the record —
    which is why it survives until the athlete happens to trip over it.

    Two documented incidents of exactly this shape:

    - A unilateral squat was planned at 14 kg and executed at 23 kg. The
      feedback was "RPE 8 at rep 6", so the anchor was written as 14 kg @ RPE
      8 — a load 64 % below reality, and a plausible-looking one. The
      correction only came days later, from the athlete.
    - An auto-sync wrote 38 kg for a carry that had actually run at ~33 kg;
      again corrected by the athlete, not by the system.

    Trigger: a strength-type workout whose description carries at least one
    exercise line with a kg figure and never asks what load was used.

    A session that requests **no** feedback at all is deliberately included
    rather than treated as a separate problem: it is the worse half of the
    pair. The carry incident above is exactly that shape — loads in the
    description, nothing asked back, and the planned figure booked
    unopposed. Scoping the rule to sessions that already ask for an RPE would
    have let it through.

    Out of scope: endurance sessions (the anchor is pace/power), sauna, and
    balance work (the anchor is the S-rating; see the guard below).

    WARNING rather than ERROR: a missing question is worth surfacing before
    the push, but it is not a reason to block a training day.
    """
    findings: list[Finding] = []

    for w in workouts:
        if (w.get("type") or "") in ("Run", "Ride", "VirtualRun", "VirtualRide"):
            continue
        if _is_sauna(w):
            continue
        # Balance work is out of scope even when it carries a load. The
        # perturbation weight there is a tool, not the progression anchor —
        # the S-rating is, and the pool's own rule reads the other way round
        # ("at S4+ go back to 8 kg"). A load the athlete picked differently
        # shows up in the S-value he reports, so the loop is self-correcting
        # and the ask would be noise on every balance push.
        if "balance" in {str(t).lower() for t in (w.get("tags") or [])}:
            continue
        desc = _description(w)
        if not desc:
            continue
        if _matches_any(desc, _LOAD_REPORT_REQUEST):
            continue

        loaded: list[str] = []
        for line in desc.splitlines():
            stripped = line.strip()
            if not stripped or not re.search(r"\d+(?:[.,]\d+)?\s*kg\b", stripped, re.I):
                continue
            # Name is whatever precedes the first colon; good enough to point
            # the coach at the line without re-implementing the parser.
            head = stripped.split(":", 1)[0].strip().lstrip("-*+•‣▪ ")
            if head and len(head) <= 70:
                loaded.append(head)

        if not loaded:
            continue

        findings.append(Finding(
            rule_id="R026",
            severity="WARNING",
            workout=_workout_name(w),
            message=(
                "Loaded exercise(s) without a load-report request: "
                + ", ".join(dict.fromkeys(loaded))
                + " — the description states the target load and asks only for RPE, "
                "so the planned figure will be booked as the executed one."
            ),
            suggestion=(
                "Add the executed load to what the session asks back, e.g. "
                "\"FEEDBACK: RPE je Satz und die gefahrene Last\". The load belongs "
                "in the answer for any exercise whose progression anchor is a weight."
            ),
        ))

    return findings


# A description asks its questions in a trailing block. These start it.
_FEEDBACK_BLOCK_START = re.compile(
    r"^\W*(?:FEEDBACK|FEEDBACK-FRAGE|R(?:Ü|UE)CKMELDUNG|ZUR(?:Ü|UE)CKMELDEN)\b",
    re.IGNORECASE,
)

_KG_FIGURE = re.compile(r"(\d+(?:[.,]\d+)?)\s*kg\b", re.IGNORECASE)


def _kg_figures(text: str) -> set[str]:
    """Normalised kg figures in a chunk of description text.

    `33kg`, `33 kg` and `33,0 kg` are the same load written three ways, and a
    plan mixes all three. Comparing the raw strings would report a mismatch
    that does not exist, so the decimal comma is folded to a point and a
    trailing zero is dropped.
    """
    out: set[str] = set()
    for raw in _KG_FIGURE.findall(text):
        value = raw.replace(",", ".")
        try:
            out.add(f"{float(value):g}")
        except ValueError:  # pragma: no cover - regex guarantees a number
            continue
    return out


def check_feedback_load_matches_prescription(
    workouts: list[dict], ctx: Context
) -> list[Finding]:
    """R029 — a load named in the feedback question must be one the plan prescribes.

    This is the sibling of R026 and catches the other half of the same loop.
    R026 checks that the session asks what was lifted at all. This one checks
    that the question asks about the **right** load.

    The failure mode is an edit that only lands in half the description. A
    load gets revised — a step deferred, a cap applied, an anchor held — the
    exercise line is corrected, and the trailing feedback question keeps
    naming the figure that was there before. Both numbers are then in front of
    the athlete, and the one in the question is the one phrased as a
    statement: "and did the 35 kg feel different left to right" reads as
    settled fact, not as a stale draft.

    What makes it expensive is how the answer comes back. The athlete replies
    with a bare RPE, because that is what the question leads with. Nothing in
    the reply names a load, so the planned figure is booked as the executed
    one — and which planned figure gets booked depends on which line the
    reader trusts. A step that never happened can be recorded as taken, on an
    anchor nobody held, and it looks exactly like a real data point
    afterwards.

    Documented incident: a carry was reset from 35 kg to 33 kg before the
    push (the load step was deferred over a hands-on therapy day), but the
    feedback line of the same description still asked about "die 35 kg". The
    athlete reported "rpe 6" with no load. Only an explicit follow-up
    question established that 33 kg had actually been held; without it, RPE 6
    would have been filed as the reading of the deferred step.

    Trigger: a strength-type workout whose feedback block names a kg figure
    that appears on none of its exercise lines.

    WARNING rather than ERROR, and deliberately so: a feedback question may
    legitimately look forward to a load that is not prescribed today ("melde,
    ob 12,5 kg realistisch wären"). That phrasing is not reliably separable
    from a stale one by pattern, so the rule names the figure and lets the
    coach decide instead of guessing which kind it is.
    """
    findings: list[Finding] = []

    for w in workouts:
        if (w.get("type") or "") in ("Run", "Ride", "VirtualRun", "VirtualRide"):
            continue
        if _is_sauna(w):
            continue
        desc = _description(w)
        if not desc:
            continue

        feedback_lines: list[str] = []
        exercise_lines: list[str] = []
        in_feedback = False
        for line in desc.splitlines():
            stripped = line.strip()
            if _FEEDBACK_BLOCK_START.match(stripped):
                in_feedback = True
                feedback_lines.append(stripped)
                continue
            if in_feedback:
                # A blank line closes the block; anything else continues it,
                # because a multi-line question is written as a list.
                if not stripped:
                    in_feedback = False
                    continue
                feedback_lines.append(stripped)
                continue
            exercise_lines.append(stripped)

        if not feedback_lines:
            continue  # nothing asked back — that is R026's finding, not this one

        asked = _kg_figures("\n".join(feedback_lines))
        if not asked:
            continue
        prescribed = _kg_figures("\n".join(exercise_lines))
        orphans = sorted(asked - prescribed, key=float)
        if not orphans:
            continue

        findings.append(Finding(
            rule_id="R029",
            severity="WARNING",
            workout=_workout_name(w),
            message=(
                "Feedback question names load(s) "
                + ", ".join(f"{v} kg" for v in orphans)
                + " that no exercise line prescribes"
                + (
                    " (prescribed: " + ", ".join(f"{v} kg" for v in sorted(prescribed, key=float)) + ")"
                    if prescribed else " (no load on any exercise line)"
                )
                + " — typically an edit that changed the exercise line and left the "
                "question behind. The athlete answers with a bare RPE, so the wrong "
                "planned figure gets booked as the executed one."
            ),
            suggestion=(
                "Re-read the feedback line against the exercise lines: a load change "
                "is one edit, not two. If the figure is deliberately forward-looking "
                "(asking whether a future load seems realistic), phrase it so it "
                "cannot be read as today's prescription."
            ),
        ))

    return findings


def check_sauna_placement(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R025 — sauna slots must respect their three documented buffers.

    Anchor: `framework/research/sauna-dosis-und-platzierung-endurance.md`.

    A sauna is not a stimulus, so it never needs to be justified as one — but
    it is not free either, and three of its costs are mechanical enough to
    check:

    - **Same day as a quality session.** The evidence-based buffer before the
      next hard session is >= 12 h, which a same-day pairing cannot satisfy
      whichever order they run in. The added fluid loss (0.5-1.0 kg) and
      cardiovascular load land squarely on that session's readiness.
    - **Inside the pre-race window.** The last 48 h before a race are the one
      place where the dehydration cost has no upside: the plasma-volume
      adaptation from a sauna block is retained for weeks, so nothing is won
      by a late exposure.
    - **Without an endurance session on the same day.** Then it is the
      standalone/wellness form, not the post-session adaptation stimulus.
      That is a legitimate use, but it must not be booked as heat
      acclimation - so the finding is INFO, and it says which of the two the
      day actually contains.
    """
    findings: list[Finding] = []
    saunas = [w for w in workouts if _is_sauna(w)]
    if not saunas:
        return findings

    quality = [w for w in workouts if _is_quality(w)]
    endurance = [
        w for w in workouts
        if not _is_sauna(w) and str(w.get("type") or "") in {
            "Run", "VirtualRun", "Ride", "VirtualRide", "Swim", "Rowing"
        }
    ]

    for w in saunas:
        name = _workout_name(w)
        if quality:
            findings.append(Finding(
                rule_id="R025",
                severity=SEVERITY_WARNING,
                workout=name,
                message=(
                    "Sauna on the same day as a quality session "
                    f"(«{_workout_name(quality[0])}») — the documented buffer "
                    "before the next hard session is >= 12 h and cannot be met "
                    "within one day."
                ),
                suggestion=(
                    "Move the sauna to a day whose following day is easy or "
                    "off, or drop it for this day. Fluid loss of 0.5-1.0 kg "
                    "plus cardiovascular load is charged to the quality "
                    "session's readiness."
                ),
            ))
        if ctx.race_days_ahead is not None and ctx.race_days_ahead <= 2:
            findings.append(Finding(
                rule_id="R025",
                severity=SEVERITY_WARNING,
                workout=name,
                message=(
                    f"Sauna {ctx.race_days_ahead} day(s) before a race — the "
                    "last 48 h are a hard lockout."
                ),
                suggestion=(
                    "Remove it. Plasma-volume adaptation from a sauna block is "
                    "retained for at least two weeks, so a late exposure buys "
                    "nothing and costs hydration and sleep."
                ),
            ))
        if not endurance:
            findings.append(Finding(
                rule_id="R025",
                severity=SEVERITY_INFO,
                workout=name,
                message=(
                    "Sauna without an endurance session on the same day — this "
                    "is the standalone/recovery form, not the post-session "
                    "adaptation stimulus."
                ),
                suggestion=(
                    "Legitimate as a sleep/wellbeing measure. Do not book it "
                    "as heat acclimation, and keep 60-90 min between it and "
                    "bedtime."
                ),
            ))
    return findings


# ── R027 — the HR band must match the intensity the pace prescribes ──
# A threshold rep and a race-pace block are different intensities and take
# different HR ceilings. The HM-pace duration-band table is built *downward*
# from race HR, so reusing it on a faster (threshold) block puts the guardrail
# below the intensity the pace corridor actually prescribes.
_R027_THRESHOLD_LABEL_RE = re.compile(r"^\s*-\s*(?:t-?pace|threshold|schwelle|lt2)\b", re.IGNORECASE)
_R027_RACEPACE_LABEL_RE = re.compile(
    r"^\s*-\s*(?:hm-?pace|race-?pace|renntempo|marathon-?pace)\b", re.IGNORECASE
)
_R027_PCT_LTHR_RE = re.compile(r"(\d{2,3})\s*-\s*(\d{2,3})\s*%\s*lthr", re.IGNORECASE)
# LT2 == LTHR == 100 %. A threshold rep has to reach it; a race-pace block
# stays under it. 98 % leaves one bpm of slack at a typical LTHR either way.
_R027_THRESHOLD_CEILING_MIN = 98
_R027_RACEPACE_CEILING_MAX = 98


def check_hr_band_matches_intensity(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R027 — a step's %LTHR ceiling must match the intensity its label names.

    Threshold / T-pace work is prescribed *at* LT2, so its HR ceiling is the
    LTHR itself (~95-100 %). HM- / race-pace work is prescribed *below* LT2,
    with a duration-dependent ceiling derived downward from race HR
    (``framework/research/hm-race-hr-and-training-hr.md``).

    Mixing the two is silent and expensive in both directions:

    * a threshold rep carrying a race-pace ceiling puts the guardrail *below*
      the intensity the pace corridor prescribes — running the correct pace
      then reads as exceeding the plan, and an athlete who obeys the HR band
      instead runs a sub-threshold session that was booked as threshold;
    * a race-pace block carrying a threshold ceiling invites the
      "chase race HR" anti-pattern — the athlete runs *above* race pace to
      reach a HR that needs drift and pre-start arousal to appear.

    Drift incident: 6-minute reps at T-pace were emitted with the 4-8 km
    HM-pace band (92-97 % LTHR ≈ 153-161 bpm at LTHR 166). The athlete caught
    it and asked why the threshold session was capped below his threshold.
    """
    findings: list[Finding] = []
    for w in workouts:
        for line in (w.get("intervals_icu") or "").splitlines():
            band = _R027_PCT_LTHR_RE.search(line)
            if not band:
                continue
            hi_pct = int(band.group(2))
            if _R027_THRESHOLD_LABEL_RE.match(line) and hi_pct < _R027_THRESHOLD_CEILING_MIN:
                findings.append(Finding(
                    rule_id="R027",
                    severity=SEVERITY_WARNING,
                    workout=_workout_name(w),
                    message=(
                        f"Threshold step capped at {hi_pct}% LTHR — a threshold rep is "
                        f"prescribed AT LT2, so the ceiling is the LTHR itself. The guardrail "
                        f"sits below the intensity the pace corridor prescribes."
                    ),
                    suggestion=(
                        "Raise the ceiling to ~95-100% LTHR. The HM-/race-pace duration bands "
                        "are built downward from race HR and do not apply to a faster block."
                    ),
                ))
            elif _R027_RACEPACE_LABEL_RE.match(line) and hi_pct > _R027_RACEPACE_CEILING_MAX:
                findings.append(Finding(
                    rule_id="R027",
                    severity=SEVERITY_WARNING,
                    workout=_workout_name(w),
                    message=(
                        f"Race-pace step capped at {hi_pct}% LTHR — at or above LT2. On a "
                        f"training rep that HR needs cardiac drift and pre-start arousal to "
                        f"appear, so chasing it forces pace above race pace."
                    ),
                    suggestion=(
                        "Use the duration band for the block length (2-4 km ~88-93%, "
                        "4-8 km ~92-96%, 8-12 km ~94-98% LTHR)."
                    ),
                ))
    return findings


_CATCHUP_TYPES = {"WeightTraining", "Workout"}


def check_repeat_session_within_cadence(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R028 - a catch-up block must not re-run what already ran yesterday.

    When a single exercise is dropped from a session, the replacement slot
    tends to get written as a **session** ("the missing item runs in the
    <session name> on <date>"), because a session name is the only thing the
    slot notation can express. The next planning cycle reads that as "a
    <session> runs on <date>" and rebuilds the whole roster - so a block whose
    cadence is every second day runs on consecutive days, at full volume,
    without anybody deciding to. The owed unit was an exercise; the booked unit
    was a session. Nothing in the tag-level due-warnings can see this: they
    answer "did a <tag> session happen", not "which roster items are still
    owed".

    The rule therefore ignores tags and durations and looks at the only thing
    that separates a legitimate catch-up from an accidental repeat: **content
    overlap**. A catch-up carries exactly the items that did *not* run; any
    roster exercise that ran yesterday and is planned again today is the
    signal.

    Deliberately **no keyword exemption.** The failure mode this rule exists
    to catch is a coach writing prose that explains the repeat away
    ("catch-up booking", "cadence is deliberate") - a keyword escape hatch
    would reproduce it exactly. To clear the finding, remove the overlap.

    WARNING, never blocking: an athlete may have a documented reason to train
    a pillar on consecutive days, and the finding names the overlapping
    exercises so that reason can be checked against them.
    """
    if not ctx.recent_activities:
        return []
    try:
        today = datetime.fromisoformat(ctx.target_date).date()
    except ValueError:
        return []
    yesterday = (today - timedelta(days=1)).isoformat()

    # Same helper the specialist history uses, on purpose: two implementations
    # of "which exercises does this description contain" would eventually
    # disagree, and a disagreement about whether a rule fired is worse than no
    # rule. It reads the HAUPTTEIL only, so a warm-up drill that legitimately
    # repeats daily does not count as overlap.
    try:
        from app.graphs.sub_workout_specialist.history_fetcher import (
            _extract_exercises_seen,
        )
    except ImportError:
        return []

    executed: set[str] = set()
    for a in ctx.recent_activities:
        if a.get("date") != yesterday or a.get("type") not in _CATCHUP_TYPES:
            continue
        executed.update(_extract_exercises_seen(a.get("description")))
    if not executed:
        return []

    findings: list[Finding] = []
    for w in workouts:
        if w.get("type") not in _CATCHUP_TYPES:
            continue
        planned = set(_extract_exercises_seen(_description(w)))
        overlap = sorted(planned & executed)
        if not overlap:
            continue
        findings.append(
            Finding(
                rule_id="R028",
                severity=SEVERITY_WARNING,
                workout=_workout_name(w),
                message=(
                    f"repeats {len(overlap)} exercise(s) that already ran on {yesterday}: "
                    + ", ".join(overlap)
                ),
                suggestion=(
                    "If this block is a catch-up for items that did not run, keep only "
                    "those items and drop the overlap - the rest of the roster is not due "
                    "again yet. If the whole session is genuinely due, verify the cadence "
                    "against the last executed date instead of inheriting the slot note, "
                    "and drop the pillar tag when the block no longer covers the pillar."
                ),
            )
        )
    return findings


def check_cue_target_leak(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R030 — no target tokens in the free-text cue of an intervals_icu step.

    intervals.icu parses the WHOLE step line, including the cue after the
    `—` separator. A power, percent or cadence figure written as advice in
    the cue ("if it hurts, back off to 150 W", "Kadenz 85-88 rpm") is read
    as the step's target and overrides the one in the step syntax — the
    athlete's head unit then shows the cue figure for the full step.
    Observed: a 48-min main set pushed as `48m 200W 86rpm — … auf 150 W
    lockern …` arrived on the trainer as 150 W for the whole block.

    Rule: everything after the first `—` / `–` separator must be free of
    watt and rpm tokens (ERROR — observed to override the step target). A
    bare zone token (`Z3` without `HR`/`Pace`) in the cue of a step that
    already has a structural target is a WARNING: it was observed to add a
    stray power-zone target next to the HR target (target-less steps with a
    bare zone are R012's, research Trap G). Percent
    figures in cues were checked against pushed workouts and did not leak,
    so they are not flagged. Write "ease off clearly" instead of a number,
    or put the number into the step syntax itself.
    """
    import re

    SEP_RE = re.compile(r"\s[—–]\s")
    LEAK_RE = re.compile(
        r"\b\d+(?:\s*[-–]\s*\d+)?\s*(?:W|watt)\b"
        r"|\b\d+(?:\s*[-–]\s*\d+)?\s*rpm\b",
        re.IGNORECASE,
    )
    BARE_ZONE_RE = re.compile(r"\bZ[1-7](?:-Z[1-7])?\b(?!\s+(?:HR|Pace))")
    findings = []
    for w in workouts:
        icu = w.get("intervals_icu") or ""
        for raw in icu.split("\n"):
            line = raw.strip()
            if not line.startswith("-"):
                continue
            parts = SEP_RE.split(line, maxsplit=1)
            if len(parts) < 2:
                continue
            m = LEAK_RE.search(parts[1])
            if not m:
                z = BARE_ZONE_RE.search(parts[1])
                # Steps without a structural target are R012's (ERROR) —
                # R030 only covers the stray zone on an otherwise-targeted step.
                has_struct_target = re.search(
                    r"\d+\s*%|\d+\s*W\b|\bZ\d\s+(?:HR|Pace)\b|/km\s*Pace",
                    parts[0], re.IGNORECASE,
                )
                if z and has_struct_target:
                    findings.append(Finding(
                        rule_id="R030",
                        severity=SEVERITY_WARNING,
                        workout=_workout_name(w),
                        message=(
                            f"intervals_icu step `{line[:80]}` carries bare `{z.group(0)}` "
                            f"in its cue text — intervals.icu may read it as a "
                            f"power-zone target."
                        ),
                        suggestion="Write the zone as 'Zn HR' or describe it in words in the cue.",
                    ))
                continue
            findings.append(Finding(
                rule_id="R030",
                severity=SEVERITY_ERROR,
                workout=_workout_name(w),
                message=(
                    f"intervals_icu step `{line[:80]}` carries `{m.group(0)}` in its "
                    f"cue text — intervals.icu parses the whole line and uses it as "
                    f"the step target, overriding the step syntax."
                ),
                suggestion=(
                    "Remove watt / rpm figures from the cue after the `—` "
                    "(say 'ease off clearly' instead of a number), or move the "
                    "figure into the step syntax itself."
                ),
            ))
    return findings


_R031_DOSING_RE = re.compile(r"treadmill_dosing[:\*\s=`]*(hr|pace)\b", re.IGNORECASE)
_R031_PACE_TARGET_RE = re.compile(
    r"(?:\d+:\d{2}(?:\s*-\s*\d+:\d{2})?\s*/\s*(?:km|mi)"  # 5:05/km, 5:00-5:10/km
    r"|\d+(?:-\d+)?\s*%"                                   # 78-82% Pace
    r"|\bZ\d(?:-Z\d)?)"                                     # Z2 Pace
    r"\s*Pace\b",
    re.IGNORECASE,
)
_R031_WARMUP_RE = re.compile(r"^(?:warm-?\s?up|aufw[äa]rm|einlauf|aktivierung|activation)", re.IGNORECASE)
_R031_COOLDOWN_RE = re.compile(r"^(?:cool-?\s?down|abw[äa]rm|auslauf)", re.IGNORECASE)
_R031_REPEAT_HDR_RE = re.compile(r"\b\d+x\s*$", re.IGNORECASE)
_R031_STRIDE_RE = re.compile(r"stride|steigerung|surge", re.IGNORECASE)
_R031_DRILL_RE = re.compile(
    r"\bdrill|\b[abc]-?skip|anfersen|butt\s*kick|high\s*knee|kniehub|"
    r"leg\s*swing|beinpendel|hip\s*flexor|lauf-?abc|carioca|mobili",
    re.IGNORECASE,
)
_R031_RECOVERY_RE = re.compile(
    r"\b(?:easy|jog|trab\w*|recovery|float|pause|rest|erholung|locker)\b", re.IGNORECASE
)
_R031_DISTANCE_RE = re.compile(r"\b\d+(?:[.,]\d+)?\s*km\b(?!\s*/)", re.IGNORECASE)
_R031_CUE_SEP_RE = re.compile(r"\s[—–]\s")
_R031_BELT_KMH_RE = re.compile(r"\b\d{1,2}(?:[.,]\d+)?\s*km/h\b", re.IGNORECASE)
_R031_HR_TARGET_RE = re.compile(
    r"\d+(?:-\d+)?\s*%\s*(?:LTHR|HR)\b|\bZ\d(?:-Z\d)?\s+HR\b", re.IGNORECASE
)


def _is_belt_run(w: dict) -> bool:
    """Run/VirtualRun on a treadmill (shared shoe-advisor definition)."""
    from app.graphs.shoe_advisor import _is_treadmill
    return (w.get("type") or "") in ("Run", "VirtualRun") and _is_treadmill(w)


def check_treadmill_pace_dosing(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R031 — treadmill main steps are dosed by belt speed when the athlete opts in.

    Opt-in via the machine-readable key in ``config/athlete_status.md``
    (same file and parse style as ``stride_block_order`` / ``impact_streak_max``,
    because that is the config file loaded into the validator Context)::

        treadmill_dosing: pace      # default: hr (rule silent)

    Framework default (key absent or ``hr``): a belt session is dosed by HR,
    because an unverified belt speed is not a trustworthy target. An athlete
    whose belt speed has been verified (e.g. an under-load test) can switch to
    ``pace``: the belt is then dosed at the outdoor target pace and HR is only a
    yielding guard. Without a mechanical gate the endurance specialist falls
    back to the generic HR-dosed belt steps, against the configured preference.

    Checked: every Run on a treadmill (``surface: treadmill`` or ``indoor``,
    shared ``_is_treadmill`` helper). Main work steps — >= 60 s or a km
    distance, outside warm-up / cool-down / stride blocks, not drills, not
    recovery jogs inside a repeat block — must be dosed by pace. Canonical form: an explicit **belt speed in km/h** anywhere on the
    step line, cue included (``- Steady 29m — belt 11.8 km/h fixed; …``), with
    **no** watch target. A watch pace target (``5:05/km Pace``) is still
    accepted for backward compatibility, but it makes the watch alarm against
    its own treadmill pace estimate, which is stride-derived and unreliable on
    a belt — the belt setting is the control, not a watch target.

    ERROR when a main step
    - carries an HR target in the step syntax (``% LTHR``, ``% HR``, ``Zn HR``)
      — regardless of any km/h figure: the watch then steers by HR, which is
      HR dosing; HR belongs in the cue as a yielding cap, not as the target;
    - carries neither a km/h belt speed nor a pace target;
    - is ``press lap`` at a fixed belt speed (a fixed-speed step has a known
      duration; ``press lap`` belongs to warm-up and cool-down only).
    """
    m = _R031_DOSING_RE.search(ctx.athlete_status or "")
    if not m or m.group(1).lower() != "pace":
        return []

    findings: list[Finding] = []
    for w in workouts:
        if not _is_belt_run(w):
            continue
        section = "main"
        for raw in (w.get("intervals_icu") or "").split("\n"):
            line = raw.strip()
            if not line:
                continue
            if not line.startswith("-"):
                if _R031_WARMUP_RE.match(line):
                    section = "warmup"
                elif _R031_COOLDOWN_RE.match(line):
                    section = "cooldown"
                elif _R031_REPEAT_HDR_RE.search(line):
                    section = "strides" if _R031_STRIDE_RE.search(line) else "repeat"
                else:
                    section = "main"
                continue
            if section in ("warmup", "cooldown", "strides"):
                continue
            content = line.lstrip("-").strip()
            step = _R031_CUE_SEP_RE.split(content, maxsplit=1)[0]
            if (
                _R031_WARMUP_RE.match(step)
                or _R031_COOLDOWN_RE.match(step)
                or _R031_STRIDE_RE.search(step)
                or _R031_DRILL_RE.search(step)
            ):
                continue
            if section == "repeat" and _R031_RECOVERY_RE.search(step):
                continue
            if _LAP_PRESS_RE.search(step):
                # A main step at a fixed belt speed has a known duration: the
                # timer ends it, not the athlete. `press lap` there is the
                # wrong escape from the HR-target error above (19.11.2026: a
                # 14-min steady step became `press lap` after R031 rejected
                # its `% LTHR` target).
                if _R031_BELT_KMH_RE.search(content):
                    findings.append(Finding(
                        rule_id="R031",
                        severity=SEVERITY_ERROR,
                        workout=_workout_name(w),
                        message=(
                            f"Treadmill main step `{step[:80]}` is `press lap` "
                            f"at a fixed belt speed; a fixed-speed main step "
                            f"has a known duration and ends on the timer."
                        ),
                        suggestion=(
                            "Write it as a timed step without any watch target "
                            "(`- Steady 14m — belt 11.0 km/h fixed; …`). A belt "
                            "step without target is the canonical form and "
                            "passes R012; `press lap` stays for warm-up and "
                            "cool-down only."
                        ),
                    ))
                continue
            if _step_duration_seconds(step) < 60 and not _R031_DISTANCE_RE.search(step):
                continue
            hr_target = _R031_HR_TARGET_RE.search(step)
            if not hr_target and (
                _R031_BELT_KMH_RE.search(content) or _R031_PACE_TARGET_RE.search(step)
            ):
                continue
            if hr_target:
                problem = (
                    f"carries the HR target `{hr_target.group(0)}` — that doses "
                    f"the belt by HR"
                )
            else:
                problem = "has neither a belt speed (km/h) nor a pace target"
            findings.append(Finding(
                rule_id="R031",
                severity=SEVERITY_ERROR,
                workout=_workout_name(w),
                message=(
                    f"Treadmill main step `{step[:80]}` {problem}; config sets "
                    f"treadmill_dosing: pace, so belt sessions are dosed by the "
                    f"belt speed."
                ),
                suggestion=(
                    "Drop the watch target and put the belt speed at the outdoor "
                    "target pace into the step (`- Steady 29m — belt 11.8 km/h "
                    "fixed; …`). The step then carries no watch target at all; "
                    "that is the canonical form, R012 accepts it, and it is "
                    "not a reason to turn the step into `press lap` (no uplift for the missing air resistance, grade "
                    "per the specialist's treadmill rule). HR stays only in the "
                    "cue as a yielding cap (~+5-8 bpm indoors; breathing binds). "
                    "No bare `Zn` label either — intervals.icu reads it as a "
                    "power zone (R012)."
                ),
            ))
    return findings


# R032 — run-free day: the easy cross-training decision is explicit and admissible
_R032_ENDURANCE_TYPES = {
    "Run", "VirtualRun", "TrailRun", "Ride", "VirtualRide", "GravelRide",
    "MountainBikeRide", "EBikeRide", "Swim", "OpenWaterSwim", "Rowing",
    "VirtualRow", "Elliptical", "NordicSki", "InlineSkate",
}
R032_REASON_CLASSES = (
    "rest-day",          # a genuine rest day is due
    "legs-reserved",     # legs must stay untouched before a named session
    "time-budget",       # the athlete's time window is spent
    "readiness",         # readiness says stop (red flag)
    "injury",            # an injury limiter on the cross-training modality itself
    "athlete-declined",  # the athlete declined the block
)
_R032_MARKER_RE = re.compile(r"\[cross-training:\s*([a-z-]+)", re.IGNORECASE)


def check_cross_training_decision(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R032 — a run-free day names WHY it carries no easy aerobic block.

    The planner contract (`agents/planner.md` → "Run-free day") requires an
    explicit decision on an easy, impact-free cross-training block whenever
    a day carries no run. Free text cannot tell a load reason from a
    convenient one: "the other session is the day's load" reads like a load
    argument, passes a semantic review as INFO, and silently removes the
    athlete's impact-free volume. Observed: a gym-hall day shipped without
    the bike on exactly that sentence; the athlete had to ask why.

    Rule: a non-empty plan without any endurance workout must carry a
    marker `[cross-training: <class>]` in a workout's `focus`,
    `coaching_notes` or `description`, with `<class>` from
    `R032_REASON_CLASSES`. Missing marker or an unknown class → WARNING.
    An empty plan is a rest day and is not checked.
    """
    if not workouts:
        return []
    if any((w.get("type") or "") in _R032_ENDURANCE_TYPES for w in workouts):
        return []
    # A push made only of balance units is the daily supplement (auto-balance,
    # or the manual `get_balance_rotation.py | push_workouts.py` pipe), not
    # the day's plan: the cross-training decision belongs to the main push,
    # which this validator run cannot see.
    if all("balance" in (w.get("tags") or []) for w in workouts):
        return []
    classes = []
    for w in workouts:
        for key in ("focus", "coaching_notes", "description"):
            classes += [m.lower() for m in _R032_MARKER_RE.findall(w.get(key) or "")]
    valid = ", ".join(R032_REASON_CLASSES)
    if not classes:
        return [Finding(
            rule_id="R032",
            severity="WARNING",
            workout="(day)",
            message="Run-free day without an easy cross-training block and without "
                    "an explicit, classified reason for leaving it out.",
            suggestion="Add an easy impact-free aerobic block, or state the reason as "
                       f"`[cross-training: <class>]` with one of: {valid}. "
                       "'Another session is the day's load' is not a class.",
        )]
    bad = [c for c in classes if c not in R032_REASON_CLASSES]
    if bad and len(bad) == len(classes):
        return [Finding(
            rule_id="R032",
            severity="WARNING",
            workout="(day)",
            message=f"Cross-training marker with non-admissible reason class: {', '.join(bad)}.",
            suggestion=f"Use one of: {valid} — or plan the easy block.",
        )]
    return []


# ─────────────── R033 / R034 / R035 — load progression ───────────────
# Evidence status and parameters: research/load-management-groin-overuse-runners.md.
# R033 is the only rule with a (cohort) evidence base and never blocks.
# R034 / R035 are athlete decisions, opt-in via config/athlete_status.md;
# their parameters are working assumptions, and ERROR is legitimate only
# because the athlete chose it (`*_severity: error`).

_RUN_TYPES = {"Run", "VirtualRun", "TrailRun"}
_R033_ACK_RE = re.compile(r"\[spike(?:-ok)?:\s*\S[^\]]*\]", re.IGNORECASE)


def _planned_runs(workouts: list[dict], ctx: Context) -> list[dict]:
    """Planned runs, stamped with the plan date (planned JSON carries none)."""
    return [
        {**w, "date": ctx.target_date}
        for w in workouts
        if (w.get("type") or "") in _RUN_TYPES
    ]


def check_session_spike_vs_30d_longest(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R033 — a single run above 1.10x the longest run of the last 30 days.

    The unit is the single session, not the week. Convention taken from the
    bin edge of a prospective running cohort (all overuse injuries, no groin
    statement; authors suggest a cut-off *below* 10 %), so: WARNING at most,
    never ERROR, and a run under the threshold is not thereby cleared.
    INFO when the plan documents the step as `[spike-ok: <reason>]`, for a
    race, and when there was no run in 30 days (no baseline). Distance is
    used when plan and history both carry it, otherwise duration (a proxy,
    said so in the message). Switch: `session_spike_warn_pct` (default 10;
    empty = off). Wochen-Ratios are deliberately not checked.
    """
    rules = parse_load_rules(ctx.athlete_status)
    pct = rules["session_spike_warn_pct"]
    if pct is None:
        return []
    runs = _planned_runs(workouts, ctx)
    if not runs:
        return []
    try:
        today = date.fromisoformat(ctx.target_date)
    except (TypeError, ValueError):
        return []
    ref = longest_run_30d(ctx.recent_activities or [], today)
    findings: list[Finding] = []
    for w in runs:
        name = _workout_name(w)
        if ref is None:
            findings.append(Finding(
                rule_id="R033", severity=SEVERITY_INFO, workout=name,
                message="No run in the last 30 days — no baseline for the "
                        "single-session check (re-entry: step by symptom response, "
                        "not by percentage).",
            ))
            continue
        spike = session_spike(w, ref, pct)
        if spike is None:
            continue
        notes = f"{w.get('coaching_notes') or ''} {w.get('description') or ''}"
        if is_race(w):
            sev, tail = SEVERITY_INFO, " Race — informational."
        elif _R033_ACK_RE.search(notes):
            sev, tail = SEVERITY_INFO, " Step documented in the plan."
        else:
            sev, tail = SEVERITY_WARNING, ""
        findings.append(Finding(
            rule_id="R033", severity=sev, workout=name,
            message=(
                f"Run is {spike['ratio']:.2f}x the longest run of the last 30 days "
                f"({spike['value']:.0f} vs {spike['reference']:.0f}, "
                f"{spike['measure']}; reference {spike['reference_date']}), "
                f"band {spike['band']}.{tail}"
            ),
            suggestion=(
                f"Threshold {pct:g} % is a convention (cohort bin edge, all overuse "
                "injuries, no groin statement; the authors suggest staying below "
                "10 %) — a run under it is not thereby cleared. Shorten toward the "
                "30-day maximum, or document the step in the run's coaching_notes "
                "as `[spike-ok: <reason>]`."
            ),
        ))
    return findings


def check_quality_run_density(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R034 — quality-run density: max per rolling 7 days and minimum spacing.

    Athlete decision (opt-in: fires only with `quality_runs_max_7d` in
    `config/athlete_status.md`); the parameters are working assumptions with
    no prevention evidence either way. Quality run = threshold class and
    harder, race, and a long run embedding >= 15 min race-pace / threshold
    work (`long_run_quality_mode`: block | all | none) — one definition
    shared with the deload gate (`app/utils/load_progression.py`,
    `training_paradigms.md` -> Quality run). Severity from
    `quality_density_severity` (warning | error).
    """
    rules = parse_load_rules(ctx.athlete_status)
    max7 = rules["quality_runs_max_7d"]
    if not max7:
        return []
    mode = rules["long_run_quality_mode"]
    planned_q = [w for w in _planned_runs(workouts, ctx) if is_quality_run(w, mode)]
    if not planned_q:
        return []
    try:
        today = date.fromisoformat(ctx.target_date)
    except (TypeError, ValueError):
        return []
    result = quality_density(
        planned_q, ctx.recent_activities or [], today,
        max_7d=max7, min_spacing_h=rules["quality_min_spacing_h"], long_run_mode=mode,
    )
    if not result["violations"]:
        return []
    sev = SEVERITY_ERROR if rules["quality_density_severity"] == "error" else SEVERITY_WARNING
    return [Finding(
        rule_id="R034", severity=sev, workout=_workout_name(planned_q[0]),
        message="Quality-run density: " + "; ".join(result["violations"]) + ".",
        suggestion=(
            f"Athlete rule: at most {max7} quality runs per rolling 7 days, at "
            f"least {rules['quality_min_spacing_h']:g} h apart (a decision, not an "
            "evidence-based threshold). Make today an easy/Z2 run or a "
            "non-impact session and defer the quality run to a named slot."
        ),
    )]


def check_deload_due(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R035 — a calendar deload is due, but a quality run / long run is planned.

    Athlete decision (opt-in via `deload_every_n_weeks`); 3:1 rhythm and the
    reduction (`deload_reduction_pct`, default 30) are working assumptions.
    Uses the same `compute_deload_due` as the context field `deloadDue`.
    Silent when a recovery-week block is active (the week is already
    declared). A quality run or any long run in the due week without that
    block fires with `deload_severity` (warning | error).
    """
    rules = parse_load_rules(ctx.athlete_status)
    every = rules["deload_every_n_weeks"]
    if not every:
        return []
    try:
        today = date.fromisoformat(ctx.target_date)
    except (TypeError, ValueError):
        return []
    heavy = [
        w for w in _planned_runs(workouts, ctx)
        if is_quality_run(w, "all")
    ]
    if not heavy:
        return []
    activities = ctx.load_history_activities or ctx.recent_activities or []
    state = parse_recovery_week(ctx.athlete_status)
    due = compute_deload_due(
        activities, today,
        every_n_weeks=every,
        reduction_pct=rules["deload_reduction_pct"],
        deload_state=state,
        history_start=today - timedelta(days=70 if ctx.load_history_activities else 28),
    )
    if not due["due"] or recovery_block_active(state, today):
        return []
    sev = SEVERITY_ERROR if rules["deload_severity"] == "error" else SEVERITY_WARNING
    return [Finding(
        rule_id="R035", severity=sev, workout=_workout_name(heavy[0]),
        message=(
            f"Calendar deload due: {due['weeks_since_last_reduction']} build weeks in a "
            f"row (athlete rhythm: a deload after {every}); this week has no "
            f"recovery-week block but plans a quality run / long run."
        ),
        suggestion=(
            f"Set the recovery-week block in athlete_status.md and hold the week's "
            f"run volume at <= {due['reduction_threshold_pct']} % of the previous "
            "3-week mean (convention, no injury evidence), or replace this run by "
            "an easy/Z2 session. A week that reaches that mark for any reason "
            "(illness, travel) also counts as the deload."
        ),
    )]


def check_ride_easy_watt_floor(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R036 — easy/Z2 ride main steps below the athlete's configured watt floor.

    Opt-in via ``ride_z2_floor_w`` in ``config/athlete_status.md`` (the
    athlete's lowest Z2 step in watts; absent/empty = rule off). The step
    levels (lower / mid / upper) are chosen by the endurance specialist from
    a documented list, but a watt figure that drifted into the briefing
    (an earlier session's number, a planner remark) can pull the prescription
    under the floor without any decision behind it. Checks the ``Main``
    section only — warm-up and cool-down legitimately sit below the floor —
    and only on rides without the ``intervals`` tag. Severity from
    ``ride_z2_floor_severity`` (warning | error, default error: the floor is
    an athlete decision).
    """
    text = ctx.athlete_status or ""
    m = re.search(r"^\s*ride_z2_floor_w:\s*(\d+)", text, re.MULTILINE)
    if not m:
        return []
    floor = int(m.group(1))
    sm = re.search(r"^\s*ride_z2_floor_severity:\s*(warning|error)", text, re.MULTILINE)
    sev = SEVERITY_WARNING if sm and sm.group(1) == "warning" else SEVERITY_ERROR
    findings: list[Finding] = []
    for w in workouts:
        if w.get("type") not in ("Ride", "VirtualRide"):
            continue
        if "intervals" in (w.get("tags") or []):
            continue
        in_main = False
        low: list[int] = []
        for line in (w.get("intervals_icu") or "").splitlines():
            head = line.strip().lower()
            if head in ("main", "main set"):
                in_main = True
                continue
            if head in ("warmup", "warm-up", "cooldown", "cool-down") or head.startswith("cooldown") or head.startswith("cool-down"):
                in_main = False
                continue
            if in_main and line.lstrip().startswith("-"):
                for watt in re.findall(r"(\d{2,3})\s*W\b", line):
                    if int(watt) < floor:
                        low.append(int(watt))
        if low:
            findings.append(Finding(
                rule_id="R036", severity=sev, workout=_workout_name(w),
                message=(
                    f"Easy ride main step(s) at {min(low)} W, below the configured "
                    f"Z2 floor of {floor} W (ride_z2_floor_w)."
                ),
                suggestion=(
                    f"Lowest Z2 step is {floor} W — take the level from the "
                    "athlete's Z2-band list, not from an earlier session's watts."
                ),
            ))
    return findings


_DESC_BUDGET_DEFAULT = 1200
_DESC_LINE_BUDGET = 220


def check_description_budget(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R037 — non-endurance description longer than its reading budget.

    The description is read mid-session, on a phone or watch, and gets
    skimmed; the line that differs from last time (a new load, a stop
    criterion) is what a skim drops. Rationale belongs in ``focus``. Past
    the budget the rationale has leaked in (framework/CLAUDE.md → "Workout
    descriptions are execution aids"). Budget from ``description_max_chars``
    in ``config/athlete_status.md`` (default 1200, ``0`` = off); single lines
    over ~220 characters are named in the finding. WARNING, never blocking:
    a first exposure of a new exercise may legitimately need the space.
    Endurance sessions are skipped — their text is the ``intervals_icu``
    step list, governed by R011–R031.
    """
    m = re.search(r"^\s*description_max_chars:\s*(\d+)", ctx.athlete_status or "", re.MULTILINE)
    budget = int(m.group(1)) if m else _DESC_BUDGET_DEFAULT
    if budget <= 0:
        return []
    findings: list[Finding] = []
    for w in workouts:
        if (w.get("type") or "") in ("Run", "Ride", "VirtualRun", "VirtualRide"):
            continue
        desc = w.get("description") or ""
        long_lines = [ln.strip() for ln in desc.splitlines() if len(ln.strip()) > _DESC_LINE_BUDGET]
        if len(desc) <= budget and not long_lines:
            continue
        parts = []
        if len(desc) > budget:
            parts.append(f"{len(desc)} characters (budget {budget})")
        if long_lines:
            parts.append(
                f"{len(long_lines)} line(s) over {_DESC_LINE_BUDGET} characters, "
                f"first: '{long_lines[0][:60]}…'"
            )
        findings.append(Finding(
            rule_id="R037",
            severity=SEVERITY_WARNING,
            workout=_workout_name(w),
            message="Description over its reading budget: " + "; ".join(parts) + ".",
            suggestion=(
                "One line per known exercise (dose | RPE or target | stop), gate and "
                "warm-up one line each, step-by-step only for today's new exercise; "
                "move rationale, history and exclusions into focus or the chat."
            ),
        ))
    return findings


_ENDURANCE_TYPES = {"Run", "VirtualRun", "TrailRun", "Ride", "VirtualRide"}
_R038_ACK_RE = re.compile(r"\[double-ok:\s*\S[^\]]*\]", re.IGNORECASE)


def _is_structured_hard(w: dict) -> bool:
    """Structured Z4+ endurance session: ``intervals`` tag or a Z4+ step target."""
    if (w.get("type") or "") not in _ENDURANCE_TYPES:
        return False
    tags = [str(t).lower() for t in (w.get("tags") or [])]
    return "intervals" in tags or bool(HARD_SIGNATURE_RE.search(w.get("intervals_icu") or ""))


def check_same_day_hard_double(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R038 — two structured Z4+ sessions on the same day.

    The two weekly stimuli go on separate days (framework/CLAUDE.md →
    "Weekly outlook"); R017 caps the rolling week per system but not two hard
    sessions across systems on one day (run intervals + ride VO2max). A
    structured Z4+ session = Run/Ride with the ``intervals`` tag or a Z4+ step
    target (same signature as R017/R034). WARNING; INFO when a session's
    ``coaching_notes`` documents the double as ``[double-ok: <reason>]``
    (e.g. a deliberate race simulation).
    """
    hard = [w for w in workouts if _is_structured_hard(w)]
    if len(hard) < 2:
        return []
    acked = any(_R038_ACK_RE.search(str(w.get("coaching_notes") or "")) for w in hard)
    names = " + ".join(_workout_name(w) for w in hard)
    return [Finding(
        rule_id="R038",
        severity=SEVERITY_INFO if acked else SEVERITY_WARNING,
        workout=names,
        message=(
            f"{len(hard)} structured Z4+ sessions on the same day"
            + (" — documented as [double-ok]." if acked else
               " — the weekly stimuli belong on separate days.")
        ),
        suggestion=(
            "Keep the one the weekly strategy names next and make the other an "
            "easy/Z2 session, or defer it to a named slot in the ledger. A "
            "deliberate double goes into coaching_notes as `[double-ok: <reason>]`."
        ),
    )]


_RPE_RE = re.compile(r"\bRPE\b", re.IGNORECASE)
_SECTION_HEADER_RE = re.compile(r"^\W*(WARM[-\s]?UP|AUFW(?:Ä|AE)RM\w*|COOL[-\s]?DOWN|MAIN|HAUPTTEIL)\b", re.IGNORECASE)


def check_kg_line_without_rpe(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R039 — a loaded exercise line (kg figure) without an RPE target.

    A kg figure is a target until the athlete reports it (R026); the RPE on
    the same line is what lets the next session tell "load was right" from
    "load was luck" (``agents/specialist-ninja.md`` / ``specialist-complementary.md``
    → Target RPE). Checks the MAIN part of non-endurance descriptions;
    warm-up and cool-down lines and the trailing feedback block are skipped.
    Unloaded holds carry no kg and are never hit. WARNING.
    """
    findings: list[Finding] = []
    for w in workouts:
        if (w.get("type") or "") in _ENDURANCE_TYPES:
            continue
        section = "main"
        missing: list[str] = []
        for raw in (w.get("description") or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            if _FEEDBACK_BLOCK_START.match(line):
                break
            hm = _SECTION_HEADER_RE.match(line)
            if hm:
                head = hm.group(1).upper()
                section = "main" if head.startswith(("MAIN", "HAUPT")) else "aux"
                continue
            if section != "main" or not _KG_FIGURE.search(line) or _RPE_RE.search(line):
                continue
            missing.append(line.split(":", 1)[0].strip()[:40])
        if missing:
            findings.append(Finding(
                rule_id="R039",
                severity=SEVERITY_WARNING,
                workout=_workout_name(w),
                message=(
                    f"{len(missing)} loaded line(s) without an RPE target: "
                    + ", ".join(missing[:5]) + "."
                ),
                suggestion=(
                    "Add `| RPE X-Y` to every line with a kg figure "
                    "(`Name: sets×reps @ load | RPE | cue`)."
                ),
            ))
    return findings


_STEP_HR_TARGET_RE = re.compile(
    r"\bZ\d(?:-Z\d)?\s+HR\b|\d+(?:-\d+)?\s*%\s*(?:LTHR|HR)\b|\d+(?:-\d+)?\s*bpm\b",
    re.IGNORECASE,
)
_STRIDE_LABEL_RE = re.compile(r"stride|steigerung|surge|sprint|spike", re.IGNORECASE)


def check_short_step_hr_target(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R040 — HR target on a run step shorter than 60 s or on a stride.

    Heart rate lags a short effort by tens of seconds: on a stride or a
    < 60 s rep the watch alarm fires on the recovery, not the rep, and pulls
    the athlete off the intended effort. Short steps carry label and duration
    only, the effort in words after the ``—`` (``agents/specialist-endurance.md``
    → HR target syntax, Strides). R012 checks for missing targets; this is
    the superfluous one. Only the step part before the ``—`` cue is read.
    WARNING.
    """
    findings: list[Finding] = []
    for w in workouts:
        if (w.get("type") or "") not in {"Run", "VirtualRun", "TrailRun"}:
            continue
        hits: list[str] = []
        for raw in (w.get("intervals_icu") or "").splitlines():
            line = raw.strip()
            if not line.startswith("-"):
                continue
            step = re.split(r"\s[—–]\s|\s--\s", line, maxsplit=1)[0]
            if not _STEP_HR_TARGET_RE.search(step):
                continue
            secs = _step_duration_seconds(step)
            if _STRIDE_LABEL_RE.search(step) or 0 < secs < 60:
                hits.append(step.lstrip("- ").strip())
        if hits:
            findings.append(Finding(
                rule_id="R040",
                severity=SEVERITY_WARNING,
                workout=_workout_name(w),
                message=(
                    f"HR target on {len(hits)} short/stride step(s): "
                    + "; ".join(f"'{h}'" for h in hits[:3]) + "."
                ),
                suggestion=(
                    "Drop the HR target: `- Stride 20s — <effort in words>`. "
                    "Steps ≥ 60 s keep their % LTHR target."
                ),
            ))
    return findings


_PAP_LOCK_RE = re.compile(
    r"\bPAP\b[-\s]*(?:lock|locked|sperre|gesperrt|rule|regel|block|inhibition|hemmung)"
    r"|(?:lock(?:ed)?|sperre|gesperrt|verboten|no\s+heavy\s+eccentric|"
    r"keine\s+schwere[n]?\s+exzentrik)[^\n.]{0,60}\bPAP\b"
    r"|\(\s*PAP\s*\)",
    re.IGNORECASE,
)
_LEDGER_QUALITY_RE = re.compile(
    r"\bquality\b|\binterval|\bthreshold\b|\bschwelle|\bvo2\s*max\b|\btempo\b|"
    r"race[-\s]?pace|renntempo|\brace\b|\bwettkampf|"
    r"\d+\s*[x×]\s*\d+(?:[.,]\d+)?\s*(?:min|m|s|km)\b",
    re.IGNORECASE,
)


def _is_quality_session(w: dict) -> bool:
    return _is_quality(w) or _is_structured_hard(w) or is_quality_run(w, "block")


def check_pap_lock_trigger(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R041 — a PAP lock without a quality session today or tomorrow.

    The PAP rule (no heavy eccentric before a quality session) is
    conditional: an active block cites a current trigger, and for PAP that
    is a quality session today or tomorrow (framework/CLAUDE.md → Presenting
    the plan, "Active blocks"). A lock without one silently drops strength
    work. Fires when any of today's workouts names a PAP lock in ``focus``,
    ``coaching_notes`` or ``description`` while neither today's plan, nor
    tomorrow's planned workouts on the calendar, nor tomorrow's row in the
    slot ledger (``competition_plan.md``) holds a quality session. Plans are
    made same-day, so a quality decided for tomorrow belongs in the ledger.
    WARNING.
    """
    texts = [
        f"{w.get('focus') or ''}\n{w.get('coaching_notes') or ''}\n{w.get('description') or ''}"
        for w in workouts
    ]
    lock_w = next((w for w, t in zip(workouts, texts) if _PAP_LOCK_RE.search(t)), None)
    if lock_w is None:
        return []
    if any(_is_quality_session(w) for w in workouts):
        return []
    if any(_is_quality_session(w) for w in ctx.tomorrow_workouts or []):
        return []
    try:
        today = date.fromisoformat(ctx.target_date)
    except (TypeError, ValueError):
        return []
    from app.analytics.slot_ledger import ledger_rows
    row = ledger_rows(ctx.competition_plan or "", today, horizon_days=1).get(today + timedelta(days=1), "")
    if _LEDGER_QUALITY_RE.search(row):
        return []
    seen = "calendar and ledger" if ctx.tomorrow_workouts is not None else "ledger (calendar not fetched)"
    return [Finding(
        rule_id="R041",
        severity=SEVERITY_WARNING,
        workout=_workout_name(lock_w),
        message=(
            "PAP lock without a quality session today or tomorrow "
            f"(checked today's plan, tomorrow's {seen})."
        ),
        suggestion=(
            "Drop the PAP lock and plan the strength work, or book tomorrow's "
            "quality in the slot ledger (competition_plan.md) if it is decided."
        ),
    )]


# Marker the push appends to coach-generated events (`[coach-gear:…]`,
# `[coach-plan:…]`, scripts/push_workouts.py) — such an event is the coach's
# own earlier plan, never an external session.
_COACH_EVENT_MARKER = "[coach-"


def _coverage_entry_matches(entry: dict, name: str, tags: list[str]) -> bool:
    """True when an external session (name + tags) satisfies a coverage entry.

    ``match`` (regex, case-insensitive search on the name) and ``tags_any``
    are both optional but combine with AND; an entry carries at least one.
    """
    rx = entry.get("_match_re")
    if rx is not None and not rx.search(name or ""):
        return False
    tags_any = entry.get("tags_any") or []
    if tags_any and not ({str(t).lower() for t in tags or []} & set(tags_any)):
        return False
    return True


def check_external_coverage(workouts: list[dict], ctx: Context) -> list[Finding]:
    """R042 — an external session on the same day already covers a planned block.

    Real incident: a core block and a shoulder-mobility block were planned
    on a day whose evening physio class and gym-hall session already carry
    both stimuli. The athlete config stated it in prose; the planner did not
    apply it. This is the deterministic net.

    Config: ``config/external_coverage.json`` → ``sessions`` — a list of
    ``{"match": "<regex on the session name>", "tags_any": [...],
    "covers": [<planned-workout tags>], "workout_match": "<regex>",
    "label": "..."}``. ``match`` and ``tags_any`` identify the external
    session (AND, at least one of them); ``covers`` lists the planned-workout
    tags it already delivers; the optional ``workout_match`` narrows the
    planned workouts to those whose name matches (e.g. only shoulder
    mobility, not every ``mobility`` block). Empty / missing = rule off.

    External sessions on ``target_date``: (1) calendar WORKOUT events not
    produced by this plan — events whose name equals a planned workout's
    name without ``id`` (re-push) and events carrying a ``[coach-`` push marker are
    skipped; (2) agenda-feed appointments (``upcomingAppointments``), matched
    by title, their ``categories`` (lower-cased) count as tags. A planned
    workout that carries an ``id`` is already in the calendar and does not
    count as a re-push: its same-named event stays an external session. A planned
    workout is a hit when one of its tags is in ``covers``, unless it matches
    the entry itself (the coach's own blocker for that external session).
    WARNING, never blocking.
    """
    entries = ctx.external_coverage or []
    if not entries:
        return []
    # Only coach-created workouts (no ``id``) identify a re-push of the same
    # event. A planned workout carrying an ``id`` already lives in the
    # calendar (e.g. a hall event from sync_hall_events.py, kept in the push
    # array so push_workouts does not delete it) and is the external session.
    planned_names = {
        (w.get("name") or "").strip().casefold() for w in workouts if not w.get("id")
    }
    planned_names.discard("")
    sessions: list[tuple[str, list[str], str]] = []
    for e in ctx.day_calendar_events or []:
        name = (e.get("name") or "").strip()
        if name.casefold() in planned_names:
            continue
        if _COACH_EVENT_MARKER in (e.get("description") or ""):
            continue
        sessions.append((name, [str(t) for t in e.get("tags") or []], "calendar"))
    for a in ctx.day_appointments or []:
        sessions.append((
            (a.get("title") or "").strip(),
            [str(c).lower() for c in a.get("categories") or []],
            "agenda",
        ))
    if not sessions:
        return []

    findings: list[Finding] = []
    for w in workouts:
        w_name = w.get("name") or ""
        w_tags = {str(t).lower() for t in w.get("tags") or []}
        if not w_tags:
            continue
        hits: dict[str, list[str]] = {}
        for entry in entries:
            covered = w_tags & set(entry.get("covers") or [])
            if not covered:
                continue
            wrx = entry.get("_workout_match_re")
            if wrx is not None and not wrx.search(w_name):
                continue
            if _coverage_entry_matches(entry, w_name, list(w_tags)):
                continue
            for name, tags, source in sessions:
                if not _coverage_entry_matches(entry, name, tags):
                    continue
                label = entry.get("label") or name or "(unnamed)"
                key = f"{label} ({source}: '{name}')"
                for tag in sorted(covered):
                    if key not in hits.setdefault(tag, []):
                        hits[tag].append(key)
        if hits:
            parts = [f"'{tag}' by {', '.join(srcs)}" for tag, srcs in sorted(hits.items())]
            findings.append(Finding(
                rule_id="R042",
                severity=SEVERITY_WARNING,
                workout=_workout_name(w),
                message="External session today already covers " + "; ".join(parts) + ".",
                suggestion=(
                    "Drop the block or move it to a day without that session "
                    "(see the coverage note in athlete_static.md); keep it only "
                    "with a named reason in coaching_notes."
                ),
            ))
    return findings


RULES: list[tuple[str, Callable[[list[dict], Context], list[Finding]]]] = [
    ("R001", check_reps_ceiling),
    ("R002", check_injury_locks),
    ("R003", check_surface_required),
    ("R004", check_glute_doms),
    ("R005", check_achilles_plyo_surface),
    ("R006", check_lthr_settings_drift),
    ("R007", check_pillar_rotation),
    ("R008", check_intervals_lthr_format),
    ("R009", check_hr_range_consistency),
    ("R010", check_easy_hr_ceiling),
    ("R011", check_intervals_duration_sanity),
    ("R012", check_intervals_step_targets),
    ("R013", check_intervals_repeat_block_adjacency),
    ("R014", check_easy_run_conservatism),
    ("R015", check_intervals_repeat_press_lap),
    ("R016", check_exercise_regression),
    ("R017", check_weekly_hardreize_cap),
    ("R018", check_duration_plausibility),
    ("R019", check_quality_warmup_priming),
    ("R020", check_run_hr_zone_target),
    ("R021", check_stride_block_order),
    ("R022", check_impact_day_streak),
    ("R023", check_press_lap_duration_cue),
    ("R024", check_tag_content_adequacy),
    ("R025", check_sauna_placement),
    ("R026", check_load_report_requested),
    ("R027", check_hr_band_matches_intensity),
    ("R028", check_repeat_session_within_cadence),
    ("R029", check_feedback_load_matches_prescription),
    ("R030", check_cue_target_leak),
    ("R031", check_treadmill_pace_dosing),
    ("R032", check_cross_training_decision),
    ("R033", check_session_spike_vs_30d_longest),
    ("R034", check_quality_run_density),
    ("R035", check_deload_due),
    ("R036", check_ride_easy_watt_floor),
    ("R037", check_description_budget),
    ("R038", check_same_day_hard_double),
    ("R039", check_kg_line_without_rpe),
    ("R040", check_short_step_hr_target),
    ("R041", check_pap_lock_trigger),
    ("R042", check_external_coverage),
]


# ─────────────────────────── Context Loader ───────────────────────────

def _read_config(path: str) -> str:
    from app.utils.paths import resolve_config
    try:
        return resolve_config(path).read_text()
    except FileNotFoundError:
        return ""


async def _fetch_recent_notes(target_date: str, days_back: int = 7) -> list[dict]:
    """Fetch NOTE events from intervals.icu for glute-DOMS / athlete feedback check."""
    client = IntervalsClient(settings.intervals_icu_athlete_id)
    end = datetime.fromisoformat(target_date).date()
    start = end - timedelta(days=days_back)
    events = await client.get_events(start.isoformat(), end.isoformat())
    return [e for e in events if e.get("category") == "NOTE"]


async def _fetch_sport_settings() -> list[dict]:
    """Fetch sport-settings from intervals.icu — used by R006."""
    import httpx
    aid = settings.intervals_icu_athlete_id
    api_key = settings.intervals_icu_api_key
    async with httpx.AsyncClient(auth=("API_KEY", api_key)) as ac:
        r = await ac.get(f"https://intervals.icu/api/v1/athlete/{aid}/sport-settings")
        if r.status_code != 200:
            return []
        return r.json() or []


async def _fetch_recent_activities(target_date: str, days_back: int = 30) -> list[dict]:
    """Fetch recent activities from intervals.icu for conservatism guard (R014)."""
    client = IntervalsClient(settings.intervals_icu_athlete_id)
    end = datetime.fromisoformat(target_date).date()
    start = end - timedelta(days=days_back)
    activities = await client.get_activities(start.isoformat(), end.isoformat())
    return [
        {
            "date": activity_date(a),
            "type": a.get("type"),
            "name": a.get("name"),
            "duration_min": int((a.get("moving_time") or 0) / 60),
            "training_load": a.get("icu_training_load"),
            # R033/R034/R035 (load progression): distance, clock time, tags.
            "start_date_local": a.get("start_date_local"),
            "distance_km": (a.get("distance") or 0) / 1000 or None,
            "tags": a.get("tags") or [],
            "workout_type": a.get("workout_type"),
            # R028 reads the executed exercise list out of this. Capped at the
            # same 5000 chars the specialist history fetcher uses — a strength
            # description regularly runs 2-4 KB and a shorter cap would silently
            # drop the trailing block, which is exactly where a catch-up item sits.
            "description": (a.get("description") or "")[:5000],
        }
        for a in activities
    ]


async def _fetch_ctl(target_date: str) -> float | None:
    """Fetch current CTL from intervals.icu wellness for R014's phase-band floor."""
    client = IntervalsClient(settings.intervals_icu_athlete_id)
    wellness = await client.get_wellness(target_date)
    ctl = (wellness or {}).get("ctl")
    return float(ctl) if ctl is not None else None


async def _fetch_raw_activities_for_hardreize(target_date: str) -> list[dict]:
    """Fetch raw activities (rolling 7d) including tags + zone times for R017.

    Returns the unmapped intervals.icu activity dicts (`start_date_local`,
    `type`, `name`, `tags`, `icu_hr_zone_times`) so the shared helper
    `_compute_weekly_hard_reize_balance` can detect Hard-Reize per system.
    """
    client = IntervalsClient(settings.intervals_icu_athlete_id)
    end = datetime.fromisoformat(target_date).date()
    start = end - timedelta(days=7)
    return await client.get_activities(start.isoformat(), end.isoformat())


def _load_injury_locks() -> dict[str, list[str]]:
    """Load injury lock keywords from config/injury_locks.json (or config.example/ fallback)."""
    from app.utils.paths import resolve_config
    try:
        path = resolve_config("injury_locks.json")
        data = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    result: dict[str, list[str]] = {}
    for zone, cfg in data.items():
        if isinstance(cfg, dict):
            result[zone] = cfg.get("activation_keywords", [])
        elif isinstance(cfg, list):
            result[zone] = cfg
    return result


def _load_injury_lock_allows() -> dict[str, list[str]]:
    """Load per-zone allow_patterns from config/injury_locks.json.

    Optional schema key — a zone may carry `allow_patterns: [regex, ...]`
    listing exercise patterns that are explicitly cleared and must NOT trip
    the lock (athlete-specific clearance). Absent/empty by default."""
    from app.utils.paths import resolve_config
    try:
        path = resolve_config("injury_locks.json")
        data = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    result: dict[str, list[str]] = {}
    for zone, cfg in data.items():
        if isinstance(cfg, dict) and cfg.get("allow_patterns"):
            result[zone] = cfg["allow_patterns"]
    return result


def _load_injury_lock_blocks() -> dict[str, list[str]]:
    """Load per-zone block_patterns from config/injury_locks.json.

    Optional schema key — a zone may carry `block_patterns: [regex, ...]`
    listing the exercise classes blocked while the lock is active."""
    from app.utils.paths import resolve_config
    try:
        path = resolve_config("injury_locks.json")
        data = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    result: dict[str, list[str]] = {}
    for zone, cfg in data.items():
        if isinstance(cfg, dict) and cfg.get("block_patterns"):
            result[zone] = cfg["block_patterns"]
    return result


def _load_tag_content_map() -> dict[str, dict]:
    """Load config/exercise_tag_mapping.json for R024 (empty default = rule off)."""
    from app.utils.paths import resolve_config
    try:
        path = resolve_config("exercise_tag_mapping.json")
        data = json.loads(path.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    tags = data.get("tags") if isinstance(data, dict) else None
    if not isinstance(tags, dict):
        return {}
    return {str(k).lower(): v for k, v in tags.items() if isinstance(v, dict)}


def _load_external_coverage() -> list[dict]:
    """Load config/external_coverage.json for R042 (missing/empty = rule off).

    Each entry needs a non-empty ``covers`` list and at least one of
    ``match`` / ``tags_any``; regexes are compiled case-insensitive here,
    entries with an invalid regex are dropped.
    """
    from app.utils.paths import resolve_config
    try:
        data = json.loads(resolve_config("external_coverage.json").read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return []
    raw = data.get("sessions") if isinstance(data, dict) else data
    out: list[dict] = []
    for e in raw if isinstance(raw, list) else []:
        if not isinstance(e, dict):
            continue
        covers = [str(c).lower() for c in e.get("covers") or [] if str(c).strip()]
        tags_any = [str(t).lower() for t in e.get("tags_any") or [] if str(t).strip()]
        match = str(e.get("match") or "")
        if not covers or not (match or tags_any):
            continue
        try:
            match_re = re.compile(match, re.IGNORECASE) if match else None
            wm = str(e.get("workout_match") or "")
            workout_re = re.compile(wm, re.IGNORECASE) if wm else None
        except re.error:
            continue
        out.append({
            "match": match,
            "tags_any": tags_any,
            "covers": covers,
            "label": str(e.get("label") or ""),
            "_match_re": match_re,
            "_workout_match_re": workout_re,
        })
    return out


async def _fetch_race_days_ahead(target_date: str, lookahead: int = 14) -> int | None:
    """Days until the next race on the calendar, or None when none is near.

    Only RACE_A/B/C categories count - a hard session is not a race, and the
    pre-race lockout in R025 is about the taper, not about intensity.
    """
    from app.api.intervals_client import IntervalsClient
    start = datetime.fromisoformat(target_date).date()
    end = start + timedelta(days=lookahead)
    events = await IntervalsClient().get_events(
        oldest=start.isoformat(), newest=end.isoformat()
    )
    ahead: list[int] = []
    for e in events or []:
        if (e.get("category") or "") not in {"RACE_A", "RACE_B", "RACE_C"}:
            continue
        try:
            d = date.fromisoformat((e.get("start_date_local") or "")[:10])
        except (ValueError, TypeError):
            continue
        delta = (d - start).days
        if delta >= 0:
            ahead.append(delta)
    return min(ahead) if ahead else None


async def _fetch_tomorrow_workouts(target_date: str) -> list[dict]:
    """Planned workouts (calendar WORKOUT events) on the day after target_date."""
    from app.api.intervals_client import IntervalsClient
    tomorrow = (datetime.fromisoformat(target_date).date() + timedelta(days=1)).isoformat()
    events = await IntervalsClient().get_events(oldest=tomorrow, newest=tomorrow)
    out = []
    for e in events or []:
        if (e.get("category") or "") != "WORKOUT":
            continue
        out.append({
            "name": e.get("name") or "",
            "type": e.get("type") or "",
            "tags": e.get("tags") or [],
            "workout_type": e.get("workout_type") or "",
            "intervals_icu": e.get("description") or "",
            "description": e.get("description") or "",
        })
    return out


async def _fetch_day_workout_events(target_date: str) -> list[dict]:
    """Calendar WORKOUT events on target_date (R042 external sessions)."""
    from app.api.intervals_client import IntervalsClient
    events = await IntervalsClient().get_events(oldest=target_date, newest=target_date)
    return [
        {
            "name": e.get("name") or "",
            "tags": e.get("tags") or [],
            "description": e.get("description") or "",
        }
        for e in events or []
        if (e.get("category") or "") == "WORKOUT"
    ]


async def _fetch_day_appointments(target_date: str) -> list[dict]:
    """Agenda-feed appointments overlapping target_date (R042).

    ``fetch_agenda`` never raises; its "unavailable" warning is turned into
    an exception here so load_context() reports R042 as degraded. Feature
    off (no feed URL) → empty list, no warning.
    """
    from app.api.agenda_feed import UNAVAILABLE_PREFIX, fetch_agenda
    feed = await fetch_agenda(datetime.fromisoformat(target_date).date(), days=0)
    for w in feed.get("warnings") or []:
        if str(w).startswith(UNAVAILABLE_PREFIX):
            raise RuntimeError(str(w))
    return list(feed.get("appointments") or [])


def load_context(target_date: str, fetch_remote: bool = True) -> Context:
    ctx = Context(
        target_date=target_date,
        athlete_static=_read_config("athlete_static.md"),
        athlete_status=_read_config("athlete_status.md"),
        training_paradigms=_read_config("training_paradigms.md"),
        exercise_progressions=_read_config("exercise_progressions.md"),
        competition_plan=_read_config("competition_plan.md"),
        injury_locks=_load_injury_locks(),
        injury_lock_allows=_load_injury_lock_allows(),
        injury_lock_blocks=_load_injury_lock_blocks(),
        tag_content_map=_load_tag_content_map(),
        external_coverage=_load_external_coverage(),
    )
    if fetch_remote:
        # Fail-soft per source: a failed fetch never crashes the validator,
        # but it MUST surface as a WARNING finding — otherwise the rules
        # depending on that source silently self-deactivate.
        def _degraded(source: str, impact: str, exc: Exception) -> None:
            ctx.load_warnings.append(Finding(
                rule_id="VALIDATOR",
                severity=SEVERITY_WARNING,
                workout="(global)",
                message=f"{impact} inactive: {source} fetch failed: {exc}",
                suggestion=(
                    "Validator runs degraded (fail-soft) — the listed rule "
                    "silently passes. Check intervals.icu connectivity/"
                    "credentials, or run with --no-remote to acknowledge "
                    "offline mode."
                ),
            ))

        try:
            ctx.recent_notes = asyncio.run(_fetch_recent_notes(target_date))
        except Exception as exc:  # noqa: BLE001
            ctx.recent_notes = []
            _degraded("recent-notes", "R004 (glute DOMS)", exc)
        try:
            ctx.sport_settings = asyncio.run(_fetch_sport_settings())
        except Exception as exc:  # noqa: BLE001
            ctx.sport_settings = []
            _degraded("sport-settings", "R006 (LTHR drift)", exc)
        try:
            ctx.recent_activities = asyncio.run(_fetch_recent_activities(target_date))
        except Exception as exc:  # noqa: BLE001
            ctx.recent_activities = []
            _degraded("recent-activities", "R014 (easy-run conservatism)", exc)
        if parse_load_rules(ctx.athlete_status)["deload_every_n_weeks"]:
            try:
                ctx.load_history_activities = asyncio.run(
                    _fetch_recent_activities(target_date, days_back=75)
                )
            except Exception as exc:  # noqa: BLE001
                ctx.load_history_activities = []
                _degraded("load-history activities", "R035 (calendar deload)", exc)
        try:
            ctx.ctl = asyncio.run(_fetch_ctl(target_date))
        except Exception as exc:  # noqa: BLE001
            ctx.ctl = None
            _degraded("wellness/CTL", "R014 (phase-band easy-run floor)", exc)
        try:
            ctx.race_days_ahead = asyncio.run(_fetch_race_days_ahead(target_date))
        except Exception as exc:  # noqa: BLE001
            ctx.race_days_ahead = None
            _degraded("calendar events", "R025 (sauna pre-race lockout)", exc)
        try:
            ctx.tomorrow_workouts = asyncio.run(_fetch_tomorrow_workouts(target_date))
        except Exception as exc:  # noqa: BLE001
            ctx.tomorrow_workouts = None
            _degraded("tomorrow's calendar", "R041 (PAP lock trigger)", exc)
        if ctx.external_coverage:
            # Only fetched when R042 is configured — no extra calls otherwise.
            try:
                ctx.day_calendar_events = asyncio.run(_fetch_day_workout_events(target_date))
            except Exception as exc:  # noqa: BLE001
                ctx.day_calendar_events = None
                _degraded("today's calendar", "R042 (external session coverage)", exc)
            try:
                ctx.day_appointments = asyncio.run(_fetch_day_appointments(target_date))
            except Exception as exc:  # noqa: BLE001
                ctx.day_appointments = None
                _degraded("agenda feed", "R042 (external session coverage)", exc)
        try:
            raw = asyncio.run(_fetch_raw_activities_for_hardreize(target_date))
            from app.graphs.sub_athlete_context.context_builder import _compute_weekly_hard_reize_balance
            ctx.weekly_hard_reize_balance = _compute_weekly_hard_reize_balance(
                raw, datetime.fromisoformat(target_date).date()
            )
        except Exception as exc:  # noqa: BLE001
            ctx.weekly_hard_reize_balance = ""
            _degraded("hard-reize activities", "R017 (weekly hard-reize cap)", exc)
    return ctx


# ─────────────────────────── Main ───────────────────────────

def run_validation(workouts: list[dict], ctx: Context, only_rule: str = "") -> list[Finding]:
    # Degraded-context warnings (failed remote fetches) always surface,
    # so silently self-deactivated rules are visible in the output.
    findings = list(ctx.load_warnings)
    for rule_id, rule in RULES:
        if only_rule and only_rule.strip().upper() != rule_id:
            continue
        try:
            findings.extend(rule(workouts, ctx))
        except Exception as exc:  # noqa: BLE001
            findings.append(Finding(
                rule_id="VALIDATOR",
                severity=SEVERITY_WARNING,
                workout="(global)",
                message=f"Rule {rule_id} ({rule.__name__}) crashed: {exc}",
            ))
    return findings


def format_findings_text(findings: list[Finding]) -> str:
    if not findings:
        return "✅ No findings — plan is clean."
    by_severity = {SEVERITY_ERROR: [], SEVERITY_WARNING: [], SEVERITY_INFO: []}
    for f in findings:
        by_severity.setdefault(f.severity, []).append(f)
    lines = []
    for sev, label in [(SEVERITY_ERROR, "🛑 ERROR"), (SEVERITY_WARNING, "⚠️ WARNING"), (SEVERITY_INFO, "ℹ️ INFO")]:
        items = by_severity.get(sev) or []
        if not items:
            continue
        lines.append(f"\n{label} ({len(items)}):")
        for f in items:
            lines.append(f"  [{f.rule_id}] {f.workout}: {f.message}")
            if f.suggestion:
                lines.append(f"    → {f.suggestion}")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate workout plan against training paradigms")
    parser.add_argument("--date", default=date.today().isoformat())
    parser.add_argument("--file", help="Path to JSON file with workouts array")
    parser.add_argument("--json", action="store_true", help="JSON output instead of plain text")
    parser.add_argument("--rule", default="", help="Run only one rule (e.g. R001)")
    parser.add_argument("--no-remote", action="store_true", help="Skip intervals.icu fetches (offline mode)")
    args = parser.parse_args()

    if args.file:
        with open(args.file) as f:
            workouts = json.load(f)
    else:
        workouts = json.load(sys.stdin)

    if isinstance(workouts, dict):
        workouts = workouts.get("workouts") or []
    if not isinstance(workouts, list):
        workouts = [workouts]

    ctx = load_context(args.date, fetch_remote=not args.no_remote)
    findings = run_validation(workouts, ctx, only_rule=args.rule)

    if args.json:
        print(json.dumps({
            "date": args.date,
            "workout_count": len(workouts),
            "findings": [f.to_dict() for f in findings],
        }, ensure_ascii=False, indent=2))
    else:
        print(format_findings_text(findings))

    has_error = any(f.severity == SEVERITY_ERROR for f in findings)
    if has_error:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
