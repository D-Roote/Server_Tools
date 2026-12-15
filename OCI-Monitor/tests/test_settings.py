import tempfile
import unittest
from pathlib import Path

from oci_monitor.app import accept
from oci_monitor.monitor import command, connect, evaluate, get


class SettingsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "monitor.db"
        self.db = connect(self.path)
        self.addCleanup(self.db.close)

    def send(self, text, actor=1):
        accept(self.db, [{"update_id": 1, "message": {
            "chat": {"id": actor, "type": "private"}, "from": {"id": actor},
            "date": 100, "text": text}}], 1, 100)

    def test_help(self):
        self.assertIn("/settings", command(self.db, "/help", 0))
        self.assertIn("/set tx", command(self.db, "/help /set", 0))

    def test_save_and_apply(self):
        self.send("/set cpu 95 60 1")
        reopened = connect(self.path)
        self.addCleanup(reopened.close)
        self.assertIn("95", command(reopened, "/settings", 100))
        evaluate(reopened, "cpu", 95, 101)
        self.assertEqual(get(reopened, "rule.cpu"), [True, 0])

    def test_reject(self):
        self.send("/set cpu 90 75 1", actor=2)
        for text in ("/set cpu nan 70 1", "/set cpu 110 70 1", "/set cpu 70 80 1",
                     "/set cpu 80 70 0", "/set daily 25:00"):
            self.send(text)
        self.assertIsNone(get(self.db, "cfg.cpu"))
        self.assertIsNone(get(self.db, "cfg.daily"))

    def test_daily_reset(self):
        for clock in ("off", "23:59"):
            self.send("/set daily " + clock)
            self.assertEqual(get(self.db, "cfg.daily"), clock)
        self.send("/reset daily")
        self.assertEqual(get(self.db, "cfg.daily"), "09:00")

    def test_rule_transition(self):
        self.send("/set tx 5 2 1")
        evaluate(self.db, "tx", 6, 100)
        self.send("/reset tx")
        self.assertEqual(get(self.db, "rule.tx"), [True, 0])
        for t in range(3):
            evaluate(self.db, "tx", 6, 101+t)
        self.assertEqual(get(self.db, "rule.tx"), [False, 0])
