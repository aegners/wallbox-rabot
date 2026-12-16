"""Run the SENEC/Rabot demonstration with synthetic prices."""

from wallbox_rabot.cli import demo
from wallbox_rabot.planner import Schedule


if __name__ == "__main__":
    demo(Schedule())
