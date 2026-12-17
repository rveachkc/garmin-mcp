"""Aggregate a year of Garmin data into the compact summary behind a Garmin Recap deck.

The functions here are pure: they take the raw payloads the Garmin client returns
and compute totals, records and patterns, so they can be tested without the API.
Distances come back in both kilometres and miles and elevations in metres and feet,
so the caller never has to convert units itself.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

M_PER_MI = 1609.344
FT_PER_M = 3.28084
CHUNK_DAYS = 28
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def date_chunks(start: date, end: date, days: int = CHUNK_DAYS) -> Iterator[tuple[date, date]]:
    """Split an inclusive date range into inclusive chunks of at most `days` days."""
    while start <= end:
        chunk_end = min(start + timedelta(days=days - 1), end)
        yield start, chunk_end
        start = chunk_end + timedelta(days=1)


def _r(value: float, digits: int = 1) -> float:
    return round(value, digits)


def _distance(meters: float) -> dict[str, float]:
    return {"km": _r(meters / 1000), "mi": _r(meters / M_PER_MI)}


def _elevation(meters: float) -> dict[str, float]:
    return {"m": round(meters), "ft": round(meters * FT_PER_M)}


def _type_key(activity: dict[str, Any]) -> str:
    return (activity.get("activityType") or {}).get("typeKey") or "other"


def _is_ride(type_key: str) -> bool:
    return any(word in type_key for word in ("cycling", "biking", "ride", "bike"))


def _activity_card(activity: dict[str, Any]) -> dict[str, Any]:
    """The fields of one activity worth quoting on a slide."""
    speed = activity.get("averageSpeed") or 0
    card = {
        "activity_id": activity.get("activityId"),
        "name": activity.get("activityName"),
        "date": (activity.get("startTimeLocal") or "")[:10],
        "type": _type_key(activity),
        "source": activity.get("manufacturer"),
        "distance": _distance(activity.get("distance") or 0),
        "duration_min": round((activity.get("duration") or 0) / 60),
        "elevation_gain": _elevation(activity.get("elevationGain") or 0),
        "calories": activity.get("calories"),
        "average_hr": activity.get("averageHR"),
        "max_hr": activity.get("maxHR"),
        "average_speed": {"kmh": _r(speed * 3.6), "mph": _r(speed * 3600 / M_PER_MI)},
        "aerobic_training_effect": activity.get("aerobicTrainingEffect"),
    }
    return {key: value for key, value in card.items() if value is not None}


def _longest_streak(days: Iterable[date]) -> dict[str, Any]:
    ordered = sorted(set(days))
    best, best_end, current = 0, None, 0
    for i, day in enumerate(ordered):
        current = current + 1 if i and (day - ordered[i - 1]).days == 1 else 1
        if current > best:
            best, best_end = current, day
    if not best_end:
        return {"days": 0}
    start = best_end - timedelta(days=best - 1)
    return {"days": best, "start": start.isoformat(), "end": best_end.isoformat()}


def summarize_activities(activities: list[dict[str, Any]], start: date, end: date) -> dict:
    """Totals, per-sport and per-month breakdowns, habits and records for activities."""
    if not activities:
        return {"count": 0}

    def total(items: Iterable[dict[str, Any]], key: str) -> float:
        return sum(item.get(key) or 0 for item in items)

    days = [date.fromisoformat(a["startTimeLocal"][:10]) for a in activities]
    weeks = {day.isocalendar()[:2] for day in days}
    weeks_in_range = {
        (start + timedelta(days=i)).isocalendar()[:2] for i in range((end - start).days + 1)
    }

    by_type: dict[str, list[dict[str, Any]]] = defaultdict(list)
    by_month: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for activity, day in zip(activities, days, strict=True):
        by_type[_type_key(activity)].append(activity)
        by_month[day.month].append(activity)

    sports = [
        {
            "type": type_key,
            "count": len(items),
            "hours": _r(total(items, "duration") / 3600),
            "distance": _distance(total(items, "distance")),
            "elevation_gain": _elevation(total(items, "elevationGain")),
            "calories": round(total(items, "calories")),
        }
        for type_key, items in by_type.items()
    ]
    sports.sort(key=lambda sport: sport["hours"], reverse=True)

    months = [
        {
            "month": MONTHS[month - 1],
            "count": len(by_month[month]),
            "hours": _r(total(by_month[month], "duration") / 3600),
            "distance": _distance(total(by_month[month], "distance")),
        }
        for month in range(start.month, end.month + 1)
        if start.year == end.year
    ]

    rides = [a for a in activities if _is_ride(_type_key(a))]
    virtual = [a for a in activities if "virtual" in _type_key(a)]
    weekday_counts = Counter(WEEKDAYS[day.weekday()] for day in days)
    hour_counts = Counter(int(a["startTimeLocal"][11:13]) for a in activities)

    def best(key: str, pool: list[dict[str, Any]] = activities) -> dict[str, Any] | None:
        candidates = [a for a in pool if a.get(key)]
        return _activity_card(max(candidates, key=lambda a: a[key])) if candidates else None

    vo2 = [(a["startTimeLocal"][:10], a["vO2MaxValue"]) for a in activities if a.get("vO2MaxValue")]
    vo2.sort()

    return {
        "count": len(activities),
        "sources": dict(Counter(a.get("manufacturer") or "UNKNOWN" for a in activities)),
        "first": min(days).isoformat(),
        "last": max(days).isoformat(),
        "active_days": len(set(days)),
        "active_weeks": len(weeks),
        "weeks_in_range": len(weeks_in_range),
        "longest_streak": _longest_streak(days),
        "totals": {
            "hours": _r(total(activities, "duration") / 3600),
            "distance": _distance(total(activities, "distance")),
            "elevation_gain": _elevation(total(activities, "elevationGain")),
            "calories": round(total(activities, "calories")),
            "activity_steps": round(total(activities, "steps")),
        },
        "sports": sports,
        "cycling": {
            "count": len(rides),
            "hours": _r(total(rides, "duration") / 3600),
            "distance": _distance(total(rides, "distance")),
            "share_of_distance": _r(
                total(rides, "distance") / (total(activities, "distance") or 1), 3
            ),
        }
        if rides
        else None,
        "virtual": {
            "count": len(virtual),
            "hours": _r(total(virtual, "duration") / 3600),
            "distance": _distance(total(virtual, "distance")),
            "names": sorted({a.get("activityName") for a in virtual if a.get("activityName")}),
            "sources": dict(Counter(a.get("manufacturer") or "UNKNOWN" for a in virtual)),
        }
        if virtual
        else None,
        "months": months,
        "weekdays": {name: weekday_counts.get(name, 0) for name in WEEKDAYS},
        "start_hours": {hour: hour_counts[hour] for hour in sorted(hour_counts)},
        "top_locations": Counter(
            a["locationName"] for a in activities if a.get("locationName")
        ).most_common(5),
        "records": {
            "longest_distance": best("distance"),
            "longest_duration": best("duration"),
            "most_elevation": best("elevationGain"),
            "most_calories": best("calories"),
            "highest_training_load": best("activityTrainingLoad"),
            "fastest_ride": best(
                "averageSpeed", [a for a in rides if "virtual" not in _type_key(a)]
            ),
        },
        "personal_records": [_activity_card(a) for a in activities if a.get("pr") or a.get("isPR")],
        "vo2max": {"first": vo2[0], "last": vo2[-1], "max": max(v for _, v in vo2)}
        if vo2
        else None,
    }


def summarize_steps(days: list[dict[str, Any]]) -> dict:
    """Total, average, best day and goal days from daily step statistics."""
    days = [d for d in days if d.get("totalSteps") is not None]
    if not days:
        return {"days": 0}
    by_month: dict[str, list[int]] = defaultdict(list)
    for day in days:
        by_month[MONTHS[int(day["calendarDate"][5:7]) - 1]].append(day["totalSteps"])
    best = max(days, key=lambda d: d["totalSteps"])
    return {
        "days": len(days),
        "total": sum(d["totalSteps"] for d in days),
        "daily_average": round(statistics.mean(d["totalSteps"] for d in days)),
        "distance": _distance(sum(d.get("totalDistance") or 0 for d in days)),
        "best_day": {"date": best["calendarDate"], "steps": best["totalSteps"]},
        "goal_days": sum(1 for d in days if d.get("stepGoal") and d["totalSteps"] >= d["stepGoal"]),
        "monthly_daily_average": {m: round(statistics.mean(v)) for m, v in by_month.items()},
    }


def _clock(minutes: float) -> str:
    minutes = round(minutes) % 1440
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def summarize_sleep(nights: list[dict[str, Any]]) -> dict:
    """Averages, stages and typical bed and wake times from daily sleep summaries."""
    nights = [n for n in nights if n.get("sleepTimeSeconds")]
    if not nights:
        return {"nights": 0}
    hours = [n["sleepTimeSeconds"] / 3600 for n in nights]
    bedtimes, waketimes = [], []
    for night in nights:
        if night.get("sleepStartTimestampLocal") and night.get("sleepEndTimestampLocal"):
            bed = datetime.fromtimestamp(night["sleepStartTimestampLocal"] / 1000, UTC)
            wake = datetime.fromtimestamp(night["sleepEndTimestampLocal"] / 1000, UTC)
            minutes = bed.hour * 60 + bed.minute
            bedtimes.append(minutes - 1440 if minutes >= 720 else minutes)
            waketimes.append(wake.hour * 60 + wake.minute)
    longest = max(nights, key=lambda n: n["sleepTimeSeconds"])
    return {
        "nights": len(nights),
        "total_hours": round(sum(hours)),
        "average_hours": _r(statistics.mean(hours), 2),
        "nights_7h_plus": sum(1 for h in hours if h >= 7),
        "average_stage_minutes": {
            stage: round(statistics.mean((n.get(f"{stage}SleepSeconds") or 0) for n in nights) / 60)
            for stage in ("deep", "light", "rem", "awake")
        },
        "typical_bedtime": _clock(statistics.median(bedtimes)) if bedtimes else None,
        "typical_wake_time": _clock(statistics.median(waketimes)) if waketimes else None,
        "longest_night": {
            "date": longest["calendarDate"],
            "hours": _r(longest["sleepTimeSeconds"] / 3600),
        },
    }


def summarize_wellness(dailies: list[dict[str, Any]]) -> dict:
    """Resting heart rate trend, intensity minutes, stress and Body Battery from daily summaries."""
    if not dailies:
        return {"days": 0}
    resting: dict[str, list[int]] = defaultdict(list)
    lowest = None
    intensity = 0
    stress, battery = [], []
    for day in dailies:
        value = (day.get("heartRate") or {}).get("restingValue")
        if value:
            resting[MONTHS[int(day["calendarDate"][5:7]) - 1]].append(value)
            if lowest is None or value < lowest["bpm"]:
                lowest = {"date": day["calendarDate"], "bpm": value}
        minutes = day.get("intensityMinutes") or {}
        intensity += (minutes.get("moderate") or 0) + 2 * (minutes.get("vigorous") or 0)
        if (level := (day.get("stress") or {}).get("avgLevel")) and level > 0:
            stress.append(level)
        if peak := (day.get("bodyBattery") or {}).get("maxValue"):
            battery.append(peak)
    weeks = max(len(dailies) / 7, 1)
    return {
        "days": len(dailies),
        "resting_hr_monthly_average": {m: _r(statistics.mean(v)) for m, v in resting.items()},
        "resting_hr_lowest_day": lowest,
        "intensity_minutes": {"total": intensity, "weekly_average": round(intensity / weeks)},
        "average_stress": round(statistics.mean(stress)) if stress else None,
        "body_battery": {
            "average_daily_peak": round(statistics.mean(battery)),
            "days_reaching_100": sum(1 for v in battery if v >= 100),
        }
        if battery
        else None,
    }


def summarize_fitness_age(payload: dict[str, Any] | None) -> dict | None:
    """Fitness age with its activity levers; body composition is left out on purpose."""
    if not payload:
        return None
    components = payload.get("components") or {}
    levers = {
        name: {k: components[name].get(k) for k in ("value", "targetValue", "potentialAge")}
        for name in ("vigorousDaysAvg", "vigorousMinutesAvg", "rhr")
        if name in components
    }
    return {
        "chronological_age": payload.get("chronologicalAge"),
        "fitness_age": _r(payload["fitnessAge"]) if payload.get("fitnessAge") else None,
        "achievable_fitness_age": _r(payload["achievableFitnessAge"])
        if payload.get("achievableFitnessAge")
        else None,
        "activity_levers": levers,
    }


def summarize_devices(
    activities: list[dict[str, Any]], devices: dict[int, dict[str, Any]]
) -> list[dict[str, Any]]:
    """Activities per recording device, most used first.

    `devices` maps activity IDs to device_from_download results; an activity with
    no entry, or with no display_name, counts under "Unknown device".
    """
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    info: dict[str, dict[str, Any]] = {}
    for activity in activities:
        device = devices.get(activity.get("activityId")) or {}
        name = device.get("display_name") or "Unknown device"
        groups[name].append(activity)
        info.setdefault(name, device)
    rows = []
    for name, items in groups.items():
        days = sorted(a["startTimeLocal"][:10] for a in items)
        rows.append(
            {
                "device": name,
                "manufacturer": info[name].get("manufacturer"),
                "product": info[name].get("product"),
                "count": len(items),
                "hours": _r(sum(a.get("duration") or 0 for a in items) / 3600),
                "distance": _distance(sum(a.get("distance") or 0 for a in items)),
                "first": days[0],
                "last": days[-1],
                "types": dict(Counter(_type_key(a) for a in items).most_common()),
            }
        )
    rows.sort(key=lambda row: row["count"], reverse=True)
    return rows
