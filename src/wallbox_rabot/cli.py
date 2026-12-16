"""Offline demo and an opt-in Home Assistant polling example."""

from argparse import ArgumentParser
from dataclasses import asdict
from datetime import datetime, time, timedelta
from pathlib import Path
import json
import os
import tempfile
from time import sleep
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .ha import HomeAssistant
from .planner import QUARTER, Schedule, plan_night
from .rabot import parse_state
from .scheduler import ALLOWED, STOPPED, Scheduler, State


def sample(options):
    now = datetime(2030, 1, 15, 17, tzinfo=ZoneInfo(options.timezone))
    opening, closing = options.bounds(now)
    rows = []
    morning = datetime.fromtimestamp(closing, now.tzinfo)
    for start in range(opening, closing, QUARTER):
        local = datetime.fromtimestamp(start, now.tzinfo)
        rows.append({
            "start": local.isoformat(),
            "end": datetime.fromtimestamp(start + QUARTER, now.tzinfo).isoformat(),
            "price": 0.18 if morning - timedelta(hours=5) <= local < morning - timedelta(hours=1) else 0.33,
        })
    return now, parse_state({"state": "0.33", "attributes": {"unit_of_measurement": "EUR/kWh", "prices": rows}})


def show_plan(plan, zone):
    if plan.window is None:
        print(plan.reason)
        return
    window = plan.window
    start, end = [datetime.fromtimestamp(t, zone) for t in (window.start, window.end)]
    print(f"{start:%d.%m. %H:%M} bis {end:%d.%m. %H:%M} · {window.average_ct:.2f} ct/kWh")


def demo(schedule):
    now, tariffs = sample(schedule)
    plan = plan_night(tariffs, now, schedule)
    show_plan(plan, now.tzinfo)
    if plan.window is None:
        return
    scheduler = Scheduler(State(), lambda _: None, schedule)
    def send(command):
        print(f"Simulierter Befehl: {command}")

    scheduler.tick(datetime.fromtimestamp(plan.window.start, now.tzinfo), tariffs, STOPPED, send)
    scheduler.tick(datetime.fromtimestamp(plan.window.end, now.tzinfo), tariffs, ALLOWED, send)


def save_state(path, target, state):
    fd, scratch = tempfile.mkstemp(prefix=".state-", suffix=".json", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump({"version": 1, "target": target, "state": asdict(state)}, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(scratch, path)
    finally:
        Path(scratch).unlink(missing_ok=True)


def load_state(path, target, *, allow_legacy_active=False):
    if not path.exists():
        return State()
    saved = json.loads(path.read_text())
    keys = asdict(State()).keys()
    if isinstance(saved, dict) and saved.keys() == keys - {"stop_accepted", "watch_until"}:
        state = State(**saved)
        if state.owned_until is not None and not allow_legacy_active:
            raise RuntimeError("Die alte Zustandsdatei enthält ein aktives Ladefenster ohne Wallbox-Zuordnung. "
                               "Wallbox prüfen und sperren, dann eine neue Zustandsdatei wählen.")
        save_state(path, target, state)
        return state
    if (not isinstance(saved, dict) or saved.keys() != {"version", "target", "state"}
            or type(saved["version"]) is not int or saved["version"] != 1
            or not isinstance(saved["state"], dict) or saved["state"].keys() != keys):
        raise RuntimeError("Die gespeicherte Ladeplanung ist unvollständig oder ungültig.")
    if saved["target"] != target:
        raise RuntimeError("Die Zustandsdatei gehört zu einer anderen Home-Assistant-Adresse oder Wallbox.")
    return State(**saved["state"])


def run(controller, schedule, path, *, allow_legacy_active=False):
    try:
        import fcntl
    except ImportError:
        raise RuntimeError("Der Live-Beispielbetrieb benötigt ein POSIX-System.") from None
    path.parent.mkdir(parents=True, exist_ok=True)
    # A separate lock file remains stable across atomic state replacements.
    lock_path = path.with_suffix(path.suffix + ".lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o600)
    with os.fdopen(fd, "w") as lockfile:
        try:
            fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError("Für diese Zustandsdatei läuft bereits eine Instanz.") from None
        target = {"url": controller.url, "entity_id": controller.mode_entity}
        state = load_state(path, target, allow_legacy_active=allow_legacy_active)
        scheduler = Scheduler(state, lambda value: save_state(path, target, value), schedule)
        zone = ZoneInfo(schedule.timezone)
        last_status = None
        while True:
            try:
                try:
                    observed = controller.observed()
                except RuntimeError:
                    observed = None
                prices = ()
                if (observed == STOPPED and scheduler.state.owned_until is None
                        and datetime.now(zone).timestamp() >= scheduler.state.watch_until):
                    try:
                        prices = controller.tariffs()
                    except (ValueError, RuntimeError):
                        pass
                message = scheduler.tick(datetime.now(zone), prices, observed, controller.send)
            except RuntimeError as error:
                message = str(error)
            if message != last_status:
                print(message, flush=True)
                last_status = message
            sleep(30)


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--opening", type=time.fromisoformat, default=time(18))
    parser.add_argument("--closing", type=time.fromisoformat, default=time(7))
    parser.add_argument("--minutes", type=int, default=240)
    parser.add_argument("--timezone", default="Europe/Berlin")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("demo", help="Synthetische Preise und simulierte Befehle")
    for name in ("preview", "run"):
        command = commands.add_parser(name)
        command.add_argument("--url", required=True)
        command.add_argument("--rabot", required=True)
        command.add_argument("--senec", required=True)
        if name == "run":
            command.add_argument("--state", type=Path, required=True)
            command.add_argument("--apply", action="store_true", required=True)

    args = parser.parse_args(argv)
    try:
        schedule = Schedule(args.opening, args.closing, args.minutes, args.timezone)
        if args.command == "demo":
            demo(schedule)
        else:
            ha = HomeAssistant(args.url, os.environ.get("WALLBOX_RABOT_HA_TOKEN"), args.rabot, args.senec)
            if args.command == "preview":
                zone = ZoneInfo(schedule.timezone)
                show_plan(plan_night(ha.tariffs(), datetime.now(zone), schedule), zone)
            else:
                run(ha, schedule, args.state.resolve())
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, TypeError, ValueError, ZoneInfoNotFoundError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
