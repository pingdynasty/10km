"""tenkm.cron: a schedule's times (R414): restricted cron, standard library only.

A schedule's `times` is a list of strings, any of which fires:

- a 5-field cron expression, `minute hour day-of-month month day-of-week`, each
  field `*`, a number, a range `a-b`, a step `*/n` or `a-b/n`, or a list of
  those separated by commas; day of week 0-7, 0 and 7 being Sunday. As in Vixie
  cron, a day matching either day field matches, unless one of them starts with
  `*` (`*`, `*/2`): then a day must match both. An expression
  that never fires (`0 0 30 2 *`) is refused;
- a macro: `@hourly`, `@daily`, `@weekly` (Sunday) or `@monthly`;
- `@cycles N`: every N curated cycles; it has no clock time.

Times are read in the schedule's timezone (an IANA name; None is UTC).

    check_times(times)           -> the list, or ValueError saying what is wrong
    check_timezone(zone)         -> the zone, or ValueError
    next_time(times, zone, after) -> the first clock time after `after` (UTC), or None
    cycles(times)                -> the smallest `@cycles N`'s N, or None
"""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

MACROS = {"@hourly": "0 * * * *", "@daily": "0 0 * * *", "@weekly": "0 0 * * 0",
          "@monthly": "0 0 1 * *"}
FIELDS = (("minute", 0, 59), ("hour", 0, 23), ("day of month", 1, 31), ("month", 1, 12),
          ("day of week", 0, 7))
HORIZON_DAYS = 366 * 9  # covers 29 February across a century's skipped leap year


def _number(text, low, high, what):
    if not (text.isascii() and text.isdigit()):
        raise ValueError(f"{what}: {text!r} is not a number")
    n = int(text)
    if not low <= n <= high:
        raise ValueError(f"{what}: {n} is not in {low}-{high}")
    return n


def _field(text, low, high, what):
    """The set of values a field matches, and whether it is `*` (unrestricted)."""
    values = set()
    for part in text.split(","):
        step = 1
        if "/" in part:
            part, step_text = part.split("/", 1)
            step = _number(step_text, 1, high - low + 1 if high > low else 1, what)
        if part == "*":
            first, last = low, high
        elif "-" in part:
            a, b = part.split("-", 1)
            first, last = _number(a, low, high, what), _number(b, low, high, what)
            if first > last:
                raise ValueError(f"{what}: range {part!r} goes backwards")
        else:
            first = _number(part, low, high, what)
            last = high if step > 1 else first
        values.update(range(first, last + 1, step))
    return values, text.startswith("*")  # Vixie cron: a `*`-led field switches OR to AND


def parse_cron(text):
    """A 5-field expression or macro as (minutes, hours, days, months, weekdays,
    days_any, weekdays_any); ValueError if it isn't one."""
    expression = MACROS.get(text.strip(), text)
    words = expression.split()
    if len(words) != 5:
        raise ValueError(f"{text!r}: a cron expression has 5 fields, or is one of "
                         f"{', '.join(MACROS)} or `@cycles N`")
    parsed = [_field(w, low, high, f"{text!r} {what}")
              for w, (what, low, high) in zip(words, FIELDS)]
    weekdays = {0 if d == 7 else d for d in parsed[4][0]}
    return (parsed[0][0], parsed[1][0], parsed[2][0], parsed[3][0], weekdays,
            parsed[2][1], parsed[4][1])


def parse_cycles(text):
    """N for `@cycles N` (N >= 1), None for anything else; ValueError for a bad N."""
    words = text.split()
    if not words or words[0] != "@cycles":
        return None
    if len(words) != 2 or not (words[1].isascii() and words[1].isdigit()) or int(words[1]) < 1:
        raise ValueError(f"{text!r}: `@cycles N` needs a whole number N of at least 1")
    return int(words[1])


def check_times(times):
    """`times` if it is a non-empty list of valid times, else ValueError."""
    if not isinstance(times, list) or not times or \
            not all(isinstance(t, str) and t.strip() for t in times):
        raise ValueError("times must be a non-empty list of strings")
    for t in times:
        if parse_cycles(t) is None and _next_one(parse_cron(t), timezone.utc, NEVER_FROM) is None:
            raise ValueError(f"{t!r} never fires")
    return times


def check_timezone(zone):
    """`zone` if it is None or an IANA timezone name, else ValueError."""
    if zone is None:
        return None
    if not isinstance(zone, str) or not zone.strip():
        raise ValueError("timezone must be an IANA name, e.g. Europe/Oslo, or null for UTC")
    try:
        ZoneInfo(zone)
    except Exception:  # ZoneInfoNotFoundError, ValueError for odd names
        raise ValueError(f"unknown timezone {zone!r}") from None
    return zone


def cycles(times):
    """The smallest N of the `@cycles N` times, or None if there is none."""
    found = [n for n in (parse_cycles(t) for t in times) if n is not None]
    return min(found) if found else None


def _next_one(spec, tz, after):
    minutes, hours, days, months, weekdays, days_any, weekdays_any = spec
    # fold=0: a repeated wall time is its first instant, so a run in the repeated hour
    # doesn't bring the same time again that day.
    local = after.astimezone(tz).replace(tzinfo=None, second=0, microsecond=0, fold=0)
    day = local.replace(hour=0, minute=0)
    for _ in range(HORIZON_DAYS):
        if day.month in months:
            weekday = (day.weekday() + 1) % 7  # cron: Sunday 0
            if days_any or weekdays_any:  # Vixie: a `*`-led day field means AND
                match = day.day in days and weekday in weekdays
            else:
                match = day.day in days or weekday in weekdays
            if match:
                for hour in sorted(hours):
                    for minute in sorted(minutes):
                        candidate = day.replace(hour=hour, minute=minute)
                        if candidate < local:
                            continue
                        # A wall time in a DST gap fires at the offset before the gap:
                        # 02:30 in a gap from 02:00 to 03:00 fires at 03:30. A repeated
                        # hour fires once (fold=0 above).
                        at = candidate.replace(tzinfo=tz).astimezone(timezone.utc)
                        if at > after:
                            return at
        day += timedelta(days=1)
    return None


NEVER_FROM = datetime(2000, 1, 1, tzinfo=timezone.utc)  # check_times: 9 years, two 29 Februaries


def next_time(times, zone, after):
    """The first time after `after` (an aware datetime) at which one of `times` fires,
    as a UTC datetime; None when none of them has a clock time (only `@cycles N`)."""
    tz = ZoneInfo(zone) if zone else timezone.utc
    found = [_next_one(parse_cron(t), tz, after) for t in times if parse_cycles(t) is None]
    found = [t for t in found if t is not None]
    return min(found) if found else None


def iso(at):
    return None if at is None else at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(text):
    return datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
