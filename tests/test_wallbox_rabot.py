import json
from dataclasses import asdict
from datetime import datetime
import io
import unittest
from unittest.mock import patch
from zoneinfo import ZoneInfo

from wallbox_rabot import Schedule, Scheduler, State, Tariff, plan_night
from wallbox_rabot.cli import sample
from wallbox_rabot.ha import HomeAssistant
from wallbox_rabot.rabot import parse_state
from wallbox_rabot.scheduler import ALLOWED, OTHER, STOPPED


class PlannerTests(unittest.TestCase):
    def setUp(self):
        self.schedule = Schedule()
        self.now, self.tariffs = sample(self.schedule)
        self.zone = ZoneInfo(self.schedule.timezone)
        self.opening, self.closing = self.schedule.bounds(self.now)

    def test_selects_cheapest_window(self):
        result = plan_night(self.tariffs, self.now)
        self.assertEqual(result.window.start, self.closing - 5 * 3600)
        self.assertEqual(result.window.end, self.closing - 3600)
        self.assertAlmostEqual(result.window.average_ct, 18)

    def test_negative_prices_and_hourly_input(self):
        intervals = [Tariff(t, t + 3600, -5 if t < self.opening + 4*3600 else 20)
                     for t in range(self.opening, self.closing, 3600)]
        result = plan_night(intervals, self.now)
        self.assertEqual(result.window.start, self.opening)
        self.assertEqual(result.window.average_ct, -5)

    def test_missing_and_conflicting_prices_block_start(self):
        for intervals in [(), self.tariffs[:-1], self.tariffs + (self.tariffs[-1],)]:
            with self.subTest(intervals=len(intervals)):
                self.assertIsNone(plan_night(intervals, self.now).window)

    def test_dst_bounds_and_elapsed_duration(self):
        for month, day, hours in [(3, 30, 12), (10, 26, 14)]:
            with self.subTest(month=month):
                now = datetime(2030, month, day, 17, tzinfo=self.zone)
                start, stop = self.schedule.bounds(now)
                self.assertEqual((stop - start) // 3600, hours)
                intervals = [Tariff(t, t + 900, t % 10000) for t in range(start, stop, 900)]
                result = plan_night(intervals, now)
                self.assertEqual(result.window.end - result.window.start, 4 * 3600)

    def test_start_poll_allows_first_minute(self):
        start = self.closing - 5 * 3600
        now = datetime.fromtimestamp(start + 59, self.zone)
        self.assertEqual(plan_night(self.tariffs, now).window.start, start)
        now = datetime.fromtimestamp(start + 60, self.zone)
        self.assertGreater(plan_night(self.tariffs, now).window.start, start)

    def test_parser_rejects_bad_units_and_non_finite(self):
        for state in [
            {"state": "unknown", "attributes": {"unit_of_measurement": "EUR/kWh"}},
            {"state": "nan", "attributes": {"unit_of_measurement": "€/kWh"}},
            {"state": "30", "attributes": {"unit_of_measurement": "ct/kWh"}},
        ]:
            with self.assertRaises(ValueError):
                parse_state(state)
        rows = [{"start": "2030-01-15T16:00:00Z", "end": "2030-01-15T16:15:00Z", "price": -0.02}]
        tariffs = parse_state({"state": "-0.02", "attributes": {"unit_of_measurement": "€/kWh", "prices": rows}})
        self.assertEqual(tariffs[0].cents, -2)


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        now, self.tariffs = sample(Schedule())
        self.zone = now.tzinfo
        self.window = plan_night(self.tariffs, now).window
        self.sent = []
        self.saved = State()
        self.scheduler = Scheduler(self.saved, self.save)

    def save(self, state):
        self.saved = State(**json.loads(json.dumps(asdict(state))))

    def poll(self, stamp, mode, tariffs=None, send=None):
        return self.scheduler.tick(datetime.fromtimestamp(stamp, self.zone),
                                   self.tariffs if tariffs is None else tariffs,
                                   mode, send or self.sent.append)

    def test_stop_after_restart_even_if_prices_missing(self):
        self.poll(self.window.start, STOPPED)
        self.assertEqual(self.saved.pending, "start")
        self.scheduler = Scheduler(self.saved, self.save)
        self.poll(self.window.end + 30, ALLOWED, ())
        self.assertEqual(self.sent, ["start", "stop"])
        self.assertEqual(self.saved.pending, "stop")
        self.scheduler = Scheduler(self.saved, self.save)
        self.poll(self.window.end + 60, STOPPED, ())
        self.assertIsNone(self.saved.owned_until)
        self.assertEqual(self.sent, ["start", "stop"])

    def test_ambiguous_start_commits_before_call_and_is_not_replayed(self):
        def fail(_):
            self.assertEqual(self.saved.pending, "start")
            raise RuntimeError("Simuliertes Zeitlimit")
        with self.assertRaises(RuntimeError):
            self.poll(self.window.start, STOPPED, send=fail)
        self.scheduler = Scheduler(self.saved, self.save)
        self.poll(self.window.start + 30, STOPPED)
        self.assertEqual(self.sent, [])
        self.poll(self.window.end, STOPPED, ())
        self.assertEqual(self.sent, ["stop"])

    def test_manual_mode_hands_back_control(self):
        self.poll(self.window.start, STOPPED)
        self.poll(self.window.start + 30, ALLOWED)
        self.poll(self.window.start + 60, OTHER)
        self.assertGreater(self.saved.paused_until, self.window.end)
        self.assertIsNone(self.saved.owned_until)
        self.poll(self.window.end, OTHER)
        self.assertEqual(self.sent, ["start"])

    def test_does_not_stop_a_charge_started_elsewhere(self):
        self.poll(self.window.start, ALLOWED)
        self.poll(self.window.end, ALLOWED, ())
        self.assertEqual(self.sent, [])

    def test_retries_stop_when_wallbox_has_not_acknowledged(self):
        self.poll(self.window.start, STOPPED)
        self.poll(self.window.start + 30, ALLOWED)
        self.poll(self.window.end, ALLOWED)
        self.poll(self.window.end + 30, ALLOWED)
        self.poll(self.window.end + 60, ALLOWED)
        self.assertEqual(self.sent, ["start", "stop", "stop"])

    def test_connection_loss_preserves_pending_stop(self):
        self.poll(self.window.start, STOPPED)
        self.poll(self.window.start + 30, ALLOWED)
        self.poll(self.window.end, None, ())
        self.assertIsNotNone(self.saved.owned_until)
        self.poll(self.window.end + 30, ALLOWED, ())
        self.assertEqual(self.sent, ["start", "stop"])


class AdapterTests(unittest.TestCase):
    def test_service_calls_use_only_the_configured_entities(self):
        ha = HomeAssistant("https://homeassistant.example", "synthetic-token",
                           "sensor.demo_rabot", "select.demo_wallbox")
        responses = [
            io.BytesIO(b'{"state":"locked","attributes":{"options":["fast","locked","optimized"]}}'),
            io.BytesIO(b'[]'),
            io.BytesIO(b'[]'),
        ]
        with patch.object(ha.opener, "open", side_effect=responses) as call:
            self.assertEqual(ha.observed(), STOPPED)
            ha.send("start")
            ha.send("stop")
        read, start, stop = [item.args[0] for item in call.call_args_list]
        self.assertTrue(read.full_url.endswith("/api/states/select.demo_wallbox"))
        self.assertEqual(read.get_method(), "GET")
        for request, mode in [(start, "fast"), (stop, "locked")]:
            self.assertTrue(request.full_url.endswith("/api/services/select/select_option"))
            self.assertEqual(json.loads(request.data), {"entity_id": "select.demo_wallbox", "option": mode})


if __name__ == "__main__":
    unittest.main()
