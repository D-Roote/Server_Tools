import unittest
from oci_monitor.app import accept
from oci_monitor.monitor import command, connect, evaluate, get, sample


class MonitorTest(unittest.TestCase):
    def setUp(self):
        self.db = connect(":memory:")
        self.addCleanup(self.db.close)

    def test_alert_recovery(self):
        for v in [90, 90, 70, 85, 86, 87, 99, 75, 75, 75]:
            evaluate(self.db, "cpu", v, 100)
        events = self.db.execute("select msg from events").fetchall()
        self.assertEqual([s[0].split()[0] for s in events], ["경보", "복구"])

    def test_gap(self):
        for consecutive in [True, True, False]:
            evaluate(self.db, "cpu", 90, 100, consecutive)
        self.assertEqual(get(self.db, "rule.cpu"), [False, 1])

    def test_auth_and_mute(self):
        for actor, chat, kind, date in [(2, 1, "private", 500), (1, 1, "group", 500),
                                         (1, 2, "private", 500), (1, 1, "private", 1)]:
            accept(self.db, [{"update_id": 3, "message": {"chat": {"id": chat, "type": kind},
                   "from": {"id": actor}, "text": "/mute 60", "date": date}}], 1, 500)
        self.assertIsNone(get(self.db, "mute"))
        command(self.db, "/mute 60", 500)
        for i in range(3):
            evaluate(self.db, "cpu", 95, 501+i)
        self.assertEqual(self.db.execute("select count(*) from queue").fetchone()[0], 0)
        self.assertIn("경보", command(self.db, "/events", 505))
        command(self.db, "/resume", 510)
        self.assertEqual(get(self.db, "mute"), 0)

    def test_sample(self):
        sample(self.db, (0, 100, 30, 10, 20, 30, 40),
               (60, 200, 55, 10, 20+60*1048576, 35, 45), 1000)
        self.assertIn("CPU 75.00 %", command(self.db, "/status", 1001))
        self.assertIn("1.00 MiB/s", command(self.db, "/report", 1001))

    def test_queue_cap_and_bot_suffix(self):
        from oci_monitor.monitor import enqueue
        for i in range(150):
            enqueue(self.db, str(i))
        self.assertEqual(self.db.execute("select count(*) from queue").fetchone()[0], 100)
        self.assertIn("명령 목록", command(self.db, "/help@my_bot", 1) + "명령 목록")
        self.assertEqual(command(self.db, "/settings@my_bot", 1), command(self.db, "/settings", 1))
