"""Project a weekly Graph request and compare its starts with a wall-clock schedule."""

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from babel.core import get_global

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def _zone(value):
    if not isinstance(value, str) or not value:
        raise ValueError("expected an IANA or Windows time-zone name")
    key = get_global("windows_zone_mapping").get(value, value)
    key = get_global("zone_aliases").get(key, key)
    try:
        return ZoneInfo(key)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError("unknown time zone") from exc


def _date(value, field):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        raise ValueError(f"{field} must be YYYY-MM-DD")
    return date.fromisoformat(value)


def _object(value, name):
    if not isinstance(value, dict):
        raise ValueError(f"expected an object for {name}")
    return value


def _positive(value, name):
    if type(value) is not int or not 0 < value <= 2_147_483_647:
        raise ValueError(f"{name} must be a positive Int32")
    return value


def _weekday(value):
    if value not in DAYS:
        raise ValueError("Graph weekday must be a full lowercase day name")
    return DAYS.index(value)


def _utc_candidates(local, zone):
    return {local.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1)}


def _instant(local, zone, candidates):
    valid = [stamp for stamp in candidates if stamp.astimezone(zone).replace(tzinfo=None) == local]
    if len(valid) != 1:
        reason = "ambiguous" if valid else "nonexistent"
        raise ValueError(f"{reason} local time {local.isoformat(timespec='minutes')} in {zone.key}")
    return valid[0]


@dataclass(frozen=True)
class Series:
    zone: ZoneInfo
    clock: time
    start: date
    end: date | None
    limit: int | None
    interval: int
    week_start: int
    weekdays: tuple[int, ...]

    @classmethod
    def read(cls, body):
        event = _object(body, "event")
        if event.get("type", "seriesMaster") != "seriesMaster":
            raise ValueError("expected a create-event body or a series master")
        for key in ("isAllDay", "isCancelled"):
            if event.get(key, False) is not False:
                raise ValueError("expected a timed, active series")
        if event.get("cancelledOccurrences") or event.get("exceptionOccurrences"):
            raise ValueError("edited or cancelled instances require a separate check")
        start = _object(event.get("start"), "start")
        zone = _zone(start.get("timeZone"))
        value = start.get("dateTime")
        if not isinstance(value, str) or not re.fullmatch(
            r"\d{4}-\d\d-\d\dT\d\d:\d\d(?::00(?:\.0{1,7})?)?", value
        ):
            raise ValueError(
                "start.dateTime must be an offset-free local timestamp at a whole minute"
            )
        stamp = datetime.fromisoformat(value)
        rec = _object(event.get("recurrence"), "recurrence")
        pattern = _object(rec.get("pattern"), "recurrence.pattern")
        rule = _object(rec.get("range"), "recurrence.range")
        if pattern.get("type") != "weekly":
            raise ValueError("only weekly patterns are supported")
        days = pattern.get("daysOfWeek")
        if not isinstance(days, list) or not 1 <= len(days) <= 7:
            raise ValueError("daysOfWeek must contain one to seven weekdays")
        weekdays = tuple(_weekday(day) for day in days)
        if len(set(weekdays)) != len(weekdays):
            raise ValueError("duplicate weekday in daysOfWeek")
        start_date = _date(rule.get("startDate"), "range.startDate")
        if start_date != stamp.date():
            raise ValueError("range.startDate and the date in start.dateTime must agree")
        if "recurrenceTimeZone" in rule and _zone(rule["recurrenceTimeZone"]).key != zone.key:
            raise ValueError("separate start and recurrence time zones are unsupported")
        kind = rule.get("type")
        if kind not in ("noEnd", "endDate", "numbered"):
            raise ValueError("unknown recurrence range type")
        end = _date(rule.get("endDate"), "range.endDate") if kind == "endDate" else None
        if end is not None and end < start_date:
            raise ValueError("range.endDate precedes range.startDate")
        limit = (
            _positive(rule.get("numberOfOccurrences"), "numberOfOccurrences")
            if kind == "numbered"
            else None
        )
        return cls(
            zone,
            stamp.time(),
            start_date,
            end,
            limit,
            _positive(pattern.get("interval"), "interval"),
            _weekday(pattern.get("firstDayOfWeek")),
            weekdays,
        )

    def project(self, first, last, observer):
        # A source date can cross the observer's midnight, including across the date line.
        lower = max(self.start.toordinal(), first.toordinal() - 2)
        upper = min((self.end or date.max).toordinal(), last.toordinal() + 2)
        phase = (self.start.weekday() - self.week_start) % 7
        anchor = self.start.toordinal() - phase
        offsets = sorted((day - self.week_start) % 7 for day in self.weekdays)
        skipped = sum(offset < phase for offset in offsets)
        instants = set()
        for ordinal in range(lower, upper + 1):
            week, offset = divmod(ordinal - anchor, 7)
            if week % self.interval or offset not in offsets:
                continue
            # Count from the true series start, even when the check begins years later.
            index = (week // self.interval) * len(offsets) + offsets.index(offset) + 1 - skipped
            if self.limit is not None and index > self.limit:
                break
            local = datetime.combine(date.fromordinal(ordinal), self.clock)
            candidates = _utc_candidates(local, self.zone)
            if any(first <= stamp.astimezone(observer).date() <= last for stamp in candidates):
                instants.add(_instant(local, self.zone, candidates))
        return instants


def check_weekly(event, *, zone, on, at, start, through):
    """Compare expected weekly starts with a Graph create-event body in an inclusive window."""
    observer = _zone(zone)
    first, last = _date(start, "from"), _date(through, "through")
    if not 0 <= (last - first).days < 366:
        raise ValueError("inspection window must contain 1 to 366 dates")
    if not isinstance(at, str) or not re.fullmatch(r"\d\d:\d\d", at):
        raise ValueError("expected local time must be HH:MM")
    clock = time.fromisoformat(at)
    if not isinstance(on, str):
        raise ValueError("on must be comma-separated weekdays")
    names = {name.strip().lower() for name in on.split(",")}
    short = {day[:3]: idx for idx, day in enumerate(DAYS)}
    if not names or not names <= short.keys():
        raise ValueError("use weekday abbreviations such as mon,thu")
    desired = {short[n] for n in names}
    expected = set()
    for ordinal in range(first.toordinal(), last.toordinal() + 1):
        day = date.fromordinal(ordinal)
        if day.weekday() in desired:
            local = datetime.combine(day, clock)
            expected.add(_instant(local, observer, _utc_candidates(local, observer)))
    if not expected:
        raise ValueError("window contains no requested weekday")
    actual = Series.read(event).project(first, last, observer)

    def display(instants):
        return [dt.astimezone(observer).isoformat(timespec="minutes") for dt in sorted(instants)]

    return {
        "status": "pass" if actual == expected else "mismatch",
        "zone": observer.key,
        "from": start,
        "through": through,
        "expected": len(expected),
        "projected": len(actual),
        "matched": len(actual & expected),
        "missing": display(expected - actual),
        "unexpected": display(actual - expected),
    }
