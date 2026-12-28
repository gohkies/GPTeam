"""When the US stock market is open."""

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Optional

import pytz

NEW_YORK = pytz.timezone("America/New_York")
OPEN = time(9, 30)
CLOSE = time(16, 0)
EARLY_CLOSE = time(13, 0)


@dataclass
class MarketStatus:
    open: bool
    # Such as "The US stock market is closed until Monday 4 January, 9:30 AM New York time"
    description: str
    # Unix times. None for a market that never closes.
    opened_at: Optional[float] = None
    closes_at: Optional[float] = None
    next_open: Optional[float] = None


ALWAYS_OPEN = MarketStatus(open=True, description="This made-up market never closes")


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(weekday - first.weekday()) % 7 + 7 * (n - 1))


def _easter(year: int) -> date:
    """The anonymous Gregorian algorithm"""
    a, (b, c) = year % 19, divmod(year, 100)
    d, e = divmod(b, 4)
    g = (8 * b + 13) // 25
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def holidays(year: int) -> set[date]:
    """The days that the New York Stock Exchange is closed. One-off closures, such
    as a day of mourning, are not included."""

    def observed(day: date) -> date:
        return day + timedelta(days={5: -1, 6: 1}.get(day.weekday(), 0))

    memorial_day = date(year, 5, 31)
    memorial_day -= timedelta(days=memorial_day.weekday())
    days = {
        _nth_weekday(year, 1, 0, 3),  # Martin Luther King Jr. Day
        _nth_weekday(year, 2, 0, 3),  # Washington's Birthday
        _easter(year) - timedelta(days=2),  # Good Friday
        memorial_day,
        observed(date(year, 6, 19)),
        observed(date(year, 7, 4)),
        _nth_weekday(year, 9, 0, 1),  # Labor Day
        _nth_weekday(year, 11, 3, 4),  # Thanksgiving
        observed(date(year, 12, 25)),
    }
    # A New Year's Day on a Saturday is not made up for on the Friday
    if date(year, 1, 1).weekday() != 5:
        days.add(observed(date(year, 1, 1)))
    return days


def session(day: date) -> Optional[tuple[float, float]]:
    """When the market opens and closes on a day, or None if it stays closed"""
    if day.weekday() >= 5 or day in holidays(day.year):
        return None
    short_days = {
        date(day.year, 7, 3),
        date(day.year, 12, 24),
        _nth_weekday(day.year, 11, 3, 4) + timedelta(days=1),
    }
    close = EARLY_CLOSE if day in short_days else CLOSE

    def at(clock: time) -> float:
        return NEW_YORK.localize(datetime.combine(day, clock)).timestamp()

    return at(OPEN), at(close)


def new_york_date(when: float) -> date:
    return datetime.fromtimestamp(when, timezone.utc).astimezone(NEW_YORK).date()


def us_market_status(now: float) -> MarketStatus:
    today = new_york_date(now)
    hours = session(today)
    if hours and hours[0] <= now < hours[1]:
        return MarketStatus(True, "The US stock market is open", *hours)

    day = today
    while not (hours := session(day)) or hours[0] <= now:
        day += timedelta(days=1)
    return MarketStatus(
        False,
        f"The US stock market is closed until {day:%A} {day.day} {day:%B}, 9:30 AM New York time",
        next_open=hours[0],
    )
