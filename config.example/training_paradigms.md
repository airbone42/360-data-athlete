# Training paradigms & rules

> **Framework defaults.** This file describes generic training theory
> (polarized / pyramidal, intensity control, trail / ninja peaking, tag
> system). Concrete BPM values or athlete-specific examples (injury
> blocks, weekly templates) live in `config/athlete_status.md`,
> `config/athlete_static.md` and the wrapper version of this file.
> Athlete-specific content in `config/training_paradigms.md` overrides
> the defaults defined here via the loader fallback
> (`CONFIG_DIR → CONFIG_FALLBACK`).

## HR zones
The heart-rate zones are loaded dynamically from intervals.icu and reach
the agents as `hrZones` in the `fetch_context.py` output.

**Research anchor:** [HRV & RHR baseline — methodology, LTHR derivation](../research/hrv-rhr-baseline-methodology.md)

## Polarized training (build phase)
- 80 % of **training time** in Z1–Z2 (easy) — Seiler's ratio is a
  time/volume share, not a session count. The system computes it that way
  too (`zones.py` sums seconds per zone); "2 of 7 sessions are hard" is a
  different number and not the criterion.
- 20 % in Z4–Z5 (hard)
- **Z3 is not the primary stimulus zone, but not forbidden either.**
  Targeted threshold work is legitimate — as a deliberate session, not as
  drift. Where a race pace sits in Z3/Z4 (half marathon and shorter for
  most trained runners), race-specific work necessarily lives there.
- After 2–3 consecutive easy sessions a hard session can follow, provided
  the readiness signals are clear (see §Intensity control — the gate is
  relative to CTL, not an absolute TSB value)

**Sources:** Seiler 2010 (*Int J Sports Physiol Perform*) — observational
analysis of elite endurance athletes converging on a ~80/20 distribution;
Stöggl & Sperlich 2014 (*Front Physiol*) — RCT showing polarized > threshold/
high-volume/HIT in trained endurance athletes; Stöggl & Sperlich 2015
(*Front Physiol*) — meta-review.

**Research anchor:** [Polarized training — Seiler 80/20, RCT evidence](../research/polarized-training-seiler.md)

## Pyramidal training (8–10 weeks before competition)
- 70–80 % in Z1–Z2 (easy)
- 15–20 % in Z3–Z4 (moderate / threshold)
- 5–10 % in Z5 (high intensity)
- Z3 and Z4 are trained deliberately (not avoided), often as tempo runs
  or threshold intervals
- After 2–3 easy sessions a threshold or high-intensity session can
  follow, provided the readiness signals are clear (see §Intensity
  control — the gate is relative to CTL, not an absolute TSB value)

**Sources:** Treff et al. 2019 (*Eur J Sport Sci*) — pyramidal vs polarized
in rowing; Casado et al. 2022 (*J Strength Cond Res*) — pyramidal effective
for sub-elite distance runners in marathon prep.

**CTL threshold for switching modes:**
- Default: CTL ≥ 50 (sufficient volume base for threshold work)
- Adjusted (in-season build-up): CTL ≥ 35 is enough when race distance
  ≤ half marathon and a peak CTL is realistically unreachable
- B races (e.g. mid-season trails): no switch — race on current form,
  stay polarized

**Sources:** Coggan & Allen 2019, *Training and Racing with a Power
Meter* (3rd ed.) — Performance Manager Chart, CTL/ATL/TSB framework.

**Research anchor:** [Pyramidal distribution — evidence, Treff & Casado](../research/pyramidal-distribution.md)

## Recovery run — a distinct intensity class (not "slow easy")
A recovery / regeneration run is **not** a slow easy run and **not** an
aerobic stimulus — it is its own class, aimed at blood flow and keeping
tired legs moving after a hard day.

- **Ceiling: upper Z1** (≈ ≤ 72 % HRmax, i.e. *below* the Z2/easy floor).
  Z1 is the **target**, not a minimum to beat. HR drifting up into Z2/Z3 on
  a recovery run is the real error — running it *too fast* is the common
  mistake, *too slow* almost never is.
- **Duration:** ~20–40 min. **Trigger:** the day after a quality/hard
  session, or on a deliberate easy day.
- **Lower bound is biomechanical, not HR:** there is no "too slow" by HR —
  the only floor is form. If cadence drops / overstriding creeps in at very
  slow pace, switch to a walk rather than force a jog.
- **Steering:** HR ceiling (upper Z1) or by feel ("very easy"); never a Z2
  pace/HR corridor (that produces the run-faster-to-hit-Z2 error).

**Research anchor:** [Recovery-run intensity](../research/recovery-run-intensity.md)

## Intensity control — TSB thresholds in one place

**Read this table before quoting a TSB number anywhere else.** The
thresholds below serve different decisions and are not interchangeable;
they were previously scattered across five files, and the same figure
meant different things in different places.

| Decision | Threshold | Where it lives |
|---|---|---|
| Green light for a hard session | see the **relative rule** below, not an absolute TSB | this file |
| Red flag in `intensityReadiness` | TSB < −10 | `context_builder._compute_intensity_readiness` |
| Convergence signal, one of three markers | TSB < −15 sustained | `recovery_protocol.md` |
| Immediate reduction to Z1 or rest | TSB < −20 | this file, `training_rules_endurance.md`, `training_rules_strength.md` |
| Deload override, rolling 7-day mean | TSB < −25 | `recovery_protocol.md`, `load_cycles.py` |
| Deload override, 3+ consecutive days | TSB < −30 | `recovery_protocol.md`, `load_cycles.py` |
| Taper target on race day | TSB +5 … +15 (event-dependent) | `competition_plan.md` |

**The green-light rule is relative, not absolute (corrected).** An earlier
version demanded "TSB > 0" for intensity and "TSB > −5" for a hard session
after 2–3 easy ones. Those are **taper criteria used as build-phase
gates**: in a build block TSB sits negative by design, so the rule forbade
quality exactly when it does its work. Two override layers grew on top of
it instead of the rule being fixed.

TSB is `CTL − ATL`, and a single session's ATL contribution does **not**
scale with CTL. At CTL 26 one key session can push TSB to −20; the same
session at CTL 100 is unremarkable. An absolute gate therefore fires
spuriously at exactly the CTL where an athlete is rebuilding.

- **Read TSB relative to CTL.** A useful working form is `TSB / CTL`:
  around −0.2 is normal build-phase fatigue, and the hard floor (−20
  absolute) still applies as a safety net regardless.
- **The stop signals stay absolute** — TSB < −20 for the day, the deload
  overrides at −25 / −30. They mark genuine accumulation, not the normal
  cost of a stimulus.
- Athlete-specific escape hatches (e.g. "ignore CTL below X") belong in
  `config/athlete_status.md`, not here.

**Sources:** Bourdon et al. 2017 (*Int J Sports Physiol Perform*) —
fatigue / freshness monitoring with TSB; Bellenger et al. 2016 (*Sports
Med*) — HRV as a recovery proxy in endurance athletes. Note that neither
source prescribes a numeric TSB gate; the values above are operating
conventions, not literature thresholds.

## HM-pace / race-pace HR — pace leads, HR is a duration-band cap

For a half-marathon-pace (race-pace) training block, **pace is the
target; HR is a guardrail `cap`, never the target.** Race HR runs higher
than training HR at matched pace because of pre-start sympathetic arousal
(elevated catecholamines/HR *before* the gun) plus cardiac drift over the
full distance — neither present on a short, fresh training rep. So
"chasing race HR" on a short rep is an **anti-pattern**: it forces pace
above race pace to reach a HR the athlete cannot yet hit.

A maximal, well-paced HM averages **~93–95 % LTHR (~89–92 % HRmax)**,
settling at **~88–92 % LTHR** in the first third and drifting to
**~95–98 % LTHR (≈ LTHR)** in the final third (typical drift +4–6 bpm
1st→2nd half; heat amplifies). The event *average* is therefore wrong as
a single training cap. Pick the cap by block length:

| HM-pace block | HR `cap` |
|---|---|
| 2–4 km, fresh | ~88–93 % LTHR (HR below race HR is expected) |
| 4–8 km | ~92–96 % LTHR |
| 8–12 km continuous (race-sim, off fatigue) | ~94–98 % LTHR |

In heat / off fatigue, HR drifts up for the same pace → do not force pace
down to chase the band; pace + RPE lead, HR is the drift/decoupling
signal. Athlete-specific absolute-bpm bands live in
`config/athlete_status.md`.

**Source:** [HM race HR vs. training HR](../research/hm-race-hr-and-training-hr.md)
(Esteve-Lanao 2022, Díaz 2019, Cerutti 2018; Friel %LTHR zones).

## Pace / GAP — source hierarchy for run analysis (MANDATORY)

For every run analysis with a hilly profile (>5 m elevation gain / km),
Grade-Adjusted Pace (GAP) MUST be evaluated instead of avg-pace alone —
otherwise uphill / downhill segments distort the efficiency assessment
in both directions (uphill-slow is praised as "too slow", downhill-fast
is read as "particularly efficient"). FIT-lap elevation values are
routinely distorted by GPS drift — another reason to use GAP rather
than a naive pace × elevation mix.

**Source hierarchy (best → worst for pace / GAP analysis):**

| Source | avg-pace | Native GAP | Distance smoothing | Use |
|--------|----------|-----------|--------------------|-----|
| **intervals.icu** (gap_model enabled) | raw FIT | ✓ (`gap_model`) | no | **Canonical for GAP** — enable in sport settings |
| **Garmin Connect** | raw FIT | ✗ (Connect-IQ third-party only) | no | Good for raw pace, no GAP |

**Operational rule (head coach + specialists):**
- Run analysis with elevation (>5 m/km) → **GAP (Grade Adjusted Pace, intervals.icu)** as the primary
  pace reference; requires `gap_model` enabled in intervals.icu sport settings
- Raw FIT pace (intervals.icu default without `gap_model`) only as a secondary value, never
  as a sole efficiency statement
- Always distrust FIT-lap elevation — on conflict with the activity
  summary (intervals.icu `total_elevation_gain`), follow the activity
  summary
- Pace praise in coaching feedback ONLY when GAP + HR together support
  it, not avg-pace alone

**Typical drift patterns that motivate this rule:**
- Z2 run on a hilly forest path; avg-pace gets praised as "economical"
  while FIT-lap-ascent is GPS-drift-inflated, GAP (Grade Adjusted Pace, intervals.icu)
  is significantly stretched against avg-pace, and the downhill share inflates
  the avg number.
- Takeaway: GAP (Grade Adjusted Pace, intervals.icu) is the canonical source for any
  pace assessment involving elevation.

**A number quoted in a past analysis is not a source (MANDATORY).**
The rules above govern how a figure is derived *the first time*. They do
not protect the second time, because a persisted coaching note, activity
message or NOTE event is prose: once a distorted elevation figure has
been written into one, it reads back as established fact and quietly
becomes the baseline for a later comparison — with the source hierarchy
never consulted, since nobody is looking at the FIT file any more.

When a later analysis compares against an earlier session, re-derive the
comparison values (elevation, distance, pace, HR) **from that session's
activity record**, never from the text of its stored analysis. Treat
figures inside persisted prose as narrative, not as data. When such a
figure is found to be wrong, correct the persisted text as well —
otherwise the same error is re-imported on the next comparison.

**Research anchor:** [GAP (Grade Adjusted Pace) — intervals.icu gap_model & canonicity](../research/strava-vs-intervals-gap.md)

## HRV readiness (`hrvReadiness` — 7d-rolling ln-rMSSD vs 60d normal band)

`fetch_context.py` provides the top-level field `hrvReadiness`: the 7-day
rolling mean of ln-rMSSD classified against a 60-day normal band (mean ±
0.5·SD of the daily values). Replaces the retired load→HRV forecast — load
is no longer a predictor, only a parallel CTL/TSB stream.

**Fields:**
- `verdict`: `clear` | `above` | `watch` | `hold` | `insufficient_data`
- `days_below`: consecutive days the rolling mean is below the band
- `rolling_mean_ms`, `band_low_ms`, `band_high_ms`: 7d mean + band (back-transformed)
- `cv`, `n_ref`: within-athlete CV + valid daily values in the 60-day window

**Rules for planner / specialists:**
- `clear` → rolling mean inside the normal band, continue the planned stimulus
- `above` → above the band, good recovery/adaptation; a slight bump is fine
  if other signals agree
- `watch` → 1–2 days below band, soft signal: proceed, note it in
  `coaching_notes`, ask about confounders
- `hold` → 3+ consecutive days below band, hard signal: recovery is the
  default (aligned with the combined HRV+RHR overload trigger)
- `insufficient_data` → <30 valid daily values in the 60-day window: band
  not computable, fall back to the 90d-median+5% logic; **neither** green
  light **nor** red flag
- Look at multi-day patterns, do not overinterpret single values

**Advisory field `hrvCvTrend`:** day-to-day CV trend
(`rising`/`stable`/`falling`) as an early non-functional-overreaching hint
(Plews 2012) — informational only, **not** a hard trigger.

**Top-level field `hrvReviewPending`:** set when `hrvReadiness.verdict` is
`watch`/`hold` and no `HRV-Review` NOTE yet covers the below-band window.
Head coach asks the athlete during `/wellness` or `/training` (once per
day) about external factors.

## Cool-down after intense sessions

- **Goal:** active lactate clearance — no HR target, no shuffling
- **Tempo:** easy running at "comfortable" feel, even if HR is still in
  the Z2 range
- **Don't:** force HR below the individual Z1 ceiling by going extremely
  slow — that degrades biomechanics without added benefit
- **Duration:** 10–15 min; HR drops into Z1 physiologically on its own
  once the body has recovered
- **intervals.icu format:** cool-down as a pace step (e.g. "10min easy") —
  no HR-zone target (same principle as warm-up)
- **For analysis:** high GCT during cool-down is normal (slow tempo =
  higher GCT), not a fatigue indicator per se

## Cardiovascular startup (cardiac drift)
- During the first ~10 minutes of a run, HR rises with a physiological
  delay (cardiac output lag)
- **Warm-up in intervals.icu format: no HR-zone target** — otherwise the
  watch triggers a false alarm even though pace and effort are correct
- HR orientation for the athlete may stand in the description text, but
  never as a zone target in the workout step
- For analysis: ignore the first 10 minutes of a run in HR evaluation

## Heat calibration for easy / Z2 (pace penalty at a fixed HR)

Holding a heart-rate ceiling in warm conditions buys a slower pace. That
is the expected physiological cost, not underperformance, and it is a
*different* phenomenon from the cardiac startup above: startup and drift
grow across the session, a heat penalty is a level shift present from the
first minutes.

**Rule of thumb (unacclimatised):**

```
expected_pace_loss_pct ≈ (0.3 … 0.5) × °C_delta × humidity_factor × acclim_factor
```

- `°C_delta` — versus a ~10–15 °C reference (or versus the cool-weather
  session being compared against)
- `humidity_factor` — ×1.0 below a ~15–18 °C dew point, ×1.3–1.8 above
  it. **Dew point beats air temperature** as the reference quantity:
  below that threshold a degrees-only rule carries, above it humidity has
  to be counted. The factor is a magnitude, not a precise step.
- `acclim_factor` — ×1.0 unacclimatised, ×0.5–0.7 once adapted.
  Adaptation takes 10–14 days of repeated heat exposure.

**Reading an observed offset** — a band, not a threshold. No source
supports an "above X % it is no longer heat" cut-off:

| Observed vs. expected band | Reading |
|---|---|
| within ±50 % | fully explained by the environment; no review |
| 1×–2× the band | grey zone; one data point decides nothing, check cross-signals or wait for a second session |
| above ~2×, or large with little temperature delta | consider other causes: accumulated fatigue, subclinical illness, sleep debt, dehydration, fuel depletion |

**A pace offset on its own is never a form signal.** With HRV, RHR trend
and subjective markers unremarkable, a single offset — however large —
does not support a fatigue diagnosis; that needs a second independent
signal (RPE inflated at the same pace, `hrvReadiness ∈ {watch, hold}`
over several days, RHR trending up, prolonged HR recovery, or symptoms
in `athleteFeedback`).

**Planning consequence:** heat is a reason to run slower, not shorter.
The levers are slot placement, shade/surface and hydration — not a volume
cut. Duration stays on the phase band.

Source: [heat-pace-penalty-at-fixed-hr.md](../research/heat-pace-penalty-at-fixed-hr.md)

## Intra-session carbohydrate — the ceiling, and which question sets the dose

Three different questions produce three different doses, and answering the
wrong one is how a session ends up under- or over-fuelled. Ask in this order:

1. **Is this a race rehearsal?** In a race build-up, a long run's dose is
   derived **backwards from the planned race-day dose** — product, amount and
   minute anchors — not from the session's energy need. The error direction is
   counter-intuitive: taking *more* in training than on race day is gut
   training; taking *less* and meeting the target dose for the first time on
   race day is the mistake.
2. **If not a rehearsal, what does the session actually need?** At low
   intensity the carbohydrate oxidation rate is proportionally lower, and the
   textbook band is explicitly adjusted downwards for it. A single gel on a
   90-minute Z2 run is not an error on energy grounds.
3. **Only then: what is the ceiling?** Below.

**Ceiling by duration** — an upper bound, not a target:

| Race / session duration | Population ceiling |
|---|---|
| < 3 h | **60 g/h** |
| > 3 h | **90 g/h** |

Above 90 g/h the benefit plateaus while the cost keeps rising — measured
oxidation *efficiency* falls, the unoxidised remainder stays in the gut, and
escalating further means either more concentration (malabsorption) or more
fluid (hyponatremia risk, which carbohydrate in the bottle does **not**
protect against). There is no inverted U to find: the curve is a plateau in
benefit and a monotone rise in cost.

**Exceeding 90 g/h needs all four, documented:** a duration class above 3 h ·
four weeks of gut training at the target rate · at least two rehearsals at the
exact race-day dose · a glucose:fructose mix (roughly 0.8:1 to 1:1, not
optional at that rate). Missing two of the four → drop back to the ceiling.

**Know how thin the base is.** The ceiling rests on a measured oxidation
saturation plus an expert synthesis — not on a meta-analysis, and **not** on
replicated running evidence above 90 g/h: the positive 120 g/h running data is
two analyses of a single event cohort. That thinness argues *for* the limit
rather than against it, since a narrow base supports a bound more easily than a
licence. Individual practice above the ceiling is an athlete datum and belongs
in `config/athlete_static.md`; it does not raise the number the coach
prescribes to someone else.

Sources:
[carbohydrate-upper-limit-and-overfueling-by-duration-and-modality.md](../research/carbohydrate-upper-limit-and-overfueling-by-duration-and-modality.md)
· [long-run-carbohydrate-dose-and-gut-training-90-150min.md](../research/long-run-carbohydrate-dose-and-gut-training-90-150min.md)
· [fueling-hydration-heat-threshold-70min.md](../research/fueling-hydration-heat-threshold-70min.md)
(the 70-minute note's "not yet performance-relevant" applies to **that**
duration class only and does not scale)

## Warm-up priming before quality sessions

A pure easy Z1–Z2 warm-up does NOT prime VO2 on-kinetics. Without
progressive heavy spikes the first work reps run under a slow
primary-VO2 response and fall below the time-above-90 %-VO2max band —
which for short-rep formats (30/15, 30/30) is the whole stimulus. Every
quality warm-up therefore ends with priming spikes before the first work
rep.

Generic template (after the easy build):

- Easy build: **10–15 min Z1–Z2**.
- Heavy spikes: **2–3 × 60–90 s heavy** (bike ~90–100 % FTP / ~85 % MAP;
  run ~CV / threshold pace), **60–90 s easy** between.
- Optional neuromuscular touch: **3–5 × 10–15 s** brisk (bike sprint at
  moderate cadence; run stride).
- **Rest before the first work rep: 3–10 min easy** (shorter → residual
  fatigue, longer → the VO2-kinetic effect decays).

Necessity by session class: **VO2max short (30/15, 30/30) → MANDATORY**;
**VO2max long (4×4, 5×3) → recommended**; **Threshold (Z4) → optional**
(one submaximal 2–3 min build into threshold pace suffices); **Easy /
Recovery / Long → none** (end-of-easy-run strides remain a separate tool
for the *next* quality day, see `strides-protocol.md`). On the bike the
spikes carry a **watt** target, not HR-only. Mechanical enforcement:
`validate_plan.py::check_quality_warmup_priming` (R019) warns when a
short-rep VO2max session has no warm-up spike.

**Research anchor:** [Warm-up priming before intervals](../research/warmup-priming-intervals.md)

## Zone validation with Polar H10 (DFA-α1 method)

If zones are uncertain (see triggers below), the athlete is advised at
the next Z2 run to wear an **RR-capable chest strap** (e.g. Polar H10)
instead of a wrist / optical HR sensor. With such a sensor DFA-α1
(Detrended Fluctuation Analysis) lets the aerobic (VT1) and anaerobic
threshold (VT2 / LTHR) be validated in training.

**Science:** DFA-α1 = 0.75 → VT1 (±4–7 bpm accuracy, r > 0.88); DFA-α1
= 0.5 → VT2 / LTHR (r ≈ 0.85). Both thresholds capturable in a single
run (Rogers et al. 2021, Doerr et al. 2021).

**Triggers for H10 recommendation** (one is enough):
- Last zone validation (`lastZoneValidation` in `athlete_status.md`)
  > 10 weeks ago
- Training break > 3 weeks (implicit threshold drift)
- CTL growth > 15 % since last validation
- Athlete reports: "Z2 feels too easy / too hard"
- Rebuild after injury / illness (> 2 weeks off)

**Test protocol (for coach-analyst or planner hint):**
1. Put on an RR-capable chest strap, wet electrodes 10–15 min before
   the test
2. DFA-α1 live app (e.g. Fatmaxxer on Android/iOS) → connect strap via
   BLE → DFA-α1 displayed live
3. Run: 10 min easy Z1, then every 3–5 min raise pace by ~10 s/km until
   above LTHR
4. DFA-α1 = 0.75: aerobic threshold (new Z2 ceiling); DFA-α1 = 0.5:
   LTHR (new Z4 ceiling)
5. Post-hoc analysis: export RR data from the strap app → Kubios HRV
   (free) for precise evaluation

**When to repeat:** every 8–10 weeks, after breaks > 3 weeks, after a
CTL jump > 15 %.

**Research anchor:** [DFA-α1 — VT estimation from HRV, Rogers / Doerr protocol](../research/dfa-alpha1-vt-estimation.md)

## Quality run — one definition

Rules that count "quality runs" (R017 weekly Hard-Reiz cap, R034 quality
density, R035 deload gate, `impact_load._is_quality` for the streak) use the
same notion, implemented once in `app/utils/load_progression.py::is_quality_run`:

- a run with structured work in the **threshold class or harder** (`intervals`
  tag, Z4/Z5 HR or >= 95 % LTHR steps);
- a **race** or time trial;
- a **long run with an embedded race-pace / threshold block** of at least
  15 minutes cumulative (working assumption, no source). A pure Z2 long run
  is not a quality run; it still goes through the single-session check (R033).

`long_run_quality_mode` in `athlete_status.md` (`block` default, `all`, `none`)
sets how long runs count in the density rule. Minimum spacing between two
quality runs: 48 h (practitioner convention, `quality_min_spacing_h`).

## Cross-training periodisation — 2 hard stimuli per week with bike decoupling

**When to apply:** as soon as CTL ≥ 20 and the athlete tolerates one
more training stimulus per week than a single run threshold block —
typically during the rebuild after a polarisation deficit (hard share
< 15 %).

### Strategy
- **Stimulus 1:** run threshold (Z4) — sport-specific, 1×/week, typically
  Tuesday or Thursday
- **Stimulus 2:** bike VO2max (Z5) — cross-training, 1×/week, typically
  Saturday
- **Rationale:** two metabolic stimuli per week raise the hard share
  without both producing run impact. The bike decouples the VO2max
  stimulus from run impact → spares Achilles, knees and running legs.
  Run-VO2max transfer from cycling is ~50–70 % (suboptimal but
  metabolically valid).
- **At least one easy day between hard days** (Z1/Z2 or full recovery).

**Research anchor:** [Cross-training VO2max transfer — bike → run, 2-stimulus strategy](../research/cross-training-vo2max-transfer.md)

### Brick run after bike VO2max — MANDATORY when feasible
Right after the bike block, add a 20–60 min easy run. Trains:
- Running economy on pre-fatigued legs (neuromuscular bike → run
  switchover)
- Specific running adaptation that a pure bike stimulus does not deliver
- Lipid oxidation in a pre-loaded muscle metabolism
- Closes the sport-specificity gap vs. a pure run long-run

**Intensity choice by brick purpose:**
- **Long-run simulation (40–60 min brick):** **Z2** (aerobic base, lipid
  oxidation, classical long-run intensity on pre-fatigued legs). Pace
  leads — cardiac drift after the bike is normal, HR in Z2/Z3 is
  physiological. Source: 80/20 triathlon method + classical triathlon
  training literature for endurance bricks.
- **Recovery brick (15–25 min brick):** Z1 (easy, neuromuscular
  switchover, no metabolic stimulus).
- **Race-pace brick (race prep):** Z3 / T-pace, sport-specific stimulus.

NO tempo push, NO ramp-up in the second half — not even at Z2. A
blanket-Z1 rule is too conservative; for a long-sim, HR-pacing in Z1
(due to drift) misses the stimulus and forces a crawl.

**Research anchor:** [Brick running intensity — Z2 vs. Z1 after bike block](../research/brick-running-intensity.md)

### VO2max format choice (bike) — evidence over tradition

Classical 4–5×5min or 5×3min Z5 is robust and easy to pace, but not
optimal for trained cyclists from a sport-science standpoint. From
CTL ≥ 20 onwards and for athletes with ≥3 years of structured endurance
experience, **short intervals (Rønnestad 30/15 or Billat 30/30)** are
evidence-based superior for pure VO2max accumulation:

| Format | Effective time ≥90 % VO2max | Complexity | Ideal for |
|---|---|---|---|
| 4–5×5min Z5 (Helgerud classic) | ~10–12 min | low | First stimulus, pace finding, build phase |
| **5×3min Z5** | ~8–10 min | low | Compromise format during rebuild |
| **Rønnestad 30/15** (3×13×30s/15s) | ~13–15 min | medium (pacing discipline) | Trained cyclists, deep build |
| **Billat 30/30** (8–12×30s/30s) | ~7–8 min | low (simple pacing) | Build, variation, short time |

**Evidence:** Rønnestad & Hansen 2015 — 3×13×30/15 vs. 4×5min: +5 % FTP
gain in 10 weeks, more time ≥90 % VO2max. Billat 1999 — 30/30 reaches
~7:51 min @ VO2max vs. 2:42 min at continuous tempo. Caveat (Skovgaard
et al, Frontiers 2024): if short intervals are "intensified" (>MAP),
time ≥90 % VO2max drops from 5.5 to 3.4 min — worse, not better.

**IMPORTANT — power zone for 30s reps:**

The correct intensity for 30s reps in the 30/15 Rønnestad format is
**~100 % MAP** (Maximum Aerobic Power = lowest power that just elicits
VO2max, ~5-min peak power). MAP in trained cyclists typically equals
**105–120 % FTP**, not 130–145 % FTP. Earlier versions of this document
had 130–145 % FTP as the 30/15 target — that was a mix-up with
anaerobic-capacity zones. Background + primary sources:
[`framework/research/vo2max-short-intervals.md`](../research/vo2max-short-intervals.md).

Concretely:
- **30/15 Rønnestad 30s power: ~100 % MAP, individually 105–120 % FTP**
  (validate the watt anchor via actually completed prior sessions, not
  a pure FTP multiplier). MAP-default estimate when unmeasurable:
  FTP × 1.15.
- **15s rest: ~50 % MAP** (easy spinning, not full recovery)
- **5-min VO2max power (3–5 min intervals):** 95–105 % MAP / 110–120 %
  FTP
- **Pure anaerobic-capacity sessions** (30s all-out, Wingate-style):
  130–145 % FTP — different format, not 30/15

**Common mistake:** running 30s reps in the 30/15 format at 130 %+ FTP
= "intensified short intervals" per Skovgaard 2024 = LESS time above
90 % VO2max, not more.

**Watt-anchor validation via history + compliance obligation:** before
repeating an interval format, read `interval_summary`, `compliance`,
`decoupling` of the most recent same-format session. On compliance
< 95 % OR decoupling > 10 %: reduce volume AND/OR intensity — no 1:1
repeat, unless the athlete's feedback names a one-off cause for the day
(stress, short sleep, illness, heat). How early the session broke decides
how far to reduce.

**Volume scaling by CTL/TSB AND compliance history:**
- CTL ≥ 30 or fully recovered, previous session fully completable:
  3×13×30/15 or 12×30/30
- CTL 20–30 or TSB negative, previous session clean at a smaller
  format: 2×13×30/15 or 8–10×30/30
- CTL < 20 or first stimulus after a break: 5×3min classic (more
  robust, less pacing risk)
- **Rebuild after compliance incident (<95 % previous session):**
  **3×8×30/15 @ MAP range** as re-entry (Coach Ben re-entry "2–3×9 @
  110 % threshold", chosen more conservatively). Three shorter sets
  allow 2× 3-min set pauses → cardiac reset → higher completion
  probability. At equal total-rep budget, empirically: **3×8 > 2×12 >
  1×24** when compliance is fragile.

**Pacing cues WITHOUT a power meter (or under uncertain
power–VO2max correlation):**

Subjective:
- 30s hard phase: "could just hold 30s, but not 45s" — RPE 8.5–9
- Breathing: clearly elevated after 5–10 s, "not speak-capable" at the
  end of the 30s
- Legs: burn noticeably at the end of the 30s; rest barely long enough
  to recover — by design
- Cadence: 90–100 rpm, NO big drop in the 30s — if rpm drops > 15, it
  was too hard

HR signals (delayed at short intervals — not for 1:1 pacing control):
- Reps 1–3: HR typically rises into Z3/Z4 — **that is normal, not too
  little**
- Reps 4–8: HR reaches Z5
- Reps 9–13: HR at max (should stay ≤95 % HRmax)
- HR not yet in Z4/Z5 after rep 5 → intensity UP
- HR already at max after rep 3 → too hard, intensity DOWN
- HR plateaus high + legs fail + rpm drop > 15 → abort the set,
  stimulus was sufficient

Across sets:
- If set 1 holds cleanly and set 2 becomes impossible after rep 5 → 2
  sets is the ceiling, not 3
- If both sets are "controlled hard" — next time raise intensity +5 %
  or consider a 3rd set

**Research anchor:** [VO2max short intervals — 30/15 format, MAP & time ≥90 % VO2max](../research/vo2max-short-intervals.md) | [MAP & FTP — ramp-test methodology](../research/map-ftp-ramp-test.md)

### What NOT to combine

| Block A | Block B | Reason |
|---|---|---|
| **Plyo + bike VO2max** | same day | Both fast muscular structures — double maximal stress, leg structures overloaded |
| **Threshold run + bike VO2max** | same day | Double metabolic peak, recovery damage |
| **Long run + bike VO2max** | same day | Volume × intensity = quad/glute hammer |
| **Bike VO2max + heavy leg strength** | same day | Quads/glutes completely flat |

Plyo belongs either on an easy run day (gently integrated) or on the
day BEFORE the next recovery day.

### Same-day ordering when two blocks share a stabilising chain

Not every same-day pairing has to be broken up. When two blocks load the
same stabilising chain but only one of them is supposed to produce a
measurement that day, **ordering plus a short buffer does the same job as
separating the days, and costs nothing**.

The rule:

1. **The block carrying the progression step goes first**, on the
   unfatigued chain. The other block runs on its documented anchor with
   no step.
2. **A block that follows on a pre-loaded chain is a contaminated slot.**
   Its RPE is logged but is not a progression trigger; a passed gate
   counts as a conservative lower bound, a failed one does not count at
   all. The set is ended by an observable form criterion, not by the RPE
   ceiling.
3. **If the gate-carrying block cannot go first**, put at least 10–15 min
   between the two blocks and treat the second as contaminated anyway.
4. **Separate days are the more expensive tool for the same job.** Use
   them only when both exercises have to deliver progression data inside
   the same cycle.

Two things this rule is not. It is not a fatigue-carryover argument — the
mechanism is priority ordering: whichever stimulus runs first gets the
capacity. And it is not symmetric: the light-to-heavy direction (the
block with the *lower* demand on the chain first) is the contaminated
one; the reverse order is clean and needs none of this.

Evidence, including the honest limits of the numbers behind it:
`research/side-plank-prefatigue-vs-loaded-carry-same-day.md`.

### Weekly example (CTL ≥ 20, rebuild, polarisation step)
| Day | Content |
|---|---|
| Mon | Mobility / rehab (when routines from `athlete_static.md` risk-zone listings apply) + Pull/Core, plyo if fresh |
| Tue | Easy run Z2 + complementary |
| Wed | Recovery or mobility |
| Thu | **Threshold run** (Z4 5×4 or 5×5, jog recovery 1–3 min — see the rest corridor below) + light complementary activation |
| Fri | Easy run Z1/Z2 + Core/Grip — NO plyo (leg recovery) |
| Sat | **Bike VO2max** (Rønnestad 2–3×13×30/15 or Billat 30/30 by CTL) + 40–60 min brick run Z2 (long-sim) or 20–30 min Z1 (recovery brick) + mobility / rehab |
| Sun | Long Z2 OR recovery bike Z1 (passive recovery, high Z1 volume for polarisation) |

**Threshold-rep rest is a corridor, and the target quantity is cumulative
time at LT2 — not the rest pressure.** Documented for distance running:
1–2 min for Z3 reps of 3–12 min (work:rest 5–3:1), 0:30–3 min for Z4 reps
of 1–6 min (2–1,5:1), with a trend toward *longer* relative rest as
intensity rises. A rest change inside that corridor is not a
re-prescription and does not dilute the session; at iso-effort, longer
rest produced a higher mean running velocity for the same time at
≥ 90/95 % VO2max. Leaving the corridor — rest long enough that the series
becomes repetitions with full recovery — is a different session and must
be named as one. Derivation and sources:
`framework/research/threshold-interval-rest-duration-and-control-variable.md`.

## Trail-specific training

Applies when the race calendar contains trail races (indicator:
`type=Trail`/`Waldlauf` in `competition_plan.md`).

### Intensity blocks
- **Uphill Z4** replaces classical tempo runs: 4–6 × 2–4 min uphill at
  Z4 intensity, walk recovery downhill
- **Downhill technique** as its own block 1×/week: controlled downhill
  running, focus on short ground-contact time and upright posture
  (eccentric quad loading as trail preparation)
- Strides on uneven ground ≥ 1×/week in the last 4–6 weeks before a
  trail race

**Research anchor:** [Hill repeats — uphill intervals, intensity & adaptation](../research/hill-repeats.md)

### Complementary adjustment for trail
- Raise plyo and leg frequency: 3×/week instead of 2× (higher impact
  load downhill)
- Prioritise single-leg exercises (pistol squat, step-up, single-leg
  RDL) for downhill stability
- Increase balance training (trails = uneven ground)

### Tapering trail race
- Last 7 days: drop the downhill block (DOMS risk)
- Last 3 days: only Z1–Z2, short strides ok
- Target TSB: +5 to +15 (same as road)

**Research anchor:** [Downhill running DOMS & taper — downhill block in the last 7d](../research/downhill-running-doms-taper.md)

## Ninja pillars — rotation & cross-pillar locks

The five pillars: **Core**, **Grip**, **Pull** (upperbody), **Push**
(upperbody), **Explosive Power** (plyo). Active phase locks (push block,
achilles phase, etc.) live in `config/athlete_static.md`.

**Cross-pillar locks (next day):**
- **Grip → Pull: locked on the following day** — exhausted forearm
  flexors compromise scapular stabilisation during rowing and sabotage
  any pull-rehab protocol. Pull → Grip on the next day is permitted.
  *Implementation note:* `recovery.py` triggers the lock for the entire
  `upperbody` tag (Pull **and** Push), because the tag system currently
  carries no pull/push distinction. Push is therefore conservatively
  co-locked — not strictly required (Push has no forearm-flexor draw),
  but rarely a problem in practice since Push is typically constrained
  in parallel via a shoulder restriction in `athlete_static.md`.
  Granular separation possible later by extending `VALID_TAGS` with
  separate `pull` / `push`.
- **Never the same pillar on two consecutive days** — independent of
  whether a ⛔ lock is active.

Tags from the last Ninja session must NOT repeat in today's workout
tags. Example: yesterday `["ninja", "core"]` → today no `core` tag, use
`grip` or `upperbody` instead.

## Ninja peaking (before competitions with Ninja elements)

### 3–4 weeks before a Ninja competition
- Raise grip volume: Farmer's Walk, Towel Grip, finger extensors
  lightly daily
- Pillar focus: Grip + Pull (scapular stability) + Core (L-Sit, Hollow
  Hold) — Push only if `athlete_static.md` risk-zones list no lockout
- Drill specific movement patterns: obstacle transfers, Laché
  simulation when feasible

### 1 week before a Ninja competition
- No new volume, no new exercises
- Activation only: short grip sets, scapular mobilisation, core holds
  (Hollow Hold 3×20s)
- Ninja upper body locked from `raceInDays ≤ 2` (CNS + upper-body
  tension)
- Dead Hang: only when no active shoulder / elbow lock is listed in
  `athlete_static.md` — otherwise Towel Grip as a substitute

### Movement clearance after injury
If an active injury in `athlete_static.md` locks a movement pattern
(e.g. overhead hang under a shoulder restriction), clearance runs via
clear functional criteria — not via calendar. Example criteria should
be documented in `config/athlete_static.md` next to the relevant
risk-zone (e.g. "Clearance Dead Hang: pain-free hang at 50 % body
weight for 10s, no clicking").

## Concurrent strength + run interference minimum spacing (double sessions)
**Sources:** Coffey & Hawley (2017), Wilson et al. (2012, MSSE)

For double sessions with WeightTraining + run, the following minimum
spacings apply:
- WeightTraining (general) → run: **≥3h spacing**
- WeightTraining with leg focus (tags: `beine`, `plyo`) → run: **≥6h
  spacing**

Reason: leg strength before a run significantly increases metabolic
interference and CNS fatigue. The spacing enables partial glycogen
resynthesis and reduces mechanical fatigue. **Exception:** pre-fatigue
long-run simulation (Z2 run after moderate leg strength as an
intentional stimulus) — does not apply to quality stimuli
(threshold / VO2max).

**Order: the priority session goes first — there is no universal
sequence.** An earlier version of this file demanded "WeightTraining
ALWAYS before the run, never the other way round". That contradicted the
framework's own research
([concurrent-training-interference.md](../research/concurrent-training-interference.md)
§"What should be changed"), which recommends endurance first on the same
day and, for a quality run, strength no earlier than 6 h afterwards. The
absolutism was the error, not the direction — both orders are right in
their own case:

| Same-day pairing | Order | Why |
|---|---|---|
| **Quality / race-pace run** + strength | **Run first**, strength ≥ 6 h later | Running economy is measurably degraded after leg strength, and the effect bites hardest above ~85 % VO2max — exactly where a quality session lives. Protect the session that carries the adaptation. |
| **Easy / Z2 run** + strength | Strength first is fine | Below the economy-sensitive intensity the residual fatigue costs little, and a Z2 run on pre-loaded legs is a legitimate stimulus in its own right (see the pre-fatigue exception above). |
| Two easy sessions | Either | Spacing governs, not order. |

The minimum spacings above apply in **both** directions.

**Start times** (`workout_parser.py` applies these automatically):
- Standard double-day: strength 06:00 → run 09:30 (06:00 + strength
  duration + 3h)
- Leg-intensive / plyo + run: strength 06:00 → run 12:30+ (06:00 +
  strength duration + 6h)
- Quality run in the day's plan: the run takes the 06:00 slot and the
  strength block follows it at the leg-spacing distance.

**Research anchor:** [Concurrent training interference — strength–run spacing 3h/6h](../research/concurrent-training-interference.md)

## Plyo integration (runners + Ninja)
- As a 5–10 min warm-up block BEFORE a Z2 run: ok (same day, plyo
  first)
- As a stand-alone unit: 48h spacing from intervals
- Long run (>60 min) yesterday: only light plyo as warm-up
- Normal Z2 run yesterday: no obstacle for plyo
- Target frequency: 2–3×/week, 10–20 min is fully sufficient

**Research anchor:** [Plyometrics — frequency, recovery & 48h spacing from intervals](../research/plyometrics-frequency-recovery.md) | [Exercise catalog + between-exercise progression (SSC / tissue selection)](../research/plyometric-exercise-catalog-and-progression.md) | [Progression levels + volume](../research/plyometric-progression-levels.md)

## Neuromuscular activation before sessions
- Before intervals / tempo: strides (3–4×) OR a short plyo sequence —
  equivalent for run performance
- Prefer plyo when explosiveness / tendons are a training goal anyway
  (cross prep, Ninja)
- Before flat Z2: strides are sufficient, plyo optional
- Strides at the END of an easy Z2 ≥ 40 min are the default slot — no
  pre-workout obligation
- Format, frequency, stop conditions + evidence: see
  [framework/research/strides-protocol.md](../research/strides-protocol.md)
  (standard: 4–6× 15–25s @ 85–95 % effort, 60–90s jog/walk recovery,
  2–3×/week)

### PAP rule: what is permitted before threshold / VO2max (MANDATORY)

Post-Activation Potentiation works with **short explosive stimuli**, NOT
with heavy eccentric tendon loading. Concretely:

**Permitted before Z4/Z5 sessions** (PAP-positive, may raise pace):
- Pogo Hops 2–3×10–12 RPE 5–6 (light, dynamic, short ground contacts)
  — **but not under an active achilles / calf restriction.** Pogo is
  fast-SSC and loads exactly that tissue; the tissue-sparing rule in
  `agents/specialist-complementary.md` contraindicates it under a tendon
  freeze. Use Lateral Bound or strides instead.
- Lateral Bound 2×6–8/side RPE ≤6
- Low Box Jump 2–3×5 RPE 6
- Strides 3–4× 20s
- Drills (A-skips, leg swings, hip-flexor)

**Forbidden before Z4/Z5 sessions** (degrades pace, raises RPE, extends
recovery):
- Eccentric calf raises with load (regardless of +5 kg or +10 kg) —
  deep tendon stimulus
- Goblet Squat / SL RDL with load RPE ≥6
- Heavy heel drop / loaded step-up
- Higher-volume plyo blocks (>30 ground contacts at high intensity)
- General: any strength loading with RPE ≥7 or slow tempo (3-1-X)

**Sources:** Doma & Deakin 2013 (J Strength Cond Res), Healey et al.
2018 (Med Sci Sports Exerc), Tillin & Bishop 2009 (Sports Med review on
PAP). Consensus: light explosive stimuli facilitate, heavy eccentric
loading compromises subsequent running performance within <24h.

**Practical consequence:** the rule covers the day before a threshold /
VO2max session and the hours before it on its own day. A complementary
session in that window keeps its plyo block to PAP-positive movements;
heavy eccentric exercises, rehab included, go on an easy / recovery day
that does not precede a quality session, or after the quality session
on the same day (strength ≥ 6 h later, see the same-day ordering above).

**Research anchor:** [Eccentric calf loading before intervals — PAP inhibition](../research/eccentric-calf-pap-inhibition.md)

## Available training types (intervals.icu)
| Type | Fields |
|------|--------|
| Run (outdoor/indoor) | type="Run" |
| Indoor bike | type="Ride", indoor=true |
| Strength/Core/Plyo/Balance | type="WeightTraining", workout_type="STRENGTH" |
| Recovery (foam roller, stretching, mobility) | type="Workout", workout_type="RECOVERY" |
| Rest day | type="Workout", workout_type="RECOVERY", duration_min=0, name="Rest day" |

## Tag system
| Tag | Meaning |
|-----|---------|
| run | Any run unit |
| ride | Any bike unit |
| core | Contains core exercises |
| beine | Leg strength: squats, lunges, RDL, etc. |
| plyo | Jumps, box jumps, explosive |
| balance | Balance board, single-leg stand, slackline |
| mobility | Foam roller, stretching, mobility, recovery |
| intervals | Intervals, threshold units, Z4/Z5 blocks |
| ninja | Ninja-athletics unit (Grip, Upper Body, Ninja-Core, Ninja-Plyo) |
| grip | Grip / forearm training (always with #ninja) |
| upperbody | Upper-body Pull/Push (always with #ninja) — active Push/Pull locks come from `athlete_static.md` |

- `#plyo` = planned plyo block, any duration (implicitly also `#beine`)
- `#beine` = leg-focused strength without jump character (squats, lunges,
  RDL)
- Plyo as a short warm-up (<10 min) is not tagged
- `#ninja` = stand-alone Ninja session ≥15 min, triggers Ninja
  specialist
- `#ninja #grip` = grip focus (Gripmaster, Farmer's Walk, Towel Grip)
- `#ninja #upperbody` = Pull (Rows, TRX Rows, Face Pulls) + Push
  (Push-ups, Dips); active locks come from `athlete_static.md`
  risk-zones
- `#ninja #core` = Ninja-specific core (Hollow Hold, L-Sit,
  Anti-Rotation)
- `#ninja #plyo` = obstacle-specific explosiveness (Clap Push-ups,
  Laché drills)

**Delineation Ninja vs. complementary:**
| Tag combination | Specialist | Focus |
|-----------------|------------|-------|
| `#core` (without ninja) | Complementary | Running core (Dead Bug, Plank, Bird Dog) |
| `#ninja #core` | Ninja | Ninja core (Hollow Hold, L-Sit, Anti-Rotation) |
| `#plyo` (without ninja) | Complementary | Running plyo (Box Jumps, Bounds) |
| `#ninja #plyo` | Ninja | Obstacle plyo (Clap Push-ups, Laché drills) |

## Complementary units – due-date rules
| Category | Warn (🟡) | Overdue (🔴) |
|----------|-----------|--------------|
| Core | 4d | 6d |
| Beine | 5d | 7d |
| Plyo | 3d | 5d |
| Balance | 5d | 8d |
| Mobility | 3d | 5d |
| Ninja | 2d | 3d |

- Beine/Plyo locked (⛔) when intervals in the last 2d
- After a long run yesterday: only light plyo as warm-up (5–10 min ok)
- Ninja Grip is not locked by intervals (no shared muscle group)
- Ninja Upper Body locked when intervals in the last 1d (CNS recovery)
- Ninja in general is NOT locked by Beine/Plyo (different muscle
  groups)
- Ninja Upper Body locked (⛔) when `raceInDays ≤ 2` (CNS + upper-body
  tension)
- Ninja Grip: `raceInDays ≤ 1` locked; `raceInDays = 2` ok if light
  (Forearm Curl, no Farmer's Walk)

## Ninja integration
- 2–3×/week, 20–30 min standalone
- Minimal interference with running (different muscle groups / energy
  systems)
- ≥6h spacing from hard intervals recommended
- Can be trained on easy / recovery days without issue
- Rotate pillars for variety: Grip → Pull/Push → Core → Plyo → back

## Running-technique drills — standard warm-up (MANDATORY)

**Background:** form-check findings consistently show heel-strike ahead
of centre of mass + incomplete hip extension. Drills belong in every run
warm-up until the next form-check evaluation.

### Warm-up block (3–5 min, before every run):
1. **Hip-flexor mobility** — kneeling lunge, push hips forward, 30s/side
   (shortened hip flexors = cause of hip-extension deficit)
2. **A-skips** — 2×20 m, foot actively pulled under the hip, not in
   front of the body
3. **Leg swings / hip openers** — standing, swing leg backwards until
   the hip fully opens, 10×/side

### Cadence (NO prescription in workouts):

**Decision:** cadence prescriptions removed from run workouts. Rationale
based on the published evidence and the athlete's 10+ years of running
experience:

- **Pace-dependent cadence is physiologically normal** (Quinn et al.
  2019, van Oeveren et al. 2017): trained runners pick their cadence
  pace-specifically and economically — lower cadence at slower paces is
  energetically efficient, not a deficit.
- **Daniels' "180 spm" is a myth** for all paces: Daniels measured 180
  in Olympic runners at race pace, never formulated it as a universal
  prescription.
- **Cadence increase is an injury tool, not a performance tool**
  (Heiderscheit 2011, Bonacci 2018, BJSM): +5–10 % cadence reduces
  knee/hip load — but no transfer of Z2-cadence training to Z3/Z4
  performance is documented.
- **Self-selected ≈ optimal in experienced runners** (Snyder & Farley
  2011): with >5 years of experience, self-selected cadence sits within
  <2 % of the energetic optimum.

**Typical pace–cadence coupling in trained runners:**
- Z2: ~170–180 spm (individual variance)
- Z3: ~180–190 spm
- A pace-dependent rise of ~10–15 spm Z2→Z3 is a physiologically normal
  adaptation pattern, not a deficit.

**Rule for `specialist-endurance`:**
- NO generic cadence prescription in run workouts anymore — not in
  warm-up or Z2 steps either
- EXCEPTIONS where a cadence prescription is still meaningful:
 1. **Strides / cadence drills** as an explicit training purpose
 2. **Acute injury rehab** (knee, hip) — +5 % cadence as the
    Heiderscheit rehab protocol
 3. **Cadence drop below 160 spm** observed in multiple sessions
    (overstride risk)
- **Device cadence range alarms:** when the athlete should not train a
  generic cadence prescription, any cadence alarm on the sport watch
  should be disabled (device-specific in the "Run" activity profile →
  alarms → cadence). Reactivation only during active rehab or observed
  overstride risk (see exceptions above).

**Research anchor:** [Running cadence — 180-spm myth & evidence](../research/running-cadence-myths.md)

### Daily balance routine (permanent)

**Daily as a 3rd unit** — independent of the main plan, existing
workouts are not shortened.
- Rotation A/B/C/D, date-based (`date.toordinal % 4`) — never the same
  session two days in a row
- Duration: 10–12 min | equipment: balance board, TRX, stairs, body
  weight
- Pool: `config/balance_pool.json` | push: `get_balance_rotation.py |
  push_workouts.py`
- No push needed on rest days, but allowed

### Balance exercises: stability rating S1–S5 (instead of RPE)

For balance and proprioception exercises (balance board, single-leg
stand, Bosu, slackline), RPE is not appropriate — the stimulus is
coordination / concentration, not a strength or endurance stimulus. **Use
the stability rating S1–S5:**

| Rating | Description | Progression decision |
|--------|-------------|----------------------|
| S1 | Stable, no wobble | Too easy → make variant harder |
| S2 | Light wobble, no compensating step | Beginner target range |
| S3 | Clear wobble, compensating movements | Advanced target range |
| S4 | Multiple near-limit moments, holds | Borderline, keep brief |
| S5 | Repeatedly fell over / aborted | Too hard → simplify |

**Progression options from S1:** eyes closed → unstable surface →
external load (KB) → combined.
Always state the target S in the description: `Target: S2–S3 for 30s`.

**Landing tasks read the same scale on a different observable.** For a hop,
jump-landing or edge-hop the exercise has no hold phase, so "wobble while
standing" does not apply — the observable is what happens in the first two
seconds **after touchdown**, rated per set and per side, on the pattern that
**recurs** rather than on the single worst repetition:

| Rating | Landing |
|--------|---------|
| S1 | Silent and instantly still; free leg stays up, no arm work |
| S2 | Slight give or one small sway, no compensating step, free leg stays up |
| S3 | Clear sway, arms/trunk visibly working, free foot occasionally touches down — still no compensating step |
| S4 | Repeated near-limit landings, a compensating step is needed, or the landing turns loud/hard |
| S5 | Loss of balance, ankle rolls, or the set is aborted |

The step from S3 to S4 is the meaningful line: a **compensating step** means
the task exceeded control, not that the athlete concentrated poorly. Target
band stays S2–S3. Progression from S1 on a landing task follows the same
ladder as elsewhere — surface, then height, then unpredictability — one
variable per session.

### Run-ABC in balance sessions (explicit block):
- A-skips + leg swings as a 5–8 min block of their own in every balance
  session (not only as a run warm-up)
- Rationale: balance training + run-ABC share the same focus on
  proprioceptive control and single-leg stability
- For `specialist-complementary`: on a balance day always start with a
  run-ABC block (before balance exercises, after the general warm-up)

### Drill progression (next form-check evaluation):
- Next form check at a tempo / interval session (Z3–Z4) — then compare
  whether heel-strike is structural or Z2 shuffle
- Uphill strides (4–6×40 m) used deliberately as soon as the Achilles
  has green light

## Static stretching — guidelines
- **Hold time: 30s per side** (sweet spot per the research; longer holds
  show no documented added value for pure mobility maintenance)
- Maximum hold time: 30s — no 45s, no 60s
- No redundant stretches: exercises that hit the same muscle group,
  include only once
 - Piriformis stretch = Figure-4 stretch (identical) — only one
   variant per session
 - 90/90 hip stretch ≠ Piriformis (different orientation, both ok in
   one session)
- Cool-down: max 3–4 stretches, each 30s/side

**Research anchor:** [Pre-exercise stretching — hold times & performance effects](../research/pre-exercise-stretching.md)

---

## Scientific sources (consolidated)

### Polarized / pyramidal distribution
- Seiler, S. (2010). "What is best practice for training intensity and
  duration distribution in endurance athletes?" *Int J Sports Physiol
  Perform*, 5(3), 276–291.
- Stöggl, T., & Sperlich, B. (2014). "Polarized training has greater
  impact on key endurance variables than threshold, high intensity, or
  high volume training." *Front Physiol*, 5, 33.
- Stöggl, T., & Sperlich, B. (2015). "The training intensity
  distribution among well-trained and elite endurance athletes."
  *Front Physiol*, 6, 295.
- Treff, G. et al. (2019). "The polarization-index: A simple calculation
  to distinguish polarized from non-polarized training intensity
  distributions." *Eur J Sport Sci*, 19(3), 380–384.
- Casado, A. et al. (2022). "World-class long-distance running
  performances are best predicted by volume of easy runs and deliberate
  practice of short-interval and tempo runs." *J Strength Cond Res*,
  36(8), 2272–2278.

### Fatigue / freshness / HRV monitoring
- Coggan, A. & Allen, H. (2019). *Training and Racing with a Power
  Meter* (3rd ed.). VeloPress. — Performance Manager Chart,
  CTL / ATL / TSB framework.
- Bourdon, P. C. et al. (2017). "Monitoring athlete training loads:
  Consensus statement." *Int J Sports Physiol Perform*, 12(Suppl 2),
  S2-161–S2-170.
- Bellenger, C. R. et al. (2016). "Monitoring athletic training status
  through autonomic heart rate regulation: A systematic review and
  meta-analysis." *Sports Med*, 46(10), 1461–1486.
- Lamberts, R. P. et al. (2010). "Heart rate recovery as a guide to
  monitor fatigue and predict changes in performance parameters."
  *Scand J Med Sci Sports*, 20(3), 449–457.
- Maunder, E. et al. (2021). "Cardiovascular drift in endurance
  exercise." *Sports Med*, 51(11), 2401–2421.

### DFA-α1 / VT thresholds from HRV
- Rogers, B. et al. (2021). "A new detection method defining the
  aerobic threshold for endurance exercise and training prescription
  based on fractal correlation properties of heart rate variability."
  *Front Physiol*, 11, 596567.
- Doerr, R. et al. (2021). "Validation of DFA-α1 thresholds for
  endurance exercise zone identification." *Int J Sports Med*, 42(13),
  1158–1166.

### Intervals / short-effort prescription
- Billat, V. L. (1999). "Interval training for performance: A scientific
  and empirical practice." *Sports Med*, 27(6), 373–386.
- Rønnestad, B. R. & Hansen, J. (2015). "Effects of 12 weeks of short
  versus long intervals on performance and physiological adaptations in
  highly trained cyclists." *Scand J Med Sci Sports*, 25(2), 143–151.
- Helgerud, J. et al. (2007). "Aerobic high-intensity intervals improve
  VO2max more than moderate training." *Med Sci Sports Exerc*, 39(4),
  665–671.

### Plyometric progression
- Markovic, G. & Mikulic, P. (2010). "Neuro-musculoskeletal and
  performance adaptations to lower-extremity plyometric training."
  *Sports Med*, 40(10), 859–895.

### Strides / running economy
- Daniels, J. (2013). *Daniels' Running Formula* (3rd ed.). Human
  Kinetics. — Strides as neuromuscular priming without fatigue cost.
- Magness, S. (2014). *The Science of Running.* Origin Press. — Stride
  prescription for trained runners.

### Cadence / gait retraining
- Heiderscheit, B. C. et al. (2011). "Effects of step rate manipulation
  on joint mechanics during running." *Med Sci Sports Exerc*, 43(2),
  296–302.

## Sauna — Post-Session-Adaptation vs. eigenständige Erholung

Belege und Herleitung: [research/sauna-dosis-und-platzierung-endurance.md](../research/sauna-dosis-und-platzierung-endurance.md).
Mechanisch geprüft durch **R025** in `scripts/validate_plan.py`.

**Zwei Klassen, die nie vermischt werden dürfen:**

| | Post-Session-Sauna | Eigenständige Sauna |
|---|---|---|
| Zweck | Adaptations-Reiz (Hitzeakklimation, Plasmavolumen) | Erholung / Schlafeintritt |
| Bedingung | direkt nach einer Ausdauereinheit (< 15 min) | trainingsfreier oder lockerer Tag |
| Dosis | ~30 min, 80–100 °C trocken, 3–4×/Woche | frei, kein Adaptations-Anspruch |
| Form | 2–3-Wochen-Block, nicht dauerhaft | dauerhaft möglich |

Die eigenständige Anwendung ist **kein Ersatz** für die Post-Session-Anwendung —
ohne den vorangehenden Trainingsreiz fehlt der Adaptations-Pfad.

**Wann ein Sauna-Block indiziert ist:** vor einem Wettkampf **in der Wärme**.
Der Block endet 5–14 Tage vor dem Rennen; die Plasmavolumen-Adaptation hält
mindestens zwei Wochen, ein späteres Ende bringt nichts und kostet Hydratation.

**Wann er es NICHT ist:** vor einem Wettkampf bei kühlen Bedingungen. Der
gepoolte Effekt auf Leistung unter temperierten Bedingungen ist trivial und
unpräzise. Sauna darf dann als Nice-to-have laufen, aber **kein Trainings-Slot
wird dafür umgebaut**, und sie wird dem Athleten nicht als belegter
Leistungsbringer verkauft.

**Sperren (R025 prüft die ersten beiden mechanisch):**
- **≥ 12 h vor der nächsten Quality-Einheit** — Sauna gehört auf Tage, deren
  Folgetag locker oder frei ist.
- **48 h vor dem Wettkampf: hart aus.**
- **60–90 min vor dem Schlafengehen: aus.** Umgekehrt kann eine Anwendung
  1–2 h vor dem Schlaf mit Abkühlphase den Einschlafvorgang verkürzen.
- **Akuter Infekt / Fieber: hart aus.**

**Was Sauna ausdrücklich nicht ist:** eine DOMS-Behandlung. Sie wird nicht als
solche geplant und nicht als solche kommuniziert.

**Nach Krafteinheiten erlaubt** — kein belegter Nachteil für Hypertrophie.
Das ist der Gegensatz zur Kaltwasser-Immersion, die nach Krafttraining belegt
adaptations-mindernd wirkt.

**Frequenz-Falle:** Die Empfehlungen aus der Sauna-*Gesundheits*-Literatur
(Kohortendaten, 4–7×/Woche) sind keine Trainingsvorgaben und werden nicht auf
einen Trainingsplan übertragen.
