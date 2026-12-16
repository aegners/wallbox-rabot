import json
from dataclasses import asdict
from datetime import datetime
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch
from zoneinfo import ZoneInfo

from wallbox_rabot import Schedule, Scheduler, State, Tariff, plan_night
from wallbox_rabot.cli import load_state, run, sample, save_state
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
            [],
            {"state": "30", "attributes": {"unit_of_measurement": []}},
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
        self.assertEqual(self.sent, ["start", "stop"])
        self.poll(self.window.end + 30, ALLOWED, ())
        self.assertEqual(self.sent, ["start", "stop"])

    def test_failed_stop_cannot_be_confirmed_by_pre_start_state(self):
        self.poll(self.window.start, STOPPED)

        def fail(_):
            self.assertEqual(self.saved.pending, "stop")
            raise RuntimeError("Simuliertes Zeitlimit")

        with self.assertRaises(RuntimeError):
            self.poll(self.window.end, STOPPED, send=fail)
        self.scheduler = Scheduler(self.saved, self.save)
        self.poll(self.window.end + 30, STOPPED)
        self.assertEqual(self.saved.owned_until, self.window.end)
        self.assertFalse(self.saved.stop_accepted)
        self.poll(self.window.end + 60, ALLOWED)
        self.assertEqual(self.sent, ["start", "stop"])

    def test_delayed_start_after_stop_confirmation_is_stopped_after_restart(self):
        self.poll(self.window.start, STOPPED)
        self.poll(self.window.end, STOPPED)
        self.poll(self.window.end + 30, STOPPED)
        self.assertIsNone(self.saved.owned_until)
        self.scheduler = Scheduler(self.saved, self.save)
        self.poll(self.window.end + 90, ALLOWED)
        self.assertEqual(self.sent, ["start", "stop", "stop"])

    def test_manual_fast_after_watch_period_is_preserved(self):
        self.poll(self.window.start, STOPPED)
        self.poll(self.window.end, STOPPED)
        self.poll(self.window.end + 30, STOPPED)
        self.poll(self.saved.watch_until, ALLOWED)
        self.assertEqual(self.sent, ["start", "stop"])
        self.assertGreater(self.saved.paused_until, self.window.end)


class StateFileTests(unittest.TestCase):
    target = {"url": "https://homeassistant.example", "entity_id": "select.demo_wallbox"}

    def test_state_is_bound_to_host_and_wallbox(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            original = State(owned_until=100, pending="stop", stop_accepted=True)
            save_state(path, self.target, original)
            self.assertEqual(load_state(path, self.target), original)
            for other in (dict(self.target, url="https://other.example"),
                          dict(self.target, entity_id="select.other_wallbox")):
                with self.assertRaisesRegex(RuntimeError, "anderen Home-Assistant-Adresse oder Wallbox"):
                    load_state(path, other)
            self.assertEqual(load_state(path, self.target), original)

    def test_active_legacy_state_requires_known_target(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            legacy = asdict(State(owned_until=100, pending="stop"))
            legacy.pop("watch_until")
            legacy.pop("stop_accepted")
            path.write_text(json.dumps(legacy))
            with self.assertRaisesRegex(RuntimeError, "aktives Ladefenster ohne Wallbox-Zuordnung"):
                load_state(path, self.target)
            self.assertEqual(json.loads(path.read_text()), legacy)
            migrated = load_state(path, self.target, allow_legacy_active=True)
            self.assertEqual(migrated.owned_until, 100)
            self.assertFalse(migrated.stop_accepted)
            self.assertEqual(load_state(path, self.target), migrated)

    def test_idle_legacy_state_migrates(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            original = State(attempted_night=100)
            legacy = asdict(original)
            legacy.pop("watch_until")
            legacy.pop("stop_accepted")
            path.write_text(json.dumps(legacy))
            self.assertEqual(load_state(path, self.target), original)
            self.assertEqual(json.loads(path.read_text())["target"], self.target)

    def test_run_attempts_due_stop_when_status_read_raises(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "state.json"
            save_state(path, self.target, State(owned_until=100, pending="start"))
            controller = Mock(url=self.target["url"], mode_entity=self.target["entity_id"])
            controller.observed.side_effect = RuntimeError("Simulierter Verbindungsfehler")
            with patch("wallbox_rabot.cli.sleep", side_effect=KeyboardInterrupt), patch("builtins.print"):
                with self.assertRaises(KeyboardInterrupt):
                    run(controller, Schedule(), path)
            controller.send.assert_called_once_with("stop")
            controller.tariffs.assert_not_called()
            self.assertTrue(load_state(path, self.target).stop_accepted)


class AdapterTests(unittest.TestCase):
    def test_requires_https_outside_loopback(self):
        for url in ("http://homeassistant.local:8123", "http://192.0.2.1:8123", "http://supervisor"):
            with self.subTest(url=url), self.assertRaisesRegex(ValueError, "benötigt HTTPS"):
                HomeAssistant(url, "synthetic", "sensor.demo_rabot", "select.demo_wallbox")
        for url in ("https://homeassistant.example", "http://127.0.0.1:8123", "http://[::1]:8123"):
            ha = HomeAssistant(url, "synthetic", "sensor.demo_rabot", "select.demo_wallbox")
            self.assertEqual(ha.url, url)

    def test_malformed_observation_is_unavailable(self):
        ha = HomeAssistant("https://homeassistant.example", "synthetic",
                           "sensor.demo_rabot", "select.demo_wallbox")
        for body in ([], {"attributes": None}, {"attributes": {"options": ["fast", "locked", []]}, "state": []}):
            with patch.object(ha, "_request", return_value=body):
                self.assertIsNone(ha.observed())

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
