import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import ha_app
from wallbox_rabot.ha import HomeAssistant
from wallbox_rabot.scheduler import STOPPED


OPTIONS = {
    "enabled": False,
    "rabot_entity": "sensor.demo_rabot",
    "senec_entity": "select.demo_wallbox",
    "opening": "18:00",
    "closing": "07:00",
    "minutes": 240,
    "timezone": "Europe/Berlin",
}


class HomeAssistantAppTests(unittest.TestCase):
    def test_preview_default_never_starts_scheduler(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                (root / "options.json").write_text(json.dumps(dict(OPTIONS, enabled=enabled)))
                with patch.object(ha_app, "DATA", root), patch.dict("os.environ", {"SUPERVISOR_TOKEN": "synthetic"}), \
                     patch.object(ha_app, "preview") as preview, patch.object(ha_app, "run") as scheduler:
                    ha_app.main()
                    self.assertEqual(preview.call_count, int(not enabled))
                    self.assertEqual(scheduler.call_count, int(enabled))
                    if enabled:
                        self.assertEqual(scheduler.call_args.args[2], root / "state-select.demo_wallbox.json")
                        self.assertTrue(scheduler.call_args.kwargs["allow_legacy_active"])

    def test_internal_proxy_and_authentication(self):
        ha = HomeAssistant.from_supervisor("synthetic", OPTIONS["rabot_entity"], OPTIONS["senec_entity"])
        with patch.object(ha.opener, "open", return_value=io.BytesIO(
                b'{"state":"locked","attributes":{"options":["fast","locked"]}}')) as call:
            self.assertEqual(ha.observed(), STOPPED)
        request = call.call_args.args[0]
        self.assertEqual(request.full_url, "http://supervisor/core/api/states/select.demo_wallbox")
        self.assertEqual(request.headers["Authorization"], "Bearer synthetic")
