import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests
import universal_beetle as beetle
import beetle_heritage_scout as heritage
import beetle_chronosync as sync
from beetle_shard_store import iter_lines, append
from beetle_partial_checkpoint import snapshot, salvage
from beetle_director_overlay import make_lane

ROOT = Path(__file__).resolve().parents[1]


class CausalChronoSync(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with requests.Session() as sess:
            cls.source = heritage.read_catalog(sess, beetle.Budget(max_requests=1))
        ideas, digest, lines = cls.source
        cls.items = [heritage.catalogue_item(x, digest, lines) for x in ideas]
        cls.config = json.loads((ROOT / "data/beetle/directions.json").read_text())
        cls.lane = make_lane(next(x for x in cls.config["directions"] if x["id"] == heritage.LANE), "FORWARD", {}, 88)

    def cycle(self, root):
        cfg = dict(self.config, directions=[self.lane],
                   global_budget={"max_requests_per_run": 1, "max_new_candidates_per_run": 8})
        with patch.object(heritage, "read_catalog", return_value=self.source):
            return beetle.run_scout(cfg, beetle.State(root), None)

    def test_real_priority_batches_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            counts, sequences, seals = [], [], []
            for run in range(5):
                baseline = snapshot(root)
                counts.append(self.cycle(root)["new_candidates"])
                salvage(root, baseline, str(run + 1))
                entries, sealed, batches, last = sync.inspect(beetle.State(root), self.items)
                sequences.append(sealed)
                seals.append(last)
            self.assertEqual(counts, [8, 8, 8, 6, 0])
            self.assertEqual(sequences, [8, 16, 24, 30, 30])
            self.assertEqual(batches, 4)
            self.assertEqual(seals[-1], seals[-2])
            self.assertEqual([e["priority"] for e in entries], sorted(e["priority"] for e in entries))
            print("CHRONOSYNC_R31B_REAL=" + json.dumps({"counts": counts, "sequences": sequences,
                "batches": batches, "duplicate_seals": 0, "head": entries[-1]["entry_sha256"],
                "last_batch_receipt": last, "catalogue_sha256": self.source[1],
                "legacy_history_rewritten": False, "delivery_verified": False}, sort_keys=True))

    def test_legacy_adoption_preserves_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = beetle.State(root)
            budget = beetle.Budget(max_new_items=8)
            for item in self.items[:8]:
                self.assertTrue(beetle.record_candidate(state, budget, self.lane, item))
            state.save()
            before = list(iter_lines(root, "candidates"))
            self.assertEqual(self.cycle(root)["new_candidates"], 8)
            self.assertEqual(list(iter_lines(root, "candidates"))[:8], before)
            self.assertEqual(sync.inspect(beetle.State(root), self.items)[1], 16)

    def test_duplicate_conflict_stops_original_scout(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.cycle(root)
            row = json.loads(next(iter_lines(root, "candidates")))
            append(root, "candidates", row)
            with self.assertRaisesRegex(sync.ChronoConflict, "DUPLICATE"):
                self.cycle(root)

    def test_forged_batch_rejected_even_with_valid_outer_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.cycle(root)
            state = beetle.State(root)
            state.receipt(sync.EVENT, {"end_sequence": 9})
            with self.assertRaisesRegex(sync.ChronoConflict, "BATCH_RANGE"):
                self.cycle(root)

    def test_tampered_source_content_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = beetle.State(root)
            item = dict(self.items[0], summary="tampered historical proposal")
            self.assertTrue(beetle.record_candidate(state, beetle.Budget(), self.lane, item))
            state.save()
            with self.assertRaisesRegex(sync.ChronoConflict, "CONTENT_CONFLICT"):
                self.cycle(root)
