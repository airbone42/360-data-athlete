"""Fetch last N sessions of same workout type + their activity messages."""

from __future__ import annotations

import asyncio
import logging
import re
from datetime import date, timedelta

from app import sports
from app.api.intervals_cache import CachedIntervalsClient
from app.utils.activity_helpers import activity_date, effective_description

logger = logging.getLogger(__name__)

# "beine" is the legacy German form of "legs" — both are accepted during the
# migration so historical activities still match.
COMPLEMENTARY_TAGS = {"legs", "beine", "plyo", "core", "balance", "mobility", "grip", "ninja", "upperbody"}
ENDURANCE_TYPES = sports.ENDURANCE_TYPES

# Activity-type aliases come from the sport registry — intervals.icu stores
# indoor sessions under Virtual* types, but the planner / specialist directive
# uses the simple "Run" / "Ride" labels. Without the alias map, indoor
# sessions silently disappear from type history (documented failure mode: a
# Rønnestad 30/15 logged as VirtualRide became invisible to
# fetch_type_history --type Ride, leading to the same protocol being
# re-prescribed despite a compliance drop in the prior session).


def _matches_type(act_type: str, dir_type: str) -> bool:
    return act_type in sports.all_types_for(dir_type)


def _compute_primary_zone(activity: dict) -> str | None:
    """Return the HR zone label with the most time (e.g. 'Z2'), or None."""
    zone_times = activity.get("icu_hr_zone_times")
    if not zone_times or not any(t for t in zone_times if t):
        return None
    max_idx = max(range(len(zone_times)), key=lambda i: zone_times[i] or 0)
    return f"Z{max_idx + 1}"


def _pace_min_km(pace_ms: float | None) -> str | None:
    """Convert pace in m/s to human-readable min/km string (e.g. '5:23/km')."""
    if not pace_ms or pace_ms <= 0:
        return None
    total_s = 1000 / pace_ms
    mins = int(total_s // 60)
    secs = int(total_s % 60)
    return f"{mins}:{secs:02d}/km"


# Canonical exercise keywords, matched against exercise names in the main set
# only (the matcher strips warm-up / cool-down sections and cue text). Used by the per-session
# `exercises_seen` field so a specialist can answer "when was exercise X
# last performed?" without scanning prose. Add new keywords as new
# exercises enter rotation. Keep entries lowercase; the matcher
# lowercases the description.
_EXERCISE_KEYWORDS: dict[str, list[str]] = {
    # Pull
    "TRX Row": ["trx row"],
    "Lat-Zug Gummiband": ["latzug gummiband", "lat-zug gummiband"],
    "Row Gummiband": ["row gummiband"],
    "Face Pulls": ["face pull"],
    # Push
    "Push-up": ["push-up", "pushup", "kneeling push"],
    "Dips": ["dips"],
    "KB Overhead Press": ["kb overhead press", "overhead press"],
    # Bizeps
    "Bizeps-Curl (KB/Kurzhantel)": ["bicep curl", "bizeps-curl", "bizeps curl"],
    "Hammer Curl": ["hammer curl"],
    "Reverse Curl": ["reverse curl"],
    # Schulter-AR / Physio
    "Schulter-Außenrotation Band": ["außenrotation", "external rotation", "schulter-ar"],
    "Banded Pull-Apart": ["banded pull-apart", "pull-apart"],
    "Scapular Depression Lift": ["scapular depression lift", "scapula depression lift"],
    # Grip
    "Farmer's Hold": ["farmer's hold", "farmer hold", "farmer's walk"],
    "Pinch Grip": ["pinch grip", "pinch plate"],
    "Wrist Curls": ["wrist curl"],
    "Finger-Extensoren Band": ["finger-extensoren", "finger extensoren"],
    "Towel Hang": ["towel hang", "towel grip"],
    # Core
    "L-Sit Tuck Hold": ["l-sit tuck", "l-sit"],
    "Hollow Rock": ["hollow rock", "hollow hold"],
    "Pallof Press": ["pallof press"],
    "Dead Bug": ["dead bug"],
    "Bird Dog": ["bird dog"],
    "Side Plank": ["side plank"],
    # Plyo / Explosive
    "Pogo Hops": ["pogo hops", "mini-pogo", "pogo"],
    "Box Jump": ["box jump"],
    "Lateral Bound": ["lateral bound"],
    "Knie-zur-Wand": ["knie-zur-wand", "knee-to-wall"],
    # Mobility / WU markers (excluded from main scan)
}

# Names consolidated only from a set line's own name (never from cue text, so
# "same load as goblet squat" does not count as a Goblet Squat session).
_LINE_ALIASES: dict[str, list[str]] = {
    "Squat Jump": ["squat jump"],
    "Goblet Squat": ["goblet squat"],
    "LH Back Squat": ["back squat"],
    "Single-Leg Hip Thrust": ["single-leg hip thrust", "einbeiniger hip thrust"],
    "Step-down": ["step-down", "step down"],
    "Wadenheben einbeinig": ["wadenheben einbeinig", "einbeiniges wadenheben"],
    "Side-Lying Hip Abduction": ["side-lying hip abduction", "side lying hip abduction"],
    "Adduktoren-Squeeze": ["adduktoren-squeeze", "adductor squeeze"],
    "Hüftbeuger-Halten": ["hüftbeuger-halten"],
}

# A prescription line in the standard format "<Name>: <sets>x<amount>", e.g.
# "Wadenheben einbeinig: 2x8/Seite @ 12 kg" or "Inselpfad: 3–5×20–40s".
_SET_LINE_RE = re.compile(
    r"^[ \t]*(?:[-*•][ \t]+)?(?P<name>[^:|\n]{2,80}?)[ \t]*:[ \t*]*"
    r"\d+(?:[-–]\d+)?[ \t]*[x×][ \t]*\d",
    re.MULTILINE,
)


def _set_line_names(text: str) -> set[str]:
    """Return one exercise name per set line, mapped to the canonical if known.

    Unknown names are kept as written (without bracket suffixes), so a new
    exercise shows up in the history without a mapping entry.
    """
    from app.utils.sanitize import escape_for_prompt

    names: set[str] = set()
    for match in _SET_LINE_RE.finditer(text):
        name = re.sub(r"\([^)]*\)", "", match.group("name")).strip(" *_")
        if not name:
            continue
        lower = name.lower()
        aliased = [c for c, kws in _LINE_ALIASES.items() if any(k in lower for k in kws)]
        if aliased:
            names.update(aliased)
        elif not any(k in lower for kws in _EXERCISE_KEYWORDS.values() for k in kws):
            names.add(escape_for_prompt(name, max_len=80))
    return names


# A dose that turns a line without "Name:" into an exercise line ("Dead Bug
# 10x", "Side Plank 30 s", "Curl-up 6/4/2").
_DOSE_RE = re.compile(
    r"\d\s*[x×]|\d/\d|\d\s*(?:s|sek|sec|min|m|wdh|reps?|sätze|sets|runden|rounds)\b",
    re.IGNORECASE,
)


def _exercise_name(line: str) -> str:
    """Return the name part of an exercise line, or "" for prose.

    The name ends at the first ":" or "|"; without a ":" also at a spaced dash
    that follows the dose ("Name 2m — cue"). Cue text may mention exercises
    that were not performed ("Box Jumps only after clearance"), so it is never
    searched. A line with neither separator counts only when it carries a dose.
    """
    bare = re.sub(r"\([^)]*\)", "", line)
    name = re.split(r"[:|]", bare, maxsplit=1)[0]
    head = re.split(r"\s[—–-]\s", name, maxsplit=1)[0]
    if head != name and _DOSE_RE.search(head):
        return head
    if name != bare or _DOSE_RE.search(name):
        return name
    return ""


# Markers that delimit warm-up / cool-down so a wrist-curl in the WU doesn't
# count as a Grip-session anchor. Same logic as `_strip_warmup_cooldown` in
# the context builder — duplicated here so the type-history scanner does
# not depend on the context-builder module.
_WU_MARKERS = ("warm-up", "warmup")
_CD_MARKERS = ("cool-down", "cooldown")
_MAIN_MARKERS = ("hauptteil", "main")


def _hauptteil_text(notes: str) -> str:
    """Return only the HAUPTTEIL / Main portion of a workout description."""
    if not notes:
        return ""
    lower = notes.lower()
    # Cut off cool-down first
    for cd in _CD_MARKERS:
        idx = lower.find(cd)
        if idx > 0:
            notes = notes[:idx]
            lower = lower[:idx]
            break
    # Start at HAUPTTEIL / Main if present
    for main in _MAIN_MARKERS:
        idx = lower.find(main)
        if idx > 0:
            return notes[idx:]
    # Fallback: strip the first warm-up block (everything up to first blank
    # line after WARM-UP) — heuristic, conservative.
    for wu in _WU_MARKERS:
        idx = lower.find(wu)
        if idx >= 0:
            blank = notes.find("\n\n", idx + len(wu))
            if blank >= 0:
                return notes[blank:]
    return notes


def _extract_exercises_seen(description: str | None) -> list[str]:
    """Return the exercise names trained in the HAUPTTEIL portion.

    Two sources: the keyword mapping (matched against the exercise name of each
    main-section line) and every "<Name>: <n>x<m>" line, mapped or not.

    Surfaces the "what was actually trained" signal that specialists need to
    answer "when did the athlete last do exercise X?" — the field reaches
    the specialist briefing unfiltered, so a glance at `exercises_seen` per
    session avoids re-scanning prose. Ordered alphabetically for stable
    diffing across runs.
    """
    if not description:
        return []
    main_text = _hauptteil_text(description)
    if not main_text:
        return []
    names = "\n".join(_exercise_name(line) for line in main_text.splitlines()).lower()
    seen: set[str] = _set_line_names(main_text)
    for canonical, keywords in _EXERCISE_KEYWORDS.items():
        if any(kw in names for kw in keywords):
            seen.add(canonical)
    return sorted(seen)


# A session average mixes warm-up, cool-down, strides and jog recoveries into one
# number, and the mixture differs from session to session. Comparing two such
# averages therefore compares the *structure* of the sessions, not the athlete's
# performance — a shorter warm-up alone moves the figure. The blocks below give
# the specialists and the coach a like-for-like unit: the main continuous effort,
# and the work intervals of a structured session.
#
# Drift incident (the reason this exists): an easy run was called "no faster than
# two weeks ago" from session averages that happened to match. On the main block
# the same two runs were 14 s/km apart. The athlete caught it.
_MAIN_BLOCK_MIN_S = 300  # below this a lap is a warm-up, a drill or a stride
_WORK_BLOCK_MIN_S = 180  # an interval worth comparing on its own


def _block_stats(lap: dict, hr_prefix: str = "block") -> dict | None:
    """Duration / distance / pace / HR of one lap, or None when unusable.

    HR keys carry their scope (``main_block_avg_hr`` vs ``block_avg_hr`` vs
    the session-level ``session_avg_hr``): the same name on two levels with
    different values was read as one number (coach audit 2026-11-08).
    """
    duration = lap.get("moving_time") or lap.get("elapsed_time")
    distance = lap.get("distance")
    if not duration or not distance:
        return None
    return {
        "duration_min": round(duration / 60, 1),
        "distance_km": round(distance / 1000, 2),
        "avg_pace_min_km": _pace_min_km(distance / duration),
        f"{hr_prefix}_avg_hr": lap.get("average_heartrate"),
        f"{hr_prefix}_max_hr": lap.get("max_heartrate"),
    }


def _extract_blocks(intervals: list[dict] | None) -> tuple[dict | None, list[dict]]:
    """Split an activity's laps into (main block, work blocks).

    `main_block` is the longest work lap and is the right comparison unit for a
    continuous session. `work_blocks` carries every work lap long enough to mean
    something on its own, so a structured session can be compared interval by
    interval instead of through an average that includes its recoveries.

    Returns (None, []) when the activity carries no lap data — the caller then
    falls back to the session average and must say so.
    """
    if not intervals:
        return None, []
    work = [
        lap
        for lap in intervals
        if (lap.get("type") or "WORK").upper() == "WORK"
        and (lap.get("moving_time") or lap.get("elapsed_time") or 0) >= _WORK_BLOCK_MIN_S
    ]
    if not work:
        return None, []
    blocks = [b for b in (_block_stats(lap) for lap in work) if b]
    longest = max(
        work, key=lambda lap: lap.get("moving_time") or lap.get("elapsed_time") or 0
    )
    main = _block_stats(longest, hr_prefix="main_block")
    if main and (longest.get("moving_time") or longest.get("elapsed_time") or 0) < _MAIN_BLOCK_MIN_S:
        main = None
    return main, blocks


def _slim_activity(activity: dict, *, is_endurance: bool = False) -> dict:
    """Reduce a full activity to the fields specialists actually need.

    Base (all types): date, name, duration_min, description, tags, primary_zone.
    Endurance extra: session_avg_hr, session_max_hr, decoupling, avg_pace_min_km,
    main_block (main_block_avg_hr …), work_blocks (block_avg_hr …).
    Messages (endurance only) are preserved if already attached.

    `description` and `messages` flow directly into the specialist briefing.
    Since both coach-authored content and externally-writeable fields
    (athlete edits, third-party sync roundtrips) are mixed in, external text
    fields are sanitised before the briefing (LLM injection hardening — same
    vector as athleteFeedback).
    """
    from app.utils.sanitize import escape_for_prompt

    # Manual (Tricorder ✓) activities carry no description of their own; the
    # text lives on the paired event, attached by `_attach_event_descriptions`.
    description_raw = effective_description(activity) or None
    # Full workout descriptions (Pull + Grip + Schulter-AR + Bizeps + Core) regularly
    # reach 2–4 KB. The previous 1200-char cap silently dropped trailing blocks —
    # the specialist then saw only WU + start of HAUPTTEIL, missed e.g. Bizeps-Curl
    # in the Schulter-AR section, and mis-cited "letzte Bizeps-Einheit" by one
    # session. 5000 chars covers the longest historical session in this repo
    # with headroom; sanitization (zero-width-char strip, control-char escape)
    # still runs.
    description = (
        escape_for_prompt(description_raw, max_len=5000) if description_raw else None
    )

    slim: dict = {
        "date": activity_date(activity),
        "name": escape_for_prompt(activity.get("name") or "", max_len=120) or None,
        "duration_min": round(activity.get("moving_time", 0) / 60) or None,
        "description": description,
        "tags": activity.get("tags"),
        "primary_zone": _compute_primary_zone(activity),
        "exercises_seen": _extract_exercises_seen(description_raw),
    }
    if description_raw and not (activity.get("description") or "").strip():
        slim["description_source"] = "paired_event"
    if is_endurance:
        slim["session_avg_hr"] = activity.get("average_heartrate")
        slim["session_max_hr"] = activity.get("max_heartrate")
        slim["decoupling"] = activity.get("decoupling")
        slim["avg_pace_min_km"] = _pace_min_km(activity.get("pace"))
        # Session averages stay in the payload because volume and drift are
        # session-level properties — but they are NOT the comparison unit for
        # pace or HR. See _extract_blocks.
        main_block, work_blocks = _extract_blocks(activity.get("icu_intervals"))
        slim["main_block"] = main_block
        slim["work_blocks"] = work_blocks or None
        slim["comparison_unit"] = (
            "main_block" if main_block else "session_average (no lap data — say so when comparing)"
        )
    if "messages" in activity:
        # Activity-Messages (coach-feedback) — gleicher Sanitization-Pfad.
        slim["messages"] = [
            {
                **m,
                "content": escape_for_prompt(m.get("content") or "", max_len=1500),
            }
            for m in (activity["messages"] or [])
        ]
    return slim


def _is_endurance(directive: dict) -> bool:
    return directive.get("type") in ENDURANCE_TYPES


def _match_complementary(activity: dict, directive_tags: list[str]) -> bool:
    """Return True if activity shares at least one tag with the directive."""
    activity_tags = set(str(t).lower() for t in (activity.get("tags") or []))
    directive_tag_set = set(t.lower() for t in directive_tags)
    # Match on complementary tags only
    return bool(activity_tags & directive_tag_set & COMPLEMENTARY_TAGS)


def _match_endurance(activity: dict, directive: dict) -> bool:
    """Return True if activity type matches the directive type (via TYPE_ALIASES)."""
    act_type = activity.get("type", "")
    dir_type = directive.get("type", "")
    return _matches_type(act_type, dir_type)


def _filter_activities(activities: list[dict], directive: dict) -> list[dict]:
    """Filter activities list to matching workout type/tags, sorted newest-first."""
    directive_tags = directive.get("tags") or []
    if _is_endurance(directive):
        matches = [a for a in activities if _match_endurance(a, directive)]
    else:
        matches = [a for a in activities if _match_complementary(a, directive_tags)]
    # Sort newest first
    return sorted(matches, key=lambda a: a.get("start_date_local", ""), reverse=True)


async def _fetch_extended_activities(athlete_id: str, current_date: str, weeks: int = 8) -> list[dict]:
    """Fetch activities for a wider window if needed."""
    today = date.fromisoformat(current_date)
    oldest = (today - timedelta(weeks=weeks)).isoformat()
    client = CachedIntervalsClient(athlete_id)
    return await client.get_activities(oldest, current_date)


async def _attach_event_descriptions(client, sessions: list[dict]) -> list[dict]:
    """Add ``event_description`` to activities that have no text of their own.

    Fail-soft: an unreachable event leaves the activity as it was.
    """

    async def _one(activity: dict) -> dict:
        event_id = activity.get("paired_event_id")
        if (activity.get("description") or "").strip() or not event_id:
            return activity
        try:
            event = await client.get_event(str(event_id))
        except Exception:
            logger.warning(
                "fetch_type_history: could not fetch paired event %s of activity %s",
                event_id, activity.get("id"),
            )
            return activity
        return {**activity, "event_description": (event or {}).get("description")}

    return list(await asyncio.gather(*[_one(s) for s in sessions]))


async def fetch_type_history(
    athlete_id: str,
    date_str: str,
    directive: dict,
    existing_activities: list[dict],
    max_sessions: int = 3,
) -> list[dict]:
    """Return up to max_sessions most-recent activities matching directive type/tags, with messages."""
    matches = _filter_activities(existing_activities, directive)

    # If fewer than desired, extend search to 12 weeks
    if len(matches) < max_sessions:
        logger.info(
            "fetch_type_history: only %d matches in 4-week window, extending to 12 weeks", len(matches)
        )
        extended = await _fetch_extended_activities(athlete_id, date_str, weeks=12)
        matches = _filter_activities(extended, directive)

    sessions = matches[:max_sessions]
    sessions = await _attach_event_descriptions(CachedIntervalsClient(athlete_id), sessions)

    # Messages only exist for endurance activities (Run/Ride)
    is_endurance = _is_endurance(directive)
    if not is_endurance:
        return [_slim_activity(s, is_endurance=False) for s in sessions]

    client = CachedIntervalsClient(athlete_id)

    async def _enrich(activity: dict) -> dict:
        act_id = str(activity.get("id", ""))
        if not act_id:
            return {**activity, "messages": []}
        try:
            messages = await client.get_activity_messages(act_id)
        except Exception:
            logger.warning("fetch_type_history: could not fetch messages for activity %s", act_id)
            messages = []
        intervals = activity.get("icu_intervals")
        if intervals is None:
            # Neither the activity list nor GET /activity/{id} carries laps —
            # they come from a dedicated endpoint. Without them every pace/HR
            # comparison silently falls back to the session average.
            try:
                intervals = await client.get_activity_intervals(act_id)
            except Exception:
                logger.warning(
                    "fetch_type_history: could not fetch laps for activity %s — "
                    "comparison falls back to session average",
                    act_id,
                )
                intervals = None
        return {**activity, "messages": messages, "icu_intervals": intervals}

    enriched = await asyncio.gather(*[_enrich(s) for s in sessions])
    return [_slim_activity(a, is_endurance=True) for a in enriched]
