"""Port of n8n 'Parse Workout' and 'Split Workouts' JS nodes."""

from __future__ import annotations

import logging
import re

from pydantic import ValidationError

from app import sports

logger = logging.getLogger(__name__)

# Matches time patterns that intervals.icu parses as workout step durations.
# Used only to strip from non-endurance descriptions where step durations are controlled
# via workout_doc.steps instead.
_ICU_TIME_RE = re.compile(r"\d+\s*(?:Minuten|Sekunden|Min\.?|Sek\.?|minutes?|seconds?|min|m|s)\b")

# intervals.icu only renders \n\n as visible line breaks, not single \n.
# This re normalizes single newlines to double newlines in non-endurance descriptions.
_SINGLE_NEWLINE_RE = re.compile(r"(?<!\n)\n(?!\n)")

# Detects ambiguous "X rounds / X Runden" + "Yx" set notation in the same
# description block. e.g. "2 rounds" combined with "3x8" implies 6 total sets
# — likely unintended. Bilingual: German "Runden" + English "rounds".
_RUNDEN_RE = re.compile(r"\b\d+\s*(?:[Rr]unden|[Rr]ounds?)\b")
_SETS_RE = re.compile(r"\b\d+\s*[x×]\s*\d+")
# Detects static stretch durations > 30s, e.g. "45s/side", "60s", "2x45s".
# Keywords are bilingual to detect stretches written in German or English.
#
# Only a **modality** word establishes a static stretch. A body region or a
# tool does not: a hip-flexor entry can just as well be an activation or a
# coupled reset (posterior pelvic tilt, glute-driven — explicitly *out* of the
# stretch), and rolling or mobility work is not a static hold either. Matching
# on the region turned those into false blocks, and the only way past a false
# block is to shorten a dose the physio prescribed. The region list below is
# kept for documentation, deliberately not as a trigger.
_STRETCH_KEYWORDS_RE = re.compile(
    r"\b(?:stretch|stretching|dehnen|dehnung|hip stretch|piriformis|figure.4|taubenpose"
    r"|kindhaltung|child[\s-]?pose|pigeon)\b",
    re.IGNORECASE,
)
# Regions and tools that frequently *carry* a stretch but do not imply one.
# Present for readers of this rule; intentionally not part of the trigger.
_STRETCH_REGION_HINTS = ("hüftbeuger", "hip flexor", "foamroller", "foam roller", "mobilisation", "mobility")
_STRETCH_DURATION_RE = re.compile(r"\b([4-9]\d|[1-9]\d{2,})\s*s\b")  # ≥40s
# A stretch word inside a negation is the opposite of a stretch prescription.
# Plans routinely write "kein statisches Dehnen" or "heute kein Child's Pose"
# in the very step that also carries a legitimate ≥40 s hold, and matching the
# bare keyword turned those notes into a hard block.
_NEGATION_RE = re.compile(r"\b(?:kein|keine|keinen|nicht|ohne|statt|no|not|never)\b", re.IGNORECASE)
_NEGATION_WINDOW = 40


def _prescribes_static_stretch(desc: str) -> bool:
    """True when the step actually prescribes a static stretch.

    A keyword hit counts only if it is not preceded by a negation inside a
    short window — see ``_NEGATION_RE``.
    """
    for match in _STRETCH_KEYWORDS_RE.finditer(desc):
        window = desc[max(0, match.start() - _NEGATION_WINDOW):match.start()]
        if not _NEGATION_RE.search(window):
            return True
    return False

VALID_TYPES = sports.VALID_TYPES
REQUIRED_FIELDS = ["type", "name", "duration_min", "workout_type"]
# Canonical workout_type enum — documented identically in CLAUDE.md and
# agents/planner.md. RACE is part of the
# enum because downstream consumers gate on it (race-shoe unlock in
# shoe_advisor.py).
# Validation is soft: unknown values only log a warning (historic data
# and ad-hoc plans may carry legacy values like "WORKOUT").
VALID_WORKOUT_TYPES: set[str] = {
    "EASY", "LONG", "INTERVALS", "STRENGTH", "RECOVERY", "RACE",
}
VALID_TAGS: set[str] = {
    "run", "ride", "core", "legs", "plyo", "balance", "mobility",
    "intervals", "ninja", "grip", "upperbody",
    # Legacy tag — accepted on read for backward-compat with historic
    # intervals.icu data; new plans must emit "legs". Remove once all
    # historic sessions have been migrated.
    "beine",
}

REST_DAY = {
    "type": "Workout",
    "name": "Rest day 🛋️",
    "duration_min": 0,
    "intensity": "low",
    "workout_type": "RECOVERY",
    "indoor": True,
    "structure": [],
}


def parse_workouts(llm_output: dict | list) -> tuple[str, list[dict]]:
    """Parse and validate LLM JSON output. Returns (coaching_notes, workouts)."""
    coaching_notes = ""
    if isinstance(llm_output, list):
        workouts = llm_output
    elif isinstance(llm_output, dict):
        if "workouts" in llm_output:
            coaching_notes = llm_output.get("coaching_notes") or ""
            raw_workouts = llm_output["workouts"]
            workouts = raw_workouts if isinstance(raw_workouts, list) else [raw_workouts]
        elif "data" in llm_output and isinstance(llm_output["data"], list):
            workouts = llm_output["data"]
        else:
            workouts = [llm_output]
    else:
        workouts = [llm_output]

    if not workouts:
        workouts = [REST_DAY.copy()]

    result = []
    for i, w in enumerate(workouts):
        missing = [f for f in REQUIRED_FIELDS if f not in w or w[f] is None]
        if missing:
            raise ValueError(
                f"❌ Workout {i + 1} incomplete. Missing fields: {', '.join(missing)}"
            )
        if w["type"] not in VALID_TYPES:
            raise ValueError(
                f"❌ Workout {i + 1}: invalid type \"{w['type']}\". "
                f"Allowed: {', '.join(VALID_TYPES)}"
            )
        # Normalize: if structure was passed as a plain string, move it to description
        if isinstance(w.get("structure"), str):
            w = {**w, "description": w["structure"], "structure": []}
        structure_text = _structure_to_text(w.get("structure") or []) or w.get("description", "")
        raw_tags = [str(t).lower() for t in (w.get("tags") or [])]
        filtered_tags = [t for t in raw_tags if t in VALID_TAGS]
        dropped = [t for t in raw_tags if t not in VALID_TAGS]
        if dropped:
            logger.warning("Workout %d '%s': tags dropped %s", i + 1, w.get("name"), dropped)
        workout_type = str(w.get("workout_type") or "")
        if workout_type and workout_type.upper() not in VALID_WORKOUT_TYPES:
            logger.warning(
                "Workout %d '%s': unknown workout_type %r (expected one of %s) — kept as-is",
                i + 1, w.get("name"), workout_type, ", ".join(sorted(VALID_WORKOUT_TYPES)),
            )
        _validate_structure(w, i + 1)
        _lint_intervals_icu(w, i + 1)
        result.append({**w, "tags": filtered_tags, "structureText": structure_text, "index": i + 1})

    return coaching_notes, result


_STRUCTURE_CONTENT_KEYS = ("step", "description", "exercises")


def _drop_unusable_structure(w: dict, index: int) -> dict:
    """Drop a `structure` whose steps miss the documented keys.

    A step needs a numeric `duration_min` and at least one of `step`,
    `description`, `exercises` (agents/specialist-complementary.md, output
    format). A structure built with other keys (e.g. `title` / `minutes` /
    `text`) rendered as "(? min): " per step and replaced the whole
    description in intervals.icu (17.12.2026: Glute-Segment and Schulter-Mobi
    arrived as "(? min): (? min):"). Such a structure is dropped with a warning;
    the workout's `description` is pushed instead and workout_doc stays empty.
    """
    structure = w.get("structure")
    if not isinstance(structure, list) or not structure:
        return w
    bad = []
    for n, step in enumerate(structure, start=1):
        if not isinstance(step, dict):
            bad.append(f"step {n}: {type(step).__name__}")
            continue
        has_content = any(step.get(k) for k in _STRUCTURE_CONTENT_KEYS)
        dur = step.get("duration_min")
        has_duration = isinstance(dur, (int, float)) and not isinstance(dur, bool)
        if not (has_content and has_duration):
            bad.append(f"step {n}: keys {sorted(step)}")
    if not bad:
        return w
    logger.warning(
        "Workout %d '%s': structure dropped, steps need duration_min and one of %s (%s) — "
        "pushing the description instead",
        index, w.get("name"), "/".join(_STRUCTURE_CONTENT_KEYS), "; ".join(bad),
    )
    if not (w.get("description") or "").strip():
        raise ValueError(
            f"❌ Workout {index} '{w.get('name')}': structure unusable ({'; '.join(bad)}) "
            f"and no description — nothing readable to push. Use step/duration_min/"
            f"description/exercises or send a description."
        )
    return {**w, "structure": []}


def _validate_structure(w: dict, index: int) -> None:
    """Detect common LLM formatting errors before pushing to intervals.icu."""
    structure = w.get("structure") or []
    if not isinstance(structure, list):
        return  # string/other — treated as description elsewhere, skip validation
    for step in structure:
        desc = step.get("description") or ""
        # "X rounds / Runden" + "Yx" sets in same block → ambiguous total volume
        if _RUNDEN_RE.search(desc) and _SETS_RE.search(desc):
            runden = _RUNDEN_RE.search(desc).group()
            raise ValueError(
                f"❌ Workout {index} '{w.get('name')}', step '{step.get('step')}': "
                f"conflict '{runden}' + set notation (e.g. '3x8') — "
                f"use either 'rounds' OR per-exercise 'sets', not both. "
                f"Correct the structure before pushing."
            )
        # Static stretch duration > 30s violates the athlete-preference cap
        if _prescribes_static_stretch(desc):
            bad = _STRETCH_DURATION_RE.search(desc)
            if bad:
                raise ValueError(
                    f"❌ Workout {index} '{w.get('name')}', step '{step.get('step')}': "
                    f"stretch hold time {bad.group()} exceeds the 30s maximum. "
                    f"Shorten to 30s."
                )


def _lint_intervals_icu(w: dict, index: int) -> None:
    """Warn on intervals_icu format violations (non-blocking)."""
    icu_text = w.get("intervals_icu") or ""
    if not icu_text:
        return
    from app.utils.intervals_icu_linter import validate_intervals_icu
    violations = validate_intervals_icu(icu_text)
    for v in violations:
        logger.warning("Workout %d '%s': intervals_icu — %s", index, w.get("name"), v)


_STRENGTH_TYPES = {"WeightTraining", "Workout"}
_ENDURANCE_TYPES = sports.ENDURANCE_TYPES
# Bilingual leg-tag synonyms ("beine" = legacy German, "legs" = new canonical).
_LEG_TAGS = {"beine", "legs", "plyo"}
_QUALITY_WORKOUT_TYPES = {"INTERVALS", "RACE"}
_QUALITY_TAGS = {"intervals"}


def _is_quality_endurance(w: dict) -> bool:
    """True for an endurance session whose adaptation must be protected.

    Quality means the session lives at or above threshold: an ``INTERVALS``
    or ``RACE`` workout_type, or an ``intervals`` tag. Race-pace blocks
    inside a long run count as well — they carry the same tag.
    """
    if w.get("type") not in _ENDURANCE_TYPES:
        return False
    if (w.get("workout_type") or "").upper() in _QUALITY_WORKOUT_TYPES:
        return True
    tags = {str(t).lower() for t in (w.get("tags") or [])}
    return bool(tags & _QUALITY_TAGS)


def _loads_legs(w: dict) -> bool:
    """True for a strength block that actually loads the legs.

    Same tag set ``_interference_gap_min`` uses for the 6h spacing — the two
    rules share one rationale and must not disagree about which blocks are
    leg work.
    """
    if w.get("type") not in _STRENGTH_TYPES:
        return False
    tags = {str(t).lower() for t in (w.get("tags") or [])}
    return bool(tags & _LEG_TAGS)


def _sort_key(w: dict, *, invert_quality: bool = True) -> int:
    """Order within a day: the session that carries the adaptation goes first.

    Default is strength/plyo before run/ride — on an easy day the residual
    fatigue costs little, and a Z2 run on pre-loaded legs is a deliberate
    stimulus.

    A **quality** endurance session inverts that — but only when the day's
    strength work is **leg** work (``invert_quality``, decided per day in
    ``prepare_workout_events``). The rationale is specific: running economy
    is measurably degraded after leg strength, and the effect bites hardest
    above ~85 % VO2max, precisely where a threshold or VO2max session lives
    (``research/concurrent-training-interference.md``). A core / anti-rotation
    / upper-body block does not load the running muscles and so does not
    trigger that rationale; inverting the day for it buys the run nothing and
    costs the strength block real quality, because what lands after a
    threshold session is an athlete with nothing left for a progression step.

    Applying the inversion to every strength type was over-broad in exactly
    that way: it silently moved core blocks into the post-quality slot, which
    is the slot athletes reliably skip. The spacing itself is unaffected —
    ``_interference_gap_min`` applies in both directions.
    """
    if invert_quality and _is_quality_endurance(w):
        return 0
    if w.get("type") in _STRENGTH_TYPES:
        return 1
    return 2


def _interference_gap_min(prev: dict, curr: dict) -> int:
    """Minimum gap in minutes between two workouts (interference rule).

    WeightTraining/Workout → Run/Ride:
      - leg-focused (legs/beine/plyo tags): 360 min (6h)
      - other: 180 min (3h)
    Quality Run/Ride → WeightTraining/Workout: 360 min (6h).
      The mirror case of the leg-focused rule. When a quality endurance
      session takes the first slot (see ``_sort_key``), the strength block
      follows at the same distance the research prescribes — otherwise
      inverting the order would silently shrink the gap to the 2h default.
    WeightTraining/Workout → WeightTraining/Workout: 0 min (adjacent).
      Complementary sub-blocks (e.g. a per-focus split into shoulder /
      core / grip) carry no metabolic or neuromuscular interference that
      would justify spacing them apart — they are meant to be done in one
      slot, back-to-back. The 2h default exists for endurance interactions,
      not for stacking complementary blocks across the day.
    All other transitions: 120 min (2h default).
    """
    if _is_quality_endurance(prev) and curr.get("type") in _STRENGTH_TYPES:
        return 360
    if prev.get("type") in _STRENGTH_TYPES and curr.get("type") in _ENDURANCE_TYPES:
        prev_tags = set(str(t).lower() for t in (prev.get("tags") or []))
        if prev_tags & _LEG_TAGS:
            return 360
        return 180
    if prev.get("type") in _STRENGTH_TYPES and curr.get("type") in _STRENGTH_TYPES:
        return 0
    return 120


_START_TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)(?::[0-5]\d)?$")


def _explicit_start_minutes(w: dict, index: int) -> int | None:
    """Minutes since midnight for an explicit ``start_time`` ("HH:MM"), else None."""
    raw = w.get("start_time")
    if raw is None or raw == "":
        return None
    m = _START_TIME_RE.match(str(raw).strip())
    if not m:
        raise ValueError(
            f"❌ Workout {index} '{w.get('name')}': invalid start_time {raw!r} (expected HH:MM)"
        )
    return int(m.group(1)) * 60 + int(m.group(2))


def _order_key(w: dict) -> tuple[int, int]:
    """Explicit ``order`` first (ascending), workouts without it follow."""
    order = w.get("order")
    if order is None or order == "":
        return (1, 0)
    try:
        return (0, int(order))
    except (TypeError, ValueError):
        raise ValueError(f"❌ Workout '{w.get('name')}': invalid order {order!r} (expected int)") from None


def prepare_workout_events(workouts: list[dict], date: str) -> list[dict]:
    """Convert parsed workouts to intervals.icu event format (port of 'Split Workouts').

    Calls the intervals_icu linter on each workout so format issues land in the
    push log even when the upstream `parse_workouts()` (which also lints) was
    skipped. The Refactor von 04d56f5 hat parse_workouts und prepare_workout_events
    getrennt — push_workouts.py ruft nur letztere, also musste der Linter hier
    rein, sonst rottet er als toter Code.
    """
    # The quality-first inversion is a leg-interference rule, so it only
    # fires when the day actually carries leg strength work.
    invert_quality = any(_loads_legs(w) for w in workouts)
    # Athlete-driven order: if any workout of the day sets ``order`` (int),
    # those sort first by it; workouts without it follow in the default
    # order (stable sort, ``_sort_key`` as tiebreak). Without the field the
    # result is exactly the default order.
    use_order = any(w.get("order") not in (None, "") for w in workouts)
    sorted_workouts = sorted(
        workouts,
        key=lambda w: (
            (_order_key(w) if use_order else ()),
            _sort_key(w, invert_quality=invert_quality),
        ),
    )
    for i, w in enumerate(sorted_workouts):
        _lint_intervals_icu(w, i + 1)
    events = []
    start_minutes = 6 * 60  # first workout always at 06:00
    prev_start_minutes = start_minutes
    for i, w in enumerate(sorted_workouts):
        explicit = _explicit_start_minutes(w, i + 1)
        if i > 0:
            prev = sorted_workouts[i - 1]
            gap = _interference_gap_min(prev, w)
            earliest = prev_start_minutes + prev.get("duration_min", 0) + gap
            if explicit is None:
                start_minutes = earliest
            else:
                # The athlete's time wins; the interference gap is only a
                # minimum, checked in the actual direction (prev -> w).
                if explicit < earliest:
                    logger.warning(
                        "Workout %d '%s': start_time %02d:%02d is %d min before the %d min "
                        "minimum gap after '%s' (earliest %02d:%02d) — kept as given",
                        i + 1, w.get("name"), explicit // 60, explicit % 60,
                        earliest - explicit, gap, prev.get("name"),
                        earliest // 60, earliest % 60,
                    )
                start_minutes = explicit
        elif explicit is not None:
            start_minutes = explicit
        prev_start_minutes = start_minutes
        start_time = f"{start_minutes // 60:02d}:{start_minutes % 60:02d}:00"

        # Normalize: if structure was passed as a plain string, move it to description
        if isinstance(w.get("structure"), str):
            w = {**w, "description": w["structure"], "structure": []}
        w = _drop_unusable_structure(w, i + 1)
        _validate_structure(w, i + 1)
        structure_text = _structure_to_text(w.get("structure") or [])
        if not structure_text:
            structure_text = w.get("structureText") or w.get("description") or w.get("coaching_notes") or ""
        # For Run/Ride: use intervals_icu text as description so intervals.icu can parse it for Garmin sync.
        # Fall back to human-readable structure_text if no intervals_icu text available.
        is_endurance = w.get("type") in ("Run", "Ride")
        intervals_icu = w.get("intervals_icu") or ""
        extra: dict = {}
        if is_endurance:
            description = (intervals_icu or structure_text) or ""
            # Do NOT set workout_doc for endurance. intervals.icu parses the
            # description text (intervals_icu syntax) server-side and writes
            # the resulting structured steps into workout_doc itself — which
            # the Garmin sync then reads. Sending even a minimal
            # workout_doc={"locales": []} suppresses that parsing (server
            # treats our doc as authoritative) and Garmin ends up with a
            # single "Run Until Lap Press" step.
        else:
            structure = w.get("structure") or []
            if structure:
                # Build explicit workout_doc so intervals.icu uses our step durations
                # instead of parsing time patterns from the description text.
                total_secs = sum(s.get("duration_min", 0) * 60 for s in structure)
                doc_steps = [
                    {
                        # Human-readable text with time annotations (athlete-facing)
                        "text": _structure_to_text([s]),
                        "duration": s.get("duration_min", 0) * 60,
                    }
                    for s in structure
                ]
                extra["workout_doc"] = {
                    "steps": doc_steps,
                    "duration": total_secs,
                    # Explicit empty locales — without this the intervals.icu
                    # server runs its own language-detection heuristic on the
                    # description text and sometimes mis-flags German workouts
                    # as Japanese ("ja") when the text contains onomatopoeia
                    # like 'Tss!' or other ambiguous tokens. A non-empty locales
                    # tag causes the intervals.icu UI to render some labels in
                    # that language, which looks like random CJK characters to
                    # a German-language athlete.
                    "locales": [],
                }
                # The specialist's `description` is the push text (agents/
                # specialist-complementary.md: "description is mandatory — the
                # push text for intervals.icu"); the validator checks that text,
                # so it must also be the text that lands in intervals.icu. The
                # structure only feeds workout_doc. Without a description the
                # structure text (with time annotations) stands in; intervals.icu
                # respects the explicit workout_doc over description parsing, so
                # time patterns there don't corrupt the duration.
                description = (w.get("description") or "").strip() or _structure_to_text(structure)
            else:
                description = structure_text or ""
                # No explicit structure → still send an empty workout_doc with
                # locales=[] to suppress the server-side language-detection
                # heuristic (same rationale as above).
                extra["workout_doc"] = {
                    "steps": [],
                    "duration": 0,
                    "locales": [],
                }
            description = _normalize_newlines(description)
        events.append(
            {
                "uid": f"coach-{date}-{i}",
                "category": "WORKOUT",
                "start_date_local": f"{date}T{start_time}",
                "name": w["name"],
                "description": description,
                "type": w["type"],
                "moving_time": w["duration_min"] * 60,
                "indoor": w.get("indoor", False),
                "workout_type": w.get("workout_type", "EASY"),
                "intensity": w.get("intensity", "low"),
                "tags": w.get("tags", []),
                **extra,
            }
        )
    return events


def _structure_to_icu_description(structure: list[dict]) -> str:
    """Format structure WITHOUT time annotations for intervals.icu.

    intervals.icu parses (X min) patterns in description as workout steps,
    which causes incorrect displayed duration for non-endurance events.
    This function emits only section headings + exercise detail lines.
    """
    lines = []
    for s in structure:
        step = s.get("step", "")
        lines.append(step)
        exercises = s.get("exercises")
        if exercises:
            for ex in exercises:
                name = ex.get("name", "?")
                sets = ex.get("sets")
                reps = ex.get("reps")
                per_side = ex.get("per_side", False)
                weight = ex.get("weight_kg")
                dur_s = ex.get("duration_s")
                rpe = ex.get("rpe_target")
                notes = ex.get("notes", "")
                parts = []
                if sets:
                    parts.append(f"{sets}x")
                if reps:
                    parts.append(f"{reps} Wdh je Seite" if per_side else f"{reps} Wdh")
                elif dur_s:
                    parts.append(f"{dur_s} Sek.")
                if weight:
                    parts.append(f"{weight}kg")
                if rpe:
                    parts.append(f"RPE~{rpe}")
                detail = " ".join(parts)
                ex_line = f"  - {name}: {detail}"
                if notes:
                    clean_notes = _ICU_TIME_RE.sub('', notes).strip()
                    if clean_notes:
                        ex_line += f" ({clean_notes})"
                lines.append(ex_line)
        elif s.get("description"):
            clean = _ICU_TIME_RE.sub('', s['description']).strip()
            if clean:
                lines.append(f"  {clean}")
    return "\n".join(lines)


def _normalize_newlines(text: str) -> str:
    """Ensure all line breaks in non-endurance descriptions are double newlines.

    intervals.icu only renders \\n\\n as visible line breaks; single \\n is ignored
    and causes all exercises to run together in a single block.
    """
    return _SINGLE_NEWLINE_RE.sub("\n\n", text).strip()


def _structure_to_text(structure: list[dict]) -> str:
    lines = []
    for s in structure:
        step = s.get("step", "")
        dur = s.get("duration_min", "?")
        desc = s.get("description", "")
        line = f"{step} ({dur} min): {desc}"
        exercises = s.get("exercises")
        if exercises:
            for ex in exercises:
                name = ex.get("name", "?")
                sets = ex.get("sets")
                reps = ex.get("reps")
                per_side = ex.get("per_side", False)
                weight = ex.get("weight_kg")
                dur_s = ex.get("duration_s")
                rpe = ex.get("rpe_target")
                notes = ex.get("notes", "")
                parts = []
                if sets:
                    parts.append(f"{sets}x")
                if reps:
                    parts.append(f"{reps} Wdh je Seite" if per_side else f"{reps} Wdh")
                elif dur_s:
                    parts.append(f"{dur_s} Sek.")
                if weight:
                    parts.append(f"{weight}kg")
                if rpe:
                    parts.append(f"RPE~{rpe}")
                detail = " ".join(parts)
                ex_line = f"  - {name}: {detail}"
                if notes:
                    ex_line += f" ({notes})"
                line += f"\n{ex_line}"
        lines.append(line)
    return "\n".join(lines)
