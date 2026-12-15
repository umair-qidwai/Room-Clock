"""Offline tests for the built-in AI usage collector (fixtures, not account data)."""
import asyncio
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import usage_monitor as um


class ParserTests(unittest.TestCase):
    def test_codex_windows_are_mapped_by_duration(self):
        result = um.parse_codex({'rateLimits': {
            'primary': {'usedPercent': 23, 'windowDurationMins': 10080, 'resetsAt': 1800000000},
            'secondary': {'usedPercent': 51, 'windowDurationMins': 299, 'resetsAt': 1799999999}}})
        self.assertEqual(result['weekly_remaining'], 77)
        self.assertEqual(result['five_hour_remaining'], 49)
        self.assertTrue(result['five_hour_reset'].endswith('+00:00'))

    def test_claude_oauth_usage_maps(self):
        now = '2026-11-23T20:00:00+00:00'
        result = um.parse_claude_oauth({'five_hour': {'utilization': 25, 'resets_at': now},
                                        'seven_day': {'utilization': 62, 'resets_at': None}}, now=now)
        self.assertEqual((result['five_hour_remaining'], result['weekly_remaining']), (75, 38))
        self.assertEqual(result['last_provider_update'], now)

    def test_missing_window_is_cleared(self):
        result = um.parse_codex({'rateLimits': {'primary': {'usedPercent': 10, 'windowDurationMins': 10080}}})
        self.assertIsNone(result['five_hour_remaining'])
        self.assertEqual(result['weekly_remaining'], 90)

    def test_invalid_values_are_rejected(self):
        for used, duration in [(True, 300), (-1, 300), (101, 300), (float('nan'), 300), (10, 60)]:
            with self.subTest(used=used, duration=duration), self.assertRaises(ValueError):
                um.parse_codex({'rateLimits': {'primary': {'usedPercent': used, 'windowDurationMins': duration}}})

    def test_errors_are_classified_without_raw_text(self):
        err = um.classified_error('HTTP 401 secret-token-abc')
        self.assertEqual(err.kind, 'needs_login')
        self.assertNotIn('secret', str(err))
        self.assertEqual(um.classified_error('429').kind, 'rate_limited')

    def test_command_override_allows_wrappers(self):
        with patch.dict(os.environ, {'CLAUDE_CMD': 'grun /opt/claude'}):
            self.assertEqual(um.command('CLAUDE_CMD', 'claude'), ['grun', '/opt/claude'])
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(um.command('CLAUDE_CMD', 'claude'), ['claude'])


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_missing_logins_report_needs_login_without_spawning(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(um, 'spawn') as spawn:
            for fetch in (um.fetch_codex, um.fetch_claude):
                with self.subTest(fetch=fetch.__name__), self.assertRaises(um.CollectorError) as caught:
                    await fetch(auth_dir=Path(tmp) / 'absent')
                self.assertEqual(caught.exception.kind, 'needs_login')
            spawn.assert_not_called()


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.file = Path(self.tmp.name) / 'state.json'

    def tearDown(self):
        self.tmp.cleanup()

    async def test_success_is_saved_privately_and_failure_keeps_cached_values(self):
        good = {**um.empty_windows(), 'five_hour_remaining': 80.0, 'weekly_remaining': 60.0,
                'last_provider_update': '2026-12-14T00:00:00+00:00', 'source': 'test'}
        calls = [good, um.CollectorError('rate_limited', 'slow down')]

        async def fetch():
            item = calls.pop(0)
            if isinstance(item, Exception): raise item
            return item

        monitor = um.UsageMonitor(self.file, ('codex',), {'codex': fetch})
        self.assertEqual(await monitor.run_once('codex'), 300)
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o600)
        self.assertEqual(await monitor.run_once('codex'), 900)
        snap = monitor.snapshot()['codex']
        self.assertEqual((snap['status'], snap['five_hour_remaining']), ('rate_limited', 80.0))
        self.assertEqual(snap['last_provider_update'], '2026-12-14T00:00:00+00:00')
        # A restart shows the last good values immediately.
        reloaded = um.UsageMonitor(self.file, ('codex',)).snapshot()['codex']
        self.assertEqual((reloaded['five_hour_remaining'], reloaded['status']), (80.0, 'starting'))

    async def test_needs_login_only_rechecks_locally_every_minute(self):
        async def fetch(): raise um.CollectorError('needs_login', 'sign in')
        monitor = um.UsageMonitor(self.file, ('claude',), {'claude': fetch})
        self.assertEqual(await monitor.run_once('claude'), 60)

    def test_poll_interval_cannot_go_below_five_minutes(self):
        self.assertEqual(um.UsageMonitor(self.file, poll_seconds=5).poll_seconds, 300)

    def test_disabled_unless_opted_in(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(um.from_env())
        with patch.dict(os.environ, {'AI_USAGE_LOCAL': '1', 'AI_USAGE_PROVIDERS': 'codex',
                                     'AI_USAGE_STATE_FILE': str(self.file)}, clear=True):
            self.assertEqual(um.from_env().providers, ('codex',))


if __name__ == '__main__':
    unittest.main()
