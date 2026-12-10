import importlib
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient


def telemetry(**changes):
    data = dict(client_id='clock-1', event='heartbeat', visible=True,
                tick_age_ms=12, frame_age_ms=24, secure_context=False,
                wake_lock_supported=True, wake_lock_held=False,
                displayed_time='12:34:56', expected_time='12:34:56', errors=0)
    data.update(changes)
    return data


class DisplayHealthTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / 'private' / 'health.jsonl'
        self.env = patch.dict(os.environ, {'ROOM_CLOCK_DIAGNOSTICS_FILE': str(self.path)})
        self.env.start()
        self.addCleanup(self.env.stop)
        import app
        self.app = importlib.reload(app)
        self.client = TestClient(self.app.app)
        import display_health
        self.health = display_health
        self.store = display_health.DisplayHealthStore(self.path)
        self.store_patch = patch.object(display_health, 'store', self.store)
        self.store_patch.start()
        self.addCleanup(self.store_patch.stop)

    def test_telemetry_round_trip_uses_server_timestamps(self):
        response = self.client.post('/api/display-health', json=telemetry())
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        result = self.client.get('/api/display-health')
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers['cache-control'], 'no-store')
        data = result.json()
        self.assertEqual(len(data['events']), 1)
        event = data['events'][0]
        self.assertEqual(event['client_id'], 'clock-1')
        self.assertIsInstance(event['received_at'], float)
        client = data['clients'][0]
        self.assertGreaterEqual(client['last_seen_age_ms'], 0)
        self.assertEqual(client['status'], 'reporting')
        self.assertEqual(client['tick_age_ms'], 12)
        self.assertEqual(client['frame_age_ms'], 24)
        self.assertTrue(client['visible'])
        self.assertNotIn('user_agent', event)

    def test_strict_whitelist_rejects_malformed_telemetry(self):
        changes = [dict(client_id='../unsafe'), dict(client_id='x' * 65),
                   dict(client_id=''), dict(event='arbitrary'), dict(visible='true'),
                   dict(visible=1), dict(tick_age_ms=-1), dict(tick_age_ms=True),
                   dict(tick_age_ms='12'), dict(frame_age_ms=604800001),
                   dict(timer_gap_ms=-1), dict(errors=-1), dict(errors=True),
                   dict(errors=1.2), dict(secure_context=0),
                   dict(wake_lock_supported='yes'), dict(wake_lock_held=None),
                   dict(displayed_time='https://secret'), dict(expected_time='99:99'),
                   dict(user_agent='private'), dict(message='arbitrary error'),
                   dict(received_at=0)]
        for change in changes:
            with self.subTest(change=change):
                response = self.client.post('/api/display-health', json=telemetry(**change))
                self.assertEqual(response.status_code, 422)
        for raw in ['{broken', '[]', 'null', '{}', '{"tick_age_ms":NaN}',
                    json.dumps(telemetry(tick_age_ms=float('inf'))),
                    json.dumps(telemetry(frame_age_ms=float('nan')))]:
            with self.subTest(raw=raw):
                response = self.client.post('/api/display-health', content=raw)
                self.assertEqual(response.status_code, 422)
        self.assertEqual(self.client.get('/api/display-health').json()['events'], [])

    def test_accepts_frontend_bounds_nullable_signals_and_all_events(self):
        for event in ['boot', 'heartbeat', 'hidden', 'visible', 'freeze', 'resume',
                      'error', 'recovered', 'recovery-failed']:
            response = self.client.post('/api/display-health', json=telemetry(
                event=event, client_id='display-mabc-abcdefgh',
                tick_age_ms=None, frame_age_ms=604800000, timer_gap_ms=604800000,
                displayed_time=None, expected_time='1:09', errors=1000000))
            self.assertEqual(response.status_code, 200, response.text)

    def test_body_limit_precedes_json_parsing_even_without_content_length(self):
        for body in [b'!' * 4097, b' ' * 4097 + b'{}']:
            response = self.client.post('/api/display-health', content=body)
            self.assertEqual(response.status_code, 413)
        response = self.client.post('/api/display-health', content=iter([b'!' * 2000] * 3))
        self.assertEqual(response.status_code, 413)
        self.assertEqual(self.client.get('/api/display-health').json()['events'], [])

    def test_ring_and_client_limits_evict_least_recent_client(self):
        for index in range(130):
            self.store.record(telemetry(errors=index))
        data = self.store.status()
        self.assertEqual(len(data['events']), 120)
        self.assertEqual(data['events'][0]['errors'], 10)
        for client_id in ['clock-2', 'clock-3', 'clock-4', 'clock-1', 'clock-5']:
            self.store.record(telemetry(client_id=client_id))
        data = self.store.status()
        self.assertEqual(len(data['clients']), 4)
        self.assertEqual({c['client_id'] for c in data['clients']},
                         {'clock-1', 'clock-3', 'clock-4', 'clock-5'})
        self.assertNotIn('clock-2', {e['client_id'] for e in data['events']})
        self.assertLessEqual(len(data['events']), 120)

    def test_stale_heartbeat_is_unknown_not_confirmed_frozen(self):
        with patch.object(self.health.time, 'time', return_value=1700000000), \
             patch.object(self.health.time, 'monotonic', return_value=100):
            self.store.record(telemetry())
        with patch.object(self.health.time, 'time', return_value=1), \
             patch.object(self.health.time, 'monotonic', return_value=200):
            data = self.store.status()
        client = data['clients'][0]
        self.assertEqual(client['received_at'], 1700000000)
        self.assertEqual(client['last_seen_age_ms'], 100000)
        self.assertEqual(client['status'], 'unknown/background/suspended')
        self.assertIn('not confirmed frozen', data['stale_heartbeat_meaning'])
        self.assertEqual(client['tick_age_ms'], 12)
        self.assertIn('at receipt', data['signal_ages_meaning'])
        self.store.record(telemetry(visible=False))
        self.assertEqual(self.store.status()['clients'][0]['status'], 'background')

    def test_script_route_serves_only_static_script_without_caching(self):
        from fastapi import FastAPI
        static = Path(self.tmp.name) / 'static'
        static.mkdir()
        (static / 'display-health.js').write_text('// health test\n')
        application = FastAPI()
        application.include_router(self.health.create_display_health_router(static))
        client = TestClient(application)
        response = client.get('/display-health.js')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.text, '// health test\n')
        self.assertEqual(response.headers['cache-control'], 'no-store')
        self.assertIn('javascript', response.headers['content-type'])
        (static / 'display-health.js').unlink()
        self.assertEqual(client.get('/display-health.js').status_code, 404)

    def test_recovery_reason_is_a_small_optional_enum(self):
        for reason in [None, 'stale-tick', 'stale-digits', 'timer-gap', 'frame-gap']:
            response = self.client.post('/api/display-health', json=telemetry(
                event='recovered', recovery_reason=reason))
            self.assertEqual(response.status_code, 200, response.text)
        response = self.client.post('/api/display-health', json=telemetry(
            recovery_reason='https://private/error'))
        self.assertEqual(response.status_code, 422)
        self.assertNotIn('https://private', response.text)

    def test_persisted_log_is_private_and_rotates_one_previous(self):
        self.client.post('/api/display-health', json=telemetry())
        self.assertTrue(self.path.exists())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        saved = json.loads(self.path.read_text().strip())
        self.assertEqual(saved, self.store.status()['events'][0])
        # Cross the production threshold twice; only current plus one backup remain.
        for index in range(1500):
            self.store.record(telemetry(errors=index))
        backup = Path(str(self.path) + '.1')
        self.assertTrue(backup.exists())
        self.assertLessEqual(self.path.stat().st_size, 256 * 1024)
        self.assertLessEqual(backup.stat().st_size, 256 * 1024)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(set(p.name for p in self.path.parent.iterdir()),
                         {self.path.name, backup.name})
        for path in (self.path, backup):
            for line in path.read_text().splitlines():
                self.assertIn('received_at', json.loads(line))

    def test_logging_failure_cannot_break_post_or_status(self):
        self.path.parent.mkdir()
        self.path.mkdir()  # A directory cannot be appended as a log file.
        response = self.client.post('/api/display-health', json=telemetry())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(self.client.get('/api/display-health').json()['events']), 1)

    def test_log_symlinks_hardlinks_and_special_files_are_not_followed(self):
        self.path.parent.mkdir()
        target = Path(self.tmp.name) / 'secret'
        target.write_text('private secret sentinel')
        target.chmod(0o644)
        self.path.symlink_to(target)
        self.assertEqual(self.client.post('/api/display-health', json=telemetry()).status_code, 200)
        self.assertEqual(target.read_text(), 'private secret sentinel')
        self.path.unlink()
        os.link(target, self.path)
        self.client.post('/api/display-health', json=telemetry())
        self.assertEqual(target.read_text(), 'private secret sentinel')
        self.assertEqual(target.stat().st_mode & 0o777, 0o644)
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertEqual(self.client.post('/api/display-health', json=telemetry()).status_code, 200)

    def test_get_never_reads_or_exposes_untrusted_persisted_logs(self):
        self.path.parent.mkdir()
        self.path.write_text('not JSON: private secret sentinel\n')
        fresh = self.health.DisplayHealthStore(self.path)
        with patch.object(self.health, 'store', fresh):
            response = self.client.get('/api/display-health')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['events'], [])
        self.assertNotIn('private secret', response.text)
        self.assertEqual(self.path.read_text(), 'not JSON: private secret sentinel\n')

    def test_log_parent_symlink_is_not_followed(self):
        target = Path(self.tmp.name) / 'elsewhere'
        target.mkdir()
        self.path.parent.symlink_to(target, target_is_directory=True)
        self.assertEqual(self.client.post('/api/display-health', json=telemetry()).status_code, 200)
        self.assertEqual(list(target.iterdir()), [])

    def test_default_log_path_and_environment_override(self):
        self.assertEqual(self.health.DisplayHealthStore().path, self.path)
        with patch.dict(os.environ, {}, clear=True), \
             patch.object(self.health.Path, 'home', return_value=Path(self.tmp.name)):
            self.assertEqual(self.health.DisplayHealthStore().path,
                             Path(self.tmp.name) / '.config/room-clock/display-health.jsonl')

    def test_existing_log_permissions_are_tightened_before_append(self):
        self.path.parent.mkdir(mode=0o755)
        self.path.write_text('')
        self.path.chmod(0o644)
        self.client.post('/api/display-health', json=telemetry())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)

    def test_concurrent_records_keep_bounded_snapshot_and_intact_json_lines(self):
        def record(index):
            self.store.record(telemetry(client_id='clock-' + str(index % 8), errors=index))
            snapshot = self.store.status()
            self.assertLessEqual(len(snapshot['clients']), 4)
            self.assertLessEqual(len(snapshot['events']), 120)
        with ThreadPoolExecutor(max_workers=8) as executor:
            list(executor.map(record, range(160)))
        records = [json.loads(line) for line in self.path.read_text().splitlines()]
        self.assertEqual(len(records), 160)
        self.assertEqual({record['errors'] for record in records}, set(range(160)))
        snapshot = self.store.status()
        snapshot['events'][0]['client_id'] = 'mutated-outside-lock'
        self.assertNotIn('mutated-outside-lock',
                         {event['client_id'] for event in self.store.status()['events']})

    def test_exact_body_limit_is_accepted_and_oversize_never_calls_parser(self):
        body = json.dumps(telemetry()).encode()
        response = self.client.post('/api/display-health', content=body + b' ' * (4096 - len(body)))
        self.assertEqual(response.status_code, 200)
        with patch.object(self.health.Telemetry, 'model_validate_json') as parse:
            response = self.client.post('/api/display-health', content=b'x' * 4097)
        self.assertEqual(response.status_code, 413)
        parse.assert_not_called()


if __name__ == '__main__':
    unittest.main()
