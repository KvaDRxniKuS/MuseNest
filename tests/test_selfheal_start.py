"""«Не запускается свернутый»: a stuck instance holds the port.

The pre-0.5.50 restart chain could leave a zombie MuseNest holding port
5000 (its tray icon long dead); the new instance used to exit silently
(«порт занят») — run.bat appeared broken. Now the startup self-heals: the
PID listening on the port is identified (MuseNest answers /api/settings,
or NOTHING answers — a hung listener) and stopped; a foreign app that
ANSWERS is left alone. /api/quit gives newer instances a clean localhost
stop handle.
"""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import app as app_mod  # noqa: E402


class QuitEndpoint(unittest.TestCase):

    def setUp(self):
        self.client = app_mod.app.test_client()

    def test_localhost_quit_schedules_the_stop(self):
        fired = []

        def _fake_timer(delay, fn):
            fired.append((delay, fn))
            return types.SimpleNamespace(start=lambda: None)

        with mock.patch.object(app_mod.threading, "Timer",
                               side_effect=_fake_timer):
            res = self.client.post("/api/quit",
                                   environ_base={"REMOTE_ADDR": "127.0.0.1"})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), {"ok": True})
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0][0], 0.3)

    def test_non_local_addresses_are_refused(self):
        res = self.client.post("/api/quit",
                               environ_base={"REMOTE_ADDR": "192.168.1.5"})

        self.assertEqual(res.status_code, 403,
                         "a LAN/browser page must not stop the app")


class HealBusyPort(unittest.TestCase):

    def _netstat(self, pid="1234"):
        return (
            "  TCP    0.0.0.0:135           0.0.0.0:0   LISTENING   777\n"
            f"  TCP    0.0.0.0:5000          0.0.0.0:0   LISTENING   {pid}\n"
        )

    def test_busy_pid_parses_netstat(self):
        import subprocess
        fake = types.SimpleNamespace(stdout=self._netstat("4242"))
        with mock.patch.object(subprocess, "run", return_value=fake), \
             mock.patch.object(app_mod.os, "name", "nt"):
            self.assertEqual(app_mod._busy_pid(5000), "4242")

    def test_busy_pid_ignores_other_ports(self):
        import subprocess
        fake = types.SimpleNamespace(stdout=self._netstat("4242"))
        with mock.patch.object(subprocess, "run", return_value=fake), \
             mock.patch.object(app_mod.os, "name", "nt"):
            self.assertIsNone(app_mod._busy_pid(5050))

    def test_a_musenest_zombie_is_killed(self):
        import subprocess
        killed = []
        fake = types.SimpleNamespace(returncode=0)
        with mock.patch.object(app_mod, "_busy_pid", return_value="777"), \
             mock.patch.object(app_mod, "_probe_is_musenest",
                               return_value=True), \
             mock.patch.object(subprocess, "run",
                               side_effect=lambda cmd, **k:
                               killed.append(cmd) or fake), \
             mock.patch.object(app_mod.os, "name", "nt"):
            self.assertTrue(app_mod._heal_busy_port(5000))
        self.assertEqual(killed[0][:3], ["taskkill", "/F", "/PID"])
        self.assertEqual(killed[0][3], "777")

    def test_a_foreign_app_is_left_alone(self):
        import subprocess
        killed = []
        with mock.patch.object(app_mod, "_busy_pid", return_value="777"), \
             mock.patch.object(app_mod, "_probe_is_musenest",
                               return_value=False), \
             mock.patch.object(subprocess, "run",
                               side_effect=lambda cmd, **k:
                               killed.append(cmd)), \
             mock.patch.object(app_mod.os, "name", "nt"):
            self.assertFalse(app_mod._heal_busy_port(5000))
        self.assertEqual(killed, [],
                         "a responding non-MuseNest app is not killed")

    def test_a_hung_listener_is_killed_too(self):
        import subprocess
        killed = []
        with mock.patch.object(app_mod, "_busy_pid", return_value="777"), \
             mock.patch.object(app_mod, "_probe_is_musenest",
                               return_value=None), \
             mock.patch.object(subprocess, "run",
                               side_effect=lambda cmd, **k:
                               killed.append(cmd)), \
             mock.patch.object(app_mod.os, "name", "nt"):
            self.assertTrue(app_mod._heal_busy_port(5000))
        self.assertEqual(len(killed), 1)


if __name__ == "__main__":
    unittest.main()
