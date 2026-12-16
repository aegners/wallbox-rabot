"""Entrypoint for the Home Assistant OS app."""

from datetime import datetime, time
from pathlib import Path
from time import sleep
from zoneinfo import ZoneInfo
import json
import os

from wallbox_rabot.cli import run, show_plan
from wallbox_rabot.ha import HomeAssistant
from wallbox_rabot.planner import Schedule, plan_night

DATA = Path("/data")


def configuration(path):
    options = json.loads(path.read_text())
    enabled = options["enabled"]
    if type(enabled) is not bool:
        raise ValueError("enabled muss ein Wahrheitswert sein.")
    schedule = Schedule(time.fromisoformat(options["opening"]), time.fromisoformat(options["closing"]),
                        options["minutes"], options["timezone"])
    return enabled, schedule, options["rabot_entity"], options["senec_entity"]


def preview(controller, schedule):
    zone = ZoneInfo(schedule.timezone)
    print("Vorschau aktiv. Ergebnisse stehen im App-Protokoll.", flush=True)
    last = None
    while True:
        try:
            result = plan_night(controller.tariffs(), datetime.now(zone), schedule)
            if result != last:
                show_plan(result, zone)
                last = result
        except (RuntimeError, ValueError) as error:
            print(f"Vorschau wartet auf Rabot-Preise. {error}", flush=True)
        sleep(60)


def main():
    enabled, schedule, prices, mode = configuration(DATA / "options.json")
    if not prices or not mode:
        raise SystemExit("Rabot-Preis- und SENEC-Modusentität in der App konfigurieren.")

    controller = HomeAssistant.from_supervisor(os.environ.get("SUPERVISOR_TOKEN"), prices, mode)
    if enabled:
        # A previous plan must never issue a stop against a different entity.
        # Older app releases already scoped the file to this Supervisor and entity.
        run(controller, schedule, DATA / f"state-{mode}.json", allow_legacy_active=True)
    else:
        preview(controller, schedule)


if __name__ == "__main__":
    main()
