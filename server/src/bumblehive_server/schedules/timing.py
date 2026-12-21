"""Return instants in UTC, with local calendar semantics for wall-clock rules."""

from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..schemas import CalendarTime, Interval, Once, ScheduleRule, Weekly


def calendar_slot(rule: CalendarTime, now: datetime, *, previous: bool) -> datetime:
    zone = ZoneInfo(rule.timezone)
    local = now.astimezone(zone)
    for n in range(16):
        day = local.date() + timedelta(days=-n if previous else n)
        if isinstance(rule, Weekly) and day.isoweekday() not in rule.weekdays:
            continue
        # fold=0 selects the first occurrence. A nonexistent time fails the round trip.
        candidate = datetime.combine(day, time.fromisoformat(rule.time), zone)
        instant = candidate.astimezone(UTC)
        if instant.astimezone(zone) != candidate:
            continue
        if (instant <= now) == previous:
            return instant
    raise ValueError("找不到有效执行日期")


def following(rule: ScheduleRule, after: datetime) -> datetime:
    if isinstance(rule, Once):
        if rule.at <= after:
            raise ValueError("单次执行时间必须晚于当前时间")
        return rule.at.astimezone(UTC)
    if isinstance(rule, Interval):
        return after + timedelta(minutes=rule.minutes)
    return calendar_slot(rule, after, previous=False)


def latest(rule: ScheduleRule, due: datetime, now: datetime) -> datetime:
    if isinstance(rule, Once):
        return due
    if isinstance(rule, Interval):
        step = timedelta(minutes=rule.minutes)
        return due + ((now - due) // step) * step
    return calendar_slot(rule, now, previous=True)


def local_time(rule: ScheduleRule, instant: datetime | None) -> str | None:
    if instant is None:
        return None
    zone = ZoneInfo(rule.timezone) if isinstance(rule, CalendarTime) else None
    if isinstance(rule, Once):
        zone = rule.at.tzinfo
    return instant.astimezone(zone).isoformat()
