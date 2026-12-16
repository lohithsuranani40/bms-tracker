"""Notification routing tests (no network: urlopen is stubbed)."""
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bms_tracker as t  # noqa: E402


class NotifyTest(unittest.TestCase):
    def test_env_secrets_override_and_cloud_disables_desktop(self):
        env = {"TELEGRAM_BOT_TOKEN": "tok", "TELEGRAM_CHAT_ID": "42",
               "WHATSAPP_PHONE": "+911234567890", "CALLMEBOT_APIKEY": "key"}
        with mock.patch.dict(os.environ, env), mock.patch.object(t, "IN_CLOUD", True):
            n = t.notify_settings({"notify": {"desktop": True, "telegram": {"chat_id": "1"}}})
        self.assertEqual(n["telegram"], {"bot_token": "tok", "chat_id": "42"})
        self.assertEqual(n["whatsapp"]["callmebot_apikey"], "key")
        self.assertFalse(n["desktop"])
        self.assertFalse(n["open_browser"])

    def test_sends_whatsapp_and_telegram(self):
        calls = []
        fake = mock.MagicMock()
        def urlopen(req, timeout=None):
            calls.append(req if isinstance(req, str) else req.full_url)
            return fake
        cfg = {"notify": {"telegram": {"bot_token": "tok", "chat_id": "42"},
                          "whatsapp": {"phone": "+911234567890", "callmebot_apikey": "key"}}}
        with mock.patch.object(t, "IN_CLOUD", True), \
             mock.patch.object(t.urllib.request, "urlopen", urlopen), \
             mock.patch.dict(os.environ, {}, clear=False):
            for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "WHATSAPP_PHONE", "CALLMEBOT_APIKEY", "NTFY_TOPIC"):
                os.environ.pop(k, None)
            t.notify(cfg, "BMS: test", "AMB 09:50 AM", "https://in.bookmyshow.com/x")
        self.assertTrue(any("api.callmebot.com/whatsapp.php" in c and "apikey=key" in c for c in calls))
        self.assertTrue(any("api.telegram.org/bottok/sendMessage" in c for c in calls))

    def test_failure_alert_fires_once(self):
        state, sent = {}, []
        with mock.patch.object(t, "notify", lambda *a, **k: sent.append(a[1])), \
             mock.patch.object(t, "save_state", lambda s: None):
            for _ in range(t.FAILURE_ALERT_AFTER + 3):
                t.record_failure({}, state, "u")
        self.assertEqual(sent, ["BMS tracker is NOT working"])


if __name__ == "__main__":
    unittest.main()
