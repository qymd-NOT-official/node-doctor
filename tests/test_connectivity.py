import unittest
from pathlib import Path
from unittest.mock import call, patch

import node_doctor as doctor


class ConnectivityTests(unittest.TestCase):
    def setUp(self):
        self.ctl = doctor.Controller("http://localhost:12345", "http://localhost:12346")
        self.target = doctor.Target("test", "group", "http://example.test/check", 204,
                                    ["old", "skip", "new"], ["skip"], ("chatgpt", "dmm"))
        cfg = doctor.Config(20, 60, 6, 4000, Path("unused"), [self.ctl], [self.target])
        self.enterContext(patch.object(doctor, "CFG", cfg, create=True))
        self.enterContext(patch.object(doctor, "log"))
        self.enterContext(patch.object(doctor.time, "sleep"))
        self.selected = "old"
        self.enterContext(patch.object(doctor, "current", side_effect=lambda *_: self.selected))
        self.pin = self.enterContext(patch.object(doctor, "pin", side_effect=self.select))
        self.delay = self.enterContext(patch.object(doctor, "delay", return_value=50))
        self.probe = self.enterContext(patch.object(doctor, "probe_ok", return_value=True))

    def select(self, ctl, group, node):
        self.selected = node

    def test_presets_do_not_affect_automatic_checks(self):
        doctor.ward_round(self.ctl)
        self.assertEqual(self.probe.call_count, 1)
        self.assertEqual(self.probe.call_args.args[1:], (self.target.probe_url, 204, 6))
        self.delay.assert_not_called()
        self.pin.assert_not_called()

    def test_manual_reports_each_site_without_switching(self):
        self.probe.side_effect = [False, True]
        results = doctor.check_sites(self.ctl, self.target.sites, 6)
        self.assertEqual(results, {"ChatGPT": False, "DMM GAMES": True})
        self.assertEqual([c.args[1] for c in self.probe.call_args_list],
                         [doctor.SITE_PRESETS[s][1] for s in self.target.sites])
        self.pin.assert_not_called()
        self.delay.assert_not_called()

    def test_transient_failure(self):
        self.probe.side_effect = [False, True]
        doctor.ward_round(self.ctl)
        self.delay.assert_not_called()
        self.pin.assert_not_called()

    def test_recovers_during_background_test(self):
        self.probe.side_effect = [False, False, True]
        doctor.ward_round(self.ctl)
        self.delay.assert_called_once_with(self.ctl, "new", self.target.probe_url)
        self.pin.assert_not_called()

    def test_manual_change_during_scan_wins(self):
        self.probe.return_value = False

        def manual(*args):
            self.selected = "manual"
            return 10

        self.delay.side_effect = manual
        doctor.ward_round(self.ctl)
        self.pin.assert_not_called()

    def test_outage_switches_only_after_background_test(self):
        self.probe.side_effect = [False, False, False, True]
        doctor.ward_round(self.ctl)
        self.delay.assert_called_once_with(self.ctl, "new", self.target.probe_url)
        self.pin.assert_called_once_with(self.ctl, "group", "new")
        self.assertTrue(all(c.args[1:] == (self.target.probe_url, 204, 6)
                            for c in self.probe.call_args_list))

    def test_failed_candidate_restores_original(self):
        self.probe.return_value = False
        doctor.ward_round(self.ctl)
        self.assertEqual(self.pin.call_args_list, [
            call(self.ctl, "group", "new"), call(self.ctl, "group", "old")])
