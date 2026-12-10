"""Offline synthetic regression fixtures, never historical evidence."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[1] / 'tools'
sys.path.insert(0, str(TOOLS))
from beetle_croft_relevance import relevant
from beetle_mirror_router import compact
from beetle_producer_routing_gate import evaluate
from beetle_shard_store import migrate
from universal_beetle import Budget, State, record_candidate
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
