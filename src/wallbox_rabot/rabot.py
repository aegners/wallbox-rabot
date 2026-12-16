"""Read a Rabot price entity supplied by Home Assistant."""

from datetime import datetime
from math import isfinite
from typing import Mapping, Tuple

from .planner import Tariff


def parse_state(state: Mapping) -> Tuple[Tariff, ...]:
    """Convert the entity's EUR/kWh intervals into cents per kWh."""
    attributes = state.get("attributes") if isinstance(state, Mapping) else None
    if not isinstance(attributes, dict) or attributes.get("unit_of_measurement") not in ("EUR/kWh", "€/kWh"):
        raise ValueError("Rabot-Preiseinheit nicht bestätigt.")
    try:
        current = float(state["state"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("Rabot-Sensorwert fehlt.") from None
    rows = attributes.get("prices")
    if not isfinite(current) or not isinstance(rows, list) or not rows:
        raise ValueError("Rabot-Preisvorschau fehlt.")

    tariffs = []
    for row in rows:
        try:
            start = datetime.fromisoformat(row["start"].replace("Z", "+00:00"))
            end = datetime.fromisoformat(row["end"].replace("Z", "+00:00"))
            price = float(row["price"]) * 100
            if (start.utcoffset() is None or end.utcoffset() is None
                    or start.microsecond or end.microsecond or end <= start or not isfinite(price)):
                raise ValueError()
        except (KeyError, TypeError, ValueError, AttributeError):
            raise ValueError("Ungültiges Intervall in der Rabot-Preisvorschau.") from None
        tariffs.append(Tariff(int(start.timestamp()), int(end.timestamp()), round(price, 6)))
    return tuple(sorted(tariffs, key=lambda tariff: tariff.start))
