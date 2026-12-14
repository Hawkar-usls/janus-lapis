"""Offline synthetic regression fixtures, never historical evidence."""
import hashlib
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
from beetle_croft_relevance import relevant
from beetle_mirror_router import compact
from beetle_producer_routing_gate import evaluate
from beetle_shard_store import append as append_ledger, migrate
from universal_beetle import Budget, State, record_candidate
import beetle_mirror_router as router
from beetle_director_overlay import make_lane
import beetle_director_overlay as overlay
from beetle_context_projector import score
from datetime import datetime, timezone

CROFT = 'croft_bubastis_house_of_secrets'
REPO = 'example/receiver'


class PendingRouting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.base = {'directions': [{'id': CROFT, 'enabled': True,
            'mirror_lenses': ['FORWARD', 'REVERSE', 'COUNTEREVIDENCE', 'CONTROL'],
            'target_repositories': [REPO]}]}
        self.effective = {'directions': []}
        self.write_configs()

    def write_configs(self):
        (self.root / 'base.json').write_text(json.dumps(self.base))
        (self.root / 'effective.json').write_text(json.dumps(self.effective))

    def row(self, n, lens='FORWARD', title='Bubastis temple', score=1):
        return {'context_id': f'context-{n}', 'candidate_id': f'candidate-{n}',
                'direction_id': f'{CROFT}::{lens}', 'base_direction_id': CROFT,
                'mirror_lens': lens, 'title': title, 'context_score': score}

    def rows(self, rows):
        (self.root / 'contexts.jsonl').write_text(''.join(json.dumps(x) + '\n' for x in rows))

    def route(self, limit=1200, cap=48):
        result = subprocess.run([sys.executable, str(TOOLS / 'beetle_mirror_router.py'),
            '--state-dir', str(self.root), '--effective-config', str(self.root / 'effective.json'),
            '--base-config', str(self.root / 'base.json'), '--max-contexts', str(limit),
            '--max-items-per-repo', str(cap)], capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def invoke_router(self, limit=1200, cap=48):
        argv = ['router', '--state-dir', str(self.root), '--effective-config',
                str(self.root / 'effective.json'), '--base-config', str(self.root / 'base.json'),
                '--max-contexts', str(limit), '--max-items-per-repo', str(cap)]
        with patch('sys.argv', argv), contextlib.redirect_stdout(io.StringIO()):
            return router.main()

    def seen(self):
        return json.loads((self.root / 'route_seen.json').read_text())

    def test_hold_rotation_old_tail_noise_and_replay(self):
        # A failed ACK preflight skips the producer entirely; no cursor is consumed.
        hold = evaluate(None, now=datetime.now(timezone.utc), run_id='1')
        self.assertFalse(hold['routing_allowed'])
        self.rows([self.row(i, lens=lens) for i, lens in enumerate(
            ('FORWARD', 'REVERSE', 'COUNTEREVIDENCE', 'CONTROL'))] +
            [dict(self.row(f'noise-{i}'), direction_id='unrelated::CONTROL') for i in range(1205)])
        self.assertFalse((self.root / 'route_cursor.json').exists())
        out = self.route(limit=6, cap=2)
        self.assertEqual(out['total_newly_selected_contexts'], 2)
        self.route(limit=6, cap=2)
        self.assertEqual(len(self.seen()), 4)
        self.assertEqual({v['direction_id'].split('::')[1] for v in self.seen().values()},
                         {'FORWARD', 'REVERSE', 'COUNTEREVIDENCE', 'CONTROL'})
        queue = self.root / 'mirrors' / 'example__receiver' / 'delivery.json'
        data = json.loads(queue.read_text())
        for entry in data['entries']:
            packet = queue.parent / 'batches' / (entry['batch_id'] + '.json')
            self.assertEqual(hashlib.sha256(packet.read_bytes()).hexdigest(), entry['sha256'])
        before = len(self.seen())
        for _ in range(205):
            self.route(limit=6, cap=2)
        self.assertEqual(len(self.seen()), before)
        self.assertEqual(json.loads(queue.read_text()), data)

    def test_revocation_target_changes_and_current_lane_restriction(self):
        self.rows([self.row(1)])
        self.base['directions'][0]['enabled'] = False
        self.write_configs()
        self.assertEqual(self.route()['total_snapshot_items'], 0)
        self.base['directions'][0]['enabled'] = True
        self.base['directions'][0]['target_repositories'] = ['example/new']
        self.effective['directions'] = [{'id': CROFT + '::FORWARD', 'enabled': True,
                                         'target_repositories': [REPO]}]
        self.write_configs()
        for _ in range(3): self.assertEqual(self.route()['total_snapshot_items'], 0)
        self.effective['directions'] = []
        self.write_configs()
        for _ in range(3): self.route()
        self.assertIn('context-1|example/new', self.seen())
        self.assertNotIn('context-1|' + REPO, self.seen())

    def test_base_level_restriction_and_removed_lane_are_fail_closed(self):
        did = CROFT + '::FORWARD'
        self.rows([self.row(1)])
        self.effective['directions'] = [{'id': CROFT, 'enabled': True,
            'target_repositories': ['example/new']},
            {'id': did, 'enabled': True, 'target_repositories': [REPO]}]
        self.write_configs()
        self.assertEqual(router.route_map(self.effective, self.base)[did], [])
        self.base['directions'] = []
        self.write_configs()
        with self.assertRaisesRegex(ValueError, 'base directions'):
            router.route_map(self.effective, self.base)
        # A stale effective lane cannot turn a deleted base direction into ad-hoc.
        self.base = {'directions': [{'id': 'other', 'enabled': True,
                                    'target_repositories': [REPO]}]}
        self.write_configs()
        self.assertEqual(router.route_map(self.effective, self.base), {'other': [REPO], 'other::FORWARD': [REPO]})
        self.effective['directions'] = [{'id': CROFT, 'enabled': False,
                                         'target_repositories': [REPO]}]
        self.base = {'directions': [{'id': CROFT, 'enabled': True,
            'target_repositories': [REPO], 'mirror_lenses': ['FORWARD']}]}
        self.assertEqual(router.route_map(self.effective, self.base), {})

    def test_allowlisted_ad_hoc_metadata_only(self):
        old = {'directions': [{'id': 'old-live-query', 'enabled': True,
                              'target_repositories': [REPO]}]}
        self.assertNotIn('old-live-query::FORWARD', router.route_map(old, self.base))
        self.assertNotIn('old-live-query', router.route_map(old, self.base))
        current = {'directions': [{'id': 'new-query::FORWARD', 'enabled': True,
                                  'base_direction_id': 'new-query',
                                  'target_repositories': [REPO]}],
                   'effective_meta': {'ad_hoc_direction_ids': ['new-query'],
                                      'allowed_target_repositories': [REPO]}}
        self.assertEqual(router.route_map(current, self.base)['new-query::FORWARD'], [REPO])
        current['effective_meta']['allowed_target_repositories'] = []
        self.assertEqual(router.route_map(current, self.base)['new-query::FORWARD'], [])

    def test_missing_or_malformed_base_fails_closed(self):
        self.rows([self.row(1)])
        with patch('sys.argv', ['router', '--state-dir', str(self.root),
             '--effective-config', str(self.root / 'effective.json')]), self.assertRaises(SystemExit):
            router.main()
        (self.root / 'base.json').write_text('{')
        with self.assertRaises(subprocess.CalledProcessError):
            self.route()

    def test_mixed_window_queues_only_new_context_and_no_repeat_sequence(self):
        self.rows([self.row('old')])
        self.route()
        queue = self.root / 'mirrors' / 'example__receiver' / 'delivery.json'
        original = json.loads(queue.read_text())
        with (self.root / 'contexts.jsonl').open('a') as f:
            f.write(json.dumps(self.row('fresh')) + '\n')
        self.route()
        after = json.loads(queue.read_text())
        self.assertEqual(after['next_sequence'], original['next_sequence'] + 1)
        packet = json.loads((queue.parent / 'batches' /
                             (after['entries'][-1]['batch_id'] + '.json')).read_text())
        self.assertEqual([x['context_id'] for x in packet['items']], ['context-fresh'])
        for _ in range(5): self.route()
        self.assertEqual(json.loads(queue.read_text()), after)

    def test_crash_after_queue_commit_reconciles_without_duplicate(self):
        self.rows([self.row(1)])
        real_atomic = router.atomic
        def fail_seen(path, value):
            if path.name == 'route_seen.json':
                raise OSError('simulated crash after queue commit')
            real_atomic(path, value)
        with patch.object(router, 'atomic', side_effect=fail_seen):
            with self.assertRaisesRegex(OSError, 'simulated crash'):
                self.invoke_router()
        queue = self.root / 'mirrors' / 'example__receiver' / 'delivery.json'
        committed = json.loads(queue.read_text())
        self.assertFalse((self.root / 'route_seen.json').exists())
        self.route()
        replayed = json.loads(queue.read_text())
        self.assertEqual(replayed, committed)
        self.assertEqual(len(self.seen()), 1)

    def test_partial_multifragment_queue_retry_is_idempotent(self):
        self.rows([self.row(i) for i in range(12)])
        real_snapshot = router.queue_snapshot
        def small_fragments(*args, **kwargs):
            return real_snapshot(*args, **kwargs, max_bytes=3000)
        real_batch = router.queue_batch
        calls = 0
        def fail_second(directory, repo, payload, created_at):
            nonlocal calls
            calls += 1
            if calls == 2: raise OSError('simulated second-fragment interruption')
            return real_batch(directory, repo, payload, created_at)
        with patch.object(router, 'queue_snapshot', side_effect=small_fragments), \
             patch.object(router, 'queue_batch', side_effect=fail_second):
            with self.assertRaisesRegex(OSError, 'second-fragment'):
                self.invoke_router(cap=12)
        queue = self.root / 'mirrors' / 'example__receiver' / 'delivery.json'
        first = json.loads(queue.read_text())
        self.assertEqual(len(first['entries']), 1)
        with patch.object(router, 'queue_snapshot', side_effect=small_fragments):
            self.invoke_router(cap=12)
        complete = json.loads(queue.read_text())
        self.assertGreater(len(complete['entries']), 1)
        for entry in complete['entries']:
            packet = queue.parent / 'batches' / (entry['batch_id'] + '.json')
            self.assertEqual(hashlib.sha256(packet.read_bytes()).hexdigest(), entry['sha256'])
        self.assertEqual(len(self.seen()), 12)

    def test_partial_tail_and_malformed_complete_line_are_bounded(self):
        self.rows([self.row('one'), self.row('two')])
        with (self.root / 'contexts.jsonl').open('a') as f:
            f.write('{malformed}\n{"context_id":"partial"')
        self.route(limit=1)
        self.assertEqual(len(self.seen()), 1)
        cursor = json.loads((self.root / 'route_cursor.json').read_text())
        self.assertLess(cursor['offset'], cursor['end_offset'])
        with (self.root / 'contexts.jsonl').open('a') as f:
            f.write('}\n')
        for _ in range(4): self.route(limit=1)
        self.assertIn('context-two|' + REPO, self.seen())

    def test_shard_boundary_and_append_cursor_recovery(self):
        source = [dict(self.row(i), title='Bubastis ' + str(i) + 'x' * 180) for i in range(12)]
        self.rows(source)
        migrate(self.root, 'contexts', limit=1024)
        parts = sorted((self.root / 'contexts.parts').glob('part-*.jsonl'))
        self.assertGreater(len(parts), 1)
        self.route(limit=2, cap=2)
        append_ledger(self.root, 'contexts', self.row('late'), limit=1024)
        for _ in range(20):
            self.route(limit=2, cap=2)
            if 'context-late|' + REPO in self.seen(): break
        self.assertEqual(len(self.seen()), 13)

    def test_fresh_tail_has_bounded_wait_behind_old_backlog(self):
        self.rows([self.row(i) for i in range(40)])
        self.route(limit=10, cap=5)
        with (self.root / 'contexts.jsonl').open('a') as f:
            f.write(json.dumps(self.row('fresh-tail')) + '\n')
        scans = 1
        while scans <= 14 and 'context-fresh-tail|' + REPO not in self.seen():
            self.route(limit=10, cap=5)
            scans += 1
        self.assertLessEqual(scans, 14)
        self.assertIn('context-fresh-tail|' + REPO, self.seen())

    def test_actual_croft_config_and_scheduler_lane_generation(self):
        source = json.loads((TOOLS.parent / 'data/beetle/directions.json').read_text())
        base = next(d for d in source['directions'] if d['id'] == CROFT)
        self.assertTrue(base['enabled'])
        self.assertEqual(base['target_repositories'], [
            'Hawkar-usls/janus-meta-registry', 'Hawkar-usls/Janus_Genesis',
            'Hawkar-usls/Demi_Head', 'Hawkar-usls/Janus-Demiurge'])
        lane = make_lane(base, 'CONTROL', {'terms': ['independent validation']}, 90)
        self.assertEqual(lane['base_direction_id'], CROFT)
        self.assertTrue({'Bubastis', 'Tell Basta', 'House of Life', 'Bastet'}.issubset(
            set(base['priority_keywords'])))
        self.assertTrue(score(lane, {'title': 'Independent validation', 'summary': ''})[0] > 0)
        # Directional lens keywords do not bypass the separate CROFT relevance gate.
        self.assertFalse(relevant(lane, {'title': 'Independent validation benchmark'}))

    def test_effective_config_generator_marks_only_allowlisted_ad_hoc(self):
        config = {'directions': [dict(self.base['directions'][0], keywords=['Bubastis'],
            priority_keywords=['Bubastis'], min_score=1, sources=[])]}
        base_path = self.root / 'base.json'
        base_path.write_text(json.dumps(config))
        static = {'allowed_target_repositories': [REPO],
            'scheduling': {'max_primary_directions_per_hour': 10, 'max_mirror_lanes_per_hour': 16},
            'mirror_lenses': {x: {'weight': 1, 'terms': []} for x in
                              ('FORWARD', 'REVERSE', 'COUNTEREVIDENCE', 'CONTROL')}}
        live = {'ad_hoc_directions': [{'id': 'fresh-query', 'keywords': ['Bubastis'],
                                       'target_repositories': [REPO]}]}
        out = self.root / 'effective-generated.json'
        argv = ['overlay', '--base', str(base_path), '--static-url', 'static',
                '--live-url', 'live', '--state-dir', str(self.root / 'scheduler'),
                '--max-primary', '10', '--max-lanes', '16', '--out', str(out)]
        with patch('sys.argv', argv), patch.object(overlay, 'load_remote',
                side_effect=lambda url: static if url == 'static' else live), \
                contextlib.redirect_stdout(io.StringIO()):
            overlay.main()
        generated = json.loads(out.read_text())
        self.assertIn('fresh-query', generated['effective_meta']['ad_hoc_direction_ids'])
        self.assertEqual(generated['effective_meta']['allowed_target_repositories'], [REPO])
        routes = router.route_map(generated, config)
        self.assertEqual(routes['fresh-query::FORWARD'], [REPO])
        self.assertEqual(routes[CROFT + '::FORWARD'], [REPO])

    def test_primary_fairness_direction_gets_a_lane_and_four_lenses_remain(self):
        ranked = []
        for did, priority in (('high', 100), ('fair', 42)):
            for index, lens in enumerate(('FORWARD', 'REVERSE', 'COUNTEREVIDENCE', 'CONTROL')):
                direction = {'id': did}
                ranked.append((priority, 999, f'{did}::{lens}', direction, lens, {}, priority))
        ranked.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        selected = overlay.choose_lanes(ranked, 8, 'fair')
        self.assertIn('fair', {x[3]['id'] for x in selected})
        self.assertEqual({x[4] for x in selected}, {'FORWARD', 'REVERSE', 'COUNTEREVIDENCE', 'CONTROL'})
        narrow = overlay.choose_lanes(ranked, 4, 'fair')
        self.assertIn('fair', {x[3]['id'] for x in narrow})
        self.assertEqual({x[4] for x in narrow}, {'FORWARD', 'REVERSE', 'COUNTEREVIDENCE', 'CONTROL'})

    def test_unsent_beats_sent_across_lenses(self):
        items = [{'context_id': 'sent', 'mirror_lens': 'FORWARD', 'score': 999},
                 {'context_id': 'new', 'mirror_lens': 'CONTROL', 'score': 1}]
        self.assertEqual(compact(items, 1, {'sent|' + REPO: {}}, REPO)[0]['context_id'], 'new')

    def test_croft_relevance_applies_to_legacy_contexts(self):
        self.assertFalse(relevant({'id': CROFT}, {'title': 'House of Life recovery control'}))
        self.assertTrue(relevant({'id': CROFT}, {'title': 'Egyptian House of Life negative control'}))
        self.rows([self.row(1, title='independent validation benchmark'),
                   self.row(2, title='Bubastis archaeological excavation')])
        self.route()
        self.assertNotIn('context-1|' + REPO, self.seen())
        self.assertIn('context-2|' + REPO, self.seen())

    def test_appends_do_not_prevent_revisiting_changed_targets(self):
        self.rows([self.row(i) for i in range(4)])
        self.route(limit=1)
        self.base['directions'][0]['target_repositories'] = ['example/new']
        self.write_configs()
        for i in range(8):
            with (self.root / 'contexts.jsonl').open('a') as f:
                f.write(json.dumps(self.row('appended-' + str(i))) + '\n')
            self.route(limit=1)
        self.assertIn('context-0|example/new', self.seen())

    def test_cursor_survives_legacy_migration(self):
        self.rows([self.row(i) for i in range(3)])
        self.route(limit=1)
        migrate(self.root, 'contexts', limit=1024)
        for _ in range(5): self.route(limit=1)
        self.assertEqual(len(self.seen()), 3)

    def test_projector_rejects_mirror_noise(self):
        candidate = {'candidate_id': 'synthetic', 'title': 'Independent validation benchmark',
                     'summary': 'Unrelated control experiment', 'tags': []}
        (self.root / 'candidates.jsonl').write_text(json.dumps(candidate) + '\n')
        self.effective['directions'] = [{'id': CROFT + '::CONTROL',
            'base_direction_id': CROFT, 'mirror_lens': 'CONTROL',
            'keywords': ['control'], 'target_repositories': [REPO]}]
        self.write_configs()
        result = subprocess.run([sys.executable, str(TOOLS / 'beetle_context_projector.py'),
            '--state-dir', str(self.root), '--effective-config', str(self.root / 'effective.json')],
            capture_output=True, text=True, check=True)
        self.assertEqual(json.loads(result.stdout)['new_contexts'], 0)

    def test_native_candidate_requires_croft_relevance(self):
        state = State(self.root)
        budget = Budget(max_new_items=4)
        lane = {'id': CROFT + '::CONTROL', 'base_direction_id': CROFT,
                'keywords': ['control'], 'min_score': 1}
        noise = {'source': 'zenodo', 'url': 'https://example.test/noise',
                 'title': 'Independent validation control', 'summary': '', 'tags': []}
        self.assertFalse(record_candidate(state, budget, lane, noise))
        relevant_item = dict(noise, url='https://example.test/related',
                             title='Bubastis archaeological control')
        self.assertTrue(record_candidate(state, budget, lane, relevant_item))


if __name__ == '__main__':
    unittest.main()
