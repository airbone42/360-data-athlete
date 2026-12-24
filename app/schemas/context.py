from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class ContextDict(BaseModel):
    """Validated output of build_context(). Protects the camelCase contract."""
    model_config = ConfigDict(extra="allow", populate_by_name=True)

    hrv_context: Any = Field(None, alias="hrvContext")
    hrv: Any = None
    rhr: Any = None
    sleep: Any = None
    sleep_hours: Any = Field(None, alias="sleepHours")
    activities: list[dict] = Field(default_factory=list)
    ctl: Any = None
    atl: Any = None
    tsb: Any = None
    ctl_display: Any = Field(None, alias="ctlDisplay")
    hrv_baseline: Any = Field(None, alias="hrvBaseline")
    hrv_deviation: Any = Field(None, alias="hrvDeviation")
    rhr_context: Any = Field(None, alias="rhrContext")
    rhr_baseline: Any = Field(None, alias="rhrBaseline")
    rhr_deviation: Any = Field(None, alias="rhrDeviation")
    combined_overload_signal: Any = Field(None, alias="combinedOverloadSignal")
    sleep_trend: Any = Field(None, alias="sleepTrend")
    rhr_trend: Any = Field(None, alias="rhrTrend")
    ctl_trend: Any = Field(None, alias="ctlTrend")
    cycle_hint: Any = Field(None, alias="cycleHint")
    zone_distribution: Any = Field(None, alias="zoneDistribution")
    weekly_zone_balance: Any = Field(None, alias="weeklyZoneBalance")
    weekly_hard_reize_balance: Any = Field(None, alias="weeklyHardReizeBalance")
    consistency_streak: Any = Field(None, alias="consistencyStreak")
    meso_load_trend: Any = Field(None, alias="mesoLoadTrend")
    weather_info: Any = Field(None, alias="weatherInfo")
    intensity_readiness: Any = Field(None, alias="intensityReadiness")
    days_since_intense: Any = Field(None, alias="daysSinceIntense")
    last_rest_day: Any = Field(None, alias="lastRestDay")
    run_day_streak: Any = Field(None, alias="runDayStreak")
    last_session_end: Any = Field(None, alias="lastSessionEnd")
    athlete_feedback: Any = Field(None, alias="athleteFeedback")
    daily_digest: Any = Field(None, alias="dailyDigest")
    upcoming_appointments: list[dict] = Field(
        default_factory=list, alias="upcomingAppointments"
    )
    event_list: Any = Field(None, alias="eventList")
    race_in_days: Any = Field(None, alias="raceInDays")
    date_str: Any = Field(None, alias="dateStr")
    hr_zones: Any = Field(None, alias="hrZones")
    hrv_review_pending: Any = Field(None, alias="hrvReviewPending")
    hrv_readiness: Any = Field(None, alias="hrvReadiness")
    hrv_cv_trend: Any = Field(None, alias="hrvCvTrend")
    skipped_workouts: list[Any] = Field(default_factory=list, alias="skippedWorkouts")
    data_warnings: list[Any] = Field(default_factory=list, alias="dataWarnings")
    balance_auto_push: Any = Field(None, alias="balanceAutoPush")
