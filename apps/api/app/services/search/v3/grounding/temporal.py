"""Deterministic time grounding.

The planner describes a time; this module computes the calendar. Ranges are
half-open in the configured timezone. Seasons use the northern-hemisphere
meteorological convention (spring Mar–May, summer Jun–Aug, autumn Sep–Nov,
winter Dec–Feb); that convention is a documented assumption, not a rule about
what a query means.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Optional, Union
from zoneinfo import ZoneInfo

from ..contracts import TemporalSpec, parse_datetime
from .contracts import ResolvedTemporal

SEASON_START_MONTH = {"spring": 3, "summer": 6, "autumn": 9, "winter": 12}
SEASON_MONTHS = 3


def shift_months(year: int, month: int, delta: int) -> tuple:
    total = year * 12 + (month - 1) + delta
    return total // 12, total % 12 + 1


def _resolve_year(spec: TemporalSpec, current_year: int) -> Optional[int]:
    if spec.year is not None:
        return spec.year
    if spec.years_back is not None:
        return current_year - spec.years_back
    return None


def resolve_temporal(
    spec: TemporalSpec,
    operator: str,
    *,
    now: datetime,
    timezone: str,
) -> Union[ResolvedTemporal, str]:
    """Resolve a time description. Returns a ``ResolvedTemporal`` or an error text."""
    zone = ZoneInfo(timezone)
    local_now = now.astimezone(zone) if now.tzinfo else now.replace(tzinfo=zone)
    kind = spec.kind
    recurring = False
    start: Optional[date] = None
    end: Optional[date] = None
    start_month: Optional[int] = None
    end_month_exclusive: Optional[int] = None
    descriptor = kind

    try:
        if kind == "absolute":
            parsed_start = parse_datetime(spec.start) if spec.start else None
            parsed_end = parse_datetime(spec.end_exclusive) if spec.end_exclusive else None
            if (spec.start and parsed_start is None) or (spec.end_exclusive and parsed_end is None):
                return "absolute time bound is not a valid ISO date"
            start = parsed_start.date() if parsed_start else None
            end = parsed_end.date() if parsed_end else None
        elif kind == "year":
            year = _resolve_year(spec, local_now.year)
            if year is None:
                return "year descriptor without a year"
            start, end = date(year, 1, 1), date(year + 1, 1, 1)
            descriptor = f"year:{year}"
        elif kind == "month":
            year = _resolve_year(spec, local_now.year)
            if spec.months_back is not None:
                year, month = shift_months(local_now.year, local_now.month, -spec.months_back)
                start = date(year, month, 1)
                end = date(*shift_months(year, month, 1), 1)
                descriptor = f"month:{year}-{month:02d}"
            elif year is None:
                recurring = True
                start_month, end_month_exclusive = spec.month, spec.month % 12 + 1
                descriptor = f"month:{spec.month} (any year)"
            else:
                start = date(year, spec.month, 1)
                end = date(*shift_months(year, spec.month, 1), 1)
                descriptor = f"month:{year}-{spec.month:02d}"
        elif kind == "day":
            start = date(spec.year, spec.month, spec.day)
            end = start + timedelta(days=1)
            descriptor = f"day:{start.isoformat()}"
        elif kind == "season":
            month = SEASON_START_MONTH[spec.season]
            year = _resolve_year(spec, local_now.year)
            if year is None:
                recurring = True
                start_month = month
                end_month_exclusive = (month - 1 + SEASON_MONTHS) % 12 + 1
                descriptor = f"season:{spec.season} (any year)"
            else:
                start = date(year, month, 1)
                end = date(*shift_months(year, month, SEASON_MONTHS), 1)
                descriptor = f"season:{spec.season}:{year}"
        elif kind == "recent":
            if spec.days is not None:
                start = local_now.date() - timedelta(days=spec.days)
                descriptor = f"recent:{spec.days}d"
            elif spec.months is not None:
                year, month = shift_months(local_now.year, local_now.month, -spec.months)
                start = date(year, month, min(local_now.day, 28))
                descriptor = f"recent:{spec.months}mo"
            else:
                return "recent descriptor needs days or months"
        else:
            return f"unsupported time kind {kind!r}"
    except ValueError as exc:
        return f"invalid calendar date: {exc}"

    def at_midnight(value: Optional[date]) -> Optional[datetime]:
        return datetime.combine(value, time.min, tzinfo=zone) if value else None

    if operator == "in":
        pass
    elif operator == "before":
        if recurring or start is None:
            return f"{operator!r} needs a time description with a definite start"
        end, start = start, None
    elif operator == "after":
        if recurring or end is None:
            return f"{operator!r} needs a time description with a definite end"
        start, end = end, None
    else:
        return f"unsupported capture_time operator {operator!r}"

    return ResolvedTemporal(
        start=at_midnight(start),
        end_exclusive=at_midnight(end),
        timezone=timezone,
        recurring=recurring,
        start_month=start_month,
        end_month_exclusive=end_month_exclusive,
        descriptor=descriptor,
    )
