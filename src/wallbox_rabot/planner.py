"""Plan charging with time-weighted tariffs and local overnight boundaries."""

from dataclasses import dataclass
from datetime import datetime, time, timedelta
from math import isfinite
from typing import Optional, Sequence
from zoneinfo import ZoneInfo

QUARTER = 15 * 60


@dataclass(frozen=True)
class Tariff:
    """Unix timestamps and a gross price in cents per kWh."""

    start: int
    end: int
    cents: float


@dataclass(frozen=True)
class Schedule:
    opening: time = time(18)
    closing: time = time(7)
    minutes: int = 240
    timezone: str = "Europe/Berlin"

    def __post_init__(self):
        if self.opening <= self.closing:
            raise ValueError("Das Nachtfenster muss über Mitternacht reichen.")
        for boundary in (self.opening, self.closing):
            if boundary.tzinfo or boundary.minute % 15 or boundary.second or boundary.microsecond:
                raise ValueError("Fenstergrenzen müssen lokale Viertelstunden sein.")
        if self.minutes <= 0 or self.minutes % 15:
            raise ValueError("Die Dauer muss ein positives Vielfaches von 15 Minuten sein.")
        ZoneInfo(self.timezone)

    def bounds(self, now: datetime):
        if now.utcoffset() is None:
            raise ValueError("Der Zeitpunkt braucht eine Zeitzone.")
        zone = ZoneInfo(self.timezone)
        local = now.astimezone(zone)
        evening = local.date()
        if local.time() < self.closing:
            evening -= timedelta(days=1)
        return (
            int(datetime.combine(evening, self.opening, zone).timestamp()),
            int(datetime.combine(evening + timedelta(days=1), self.closing, zone).timestamp()),
        )


@dataclass(frozen=True)
class Window:
    start: int
    end: int
    average_ct: float


@dataclass(frozen=True)
class Plan:
    window: Optional[Window] = None
    reason: Optional[str] = None


def plan_night(tariffs: Sequence[Tariff], now: datetime, schedule: Schedule = Schedule()) -> Plan:
    """Select the cheapest window from a fully priced remainder of the night.

    Like Hausblick, compare contiguous intervals at constant charging power.
    Split aligned longer tariff intervals into quarters and compare in UTC,
    including both occurrences of a repeated hour.
    """
    opening, closing = schedule.bounds(now)
    stamp = now.timestamp()
    # The current quarter can still be selected on the first poll after its start.
    earliest = max(opening, int((stamp + QUARTER - 60) // QUARTER) * QUARTER)
    duration = schedule.minutes // 15
    if closing - earliest < schedule.minutes * 60:
        return Plan(reason="Das verbleibende Nachtfenster ist zu kurz.")

    rates = {}
    for tariff in tariffs:
        if tariff.end <= earliest or tariff.start >= closing:
            continue
        if (tariff.start % QUARTER or tariff.end % QUARTER
                or tariff.end <= tariff.start or not isfinite(tariff.cents)):
            return Plan(reason="Ungültiges Tarifintervall im Nachtfenster.")
        for t in range(max(tariff.start, earliest), min(tariff.end, closing), QUARTER):
            if t in rates:
                return Plan(reason="Überlappende Tarifintervalle im Nachtfenster.")
            rates[t] = tariff.cents

    starts = list(range(earliest, closing, QUARTER))
    if any(t not in rates for t in starts):
        return Plan(reason="Für das verbleibende Nachtfenster fehlen Preise.")

    options = [
        (sum(rates[t] for t in starts[index:index + duration]), start)
        for index, start in enumerate(starts[:len(starts) - duration + 1])
    ]
    total, start = min(options)
    return Plan(Window(start, start + schedule.minutes * 60, round(total / duration, 4)))
