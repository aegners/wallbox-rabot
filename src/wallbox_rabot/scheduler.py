"""One charging session per night with explicit ownership of commands."""

from dataclasses import dataclass, replace
from datetime import datetime
from typing import Callable, Optional, Sequence

from .planner import Schedule, Tariff, plan_night

STOPPED = "stopped"
ALLOWED = "allowed"
OTHER = "other"
MODES = {STOPPED, ALLOWED, OTHER}
STOP_RETRY_SECONDS = 60
STOP_WATCH_SECONDS = 600


@dataclass(frozen=True)
class State:
    """Persist configuration separately. This state contains no credentials."""

    owned_until: Optional[int] = None
    attempted_night: Optional[int] = None
    paused_until: int = 0
    observed: Optional[str] = None
    pending: Optional[str] = None
    retry_at: int = 0
    stop_accepted: bool = False
    watch_until: int = 0

    def __post_init__(self):
        if self.observed is not None and self.observed not in MODES:
            raise ValueError("Unbekannter Wallbox-Zustand.")
        if self.pending not in {None, "start", "stop"}:
            raise ValueError("Unbekannter Wallbox-Befehl.")
        if self.pending and self.owned_until is None:
            raise ValueError("Ende des laufenden Ladefensters fehlt.")
        if type(self.stop_accepted) is not bool or (self.stop_accepted and self.pending != "stop"):
            raise ValueError("Ungültige Stoppbestätigung im Ladezustand.")
        if self.watch_until and self.owned_until is not None:
            raise ValueError("Stoppnachlauf und laufendes Ladefenster überschneiden sich.")
        for value in (self.owned_until, self.attempted_night, self.paused_until, self.retry_at, self.watch_until):
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError("Ungültiger Zeitstempel im Ladezustand.")
        if self.paused_until is None or self.retry_at is None or self.watch_until is None:
            raise ValueError("Zeitpunkt im Ladezustand fehlt.")


class Scheduler:
    """Advance the scheduler one poll at a time from a single caller.

    Pass a fresh mode observation (or None if unavailable) and a synchronous
    callback accepting "start" or "stop". The callback's return is not device
    confirmation. Save state durably before sending commands.
    """

    def __init__(self, state: State, save: Callable[[State], None], schedule: Schedule = Schedule()):
        self.state = state
        self.save = save
        self.schedule = schedule

    def _update(self, **changes):
        updated = replace(self.state, **changes)
        if updated != self.state:
            self.save(updated)
            self.state = updated

    def pause(self, now: datetime, observed: Optional[str] = None):
        """Hand back control after a manual mode change."""
        opening, closing = self.schedule.bounds(now)
        if now.timestamp() >= opening:
            opening, _ = self.schedule.bounds(datetime.fromtimestamp(closing, now.tzinfo))
        self._update(paused_until=opening, observed=observed, owned_until=None,
                     pending=None, retry_at=0, stop_accepted=False, watch_until=0)

    def _stop(self, stamp, observed, send):
        if self.state.stop_accepted and observed == STOPPED:
            self._update(observed=STOPPED, owned_until=None, pending=None, retry_at=0,
                         stop_accepted=False, watch_until=stamp + STOP_WATCH_SECONDS)
            return "Stopp bestätigt."
        if stamp < self.state.retry_at:
            return "Warte auf Bestätigung des Stopps."
        self._update(pending="stop", retry_at=stamp + STOP_RETRY_SECONDS, stop_accepted=False)
        send("stop")
        self._update(stop_accepted=True)
        return "Stopp angefordert."

    def tick(self, now: datetime, tariffs: Sequence[Tariff], observed: Optional[str],
             send: Callable[[str], None]) -> str:
        opening, _ = self.schedule.bounds(now)
        stamp = int(now.timestamp())
        state = self.state
        if state.watch_until > stamp:
            if observed == ALLOWED:
                # The earlier start may have reached the wallbox after the stop.
                self._update(owned_until=stamp, watch_until=0)
                return self._stop(stamp, observed, send)
            if observed != OTHER:
                return "Stopp bestätigt. Wallbox wird weiter beobachtet."
        if state.watch_until:
            self._update(watch_until=0)

        if state.owned_until is not None and stamp >= state.owned_until and observed != OTHER:
            return self._stop(stamp, observed, send)
        if observed not in MODES:
            return "Wallboxzustand fehlt."

        if state.pending == "start" and observed == ALLOWED:
            self._update(observed=observed, pending=None)
        elif state.observed is not None and observed != state.observed:
            self.pause(now, observed)
            return "Manuelle Modusänderung erkannt. Automatik pausiert."
        else:
            self._update(observed=observed)

        state = self.state
        if state.owned_until is not None:
            return "Ladefenster aktiv oder Start ausstehend."
        if stamp < state.paused_until:
            return "Automatik pausiert."
        if state.attempted_night == opening:
            return "Ladefenster dieser Nacht bereits bearbeitet."
        plan = plan_night(tariffs, now, self.schedule)
        if plan.window is None:
            return plan.reason
        if stamp < plan.window.start or observed != STOPPED:
            return "Warte auf Ladefenster und gesperrte Wallbox."
        self._update(owned_until=plan.window.end, attempted_night=opening, pending="start")
        send("start")
        return "Start angefordert."
