import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import requests
import universal_beetle as beetle
import beetle_heritage_scout as heritage
import beetle_context_projector as projector
from beetle_shard_store import iter_lines
from beetle_director_overlay import make_lane

ROOT = Path(__file__).resolve().parents[1]


class HeritageR31(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Actual immutable Meta Registry source: not a fabricated catalogue.
        with requests.Session() as session:
            budget = beetle.Budget(max_requests=1, max_metadata_bytes=heritage.MAX_BYTES)
            cls.ideas, cls.digest, cls.lines = heritage.read_catalog(session, budget)
        assert budget.requests == 1 and 0 < budget.metadata_bytes < heritage.MAX_BYTES
        cls.config = json.loads((ROOT / "data/beetle/directions.json").read_text())
        cls.base = next(x for x in cls.config["directions"] if x["id"] == heritage.LANE)

    def test_real_catalog_and_original_ledger_replay(self):
        self.assertEqual(len(self.ideas), 30)
        self.assertEqual(set(self.lines), {r["id"] for r in self.ideas})
        self.assertEqual(len(self.digest), 64)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lanes = [make_lane(self.base, x, {}, 88) for x in ("FORWARD", "REVERSE", "COUNTEREVIDENCE", "CONTROL")]
            cfg = dict(self.config, directions=lanes)
            cfg["global_budget"] = {"max_requests_per_run": 1, "max_new_candidates_per_run": 8,
                                    "max_metadata_bytes_per_run": heritage.MAX_BYTES}
            expected = [8, 8, 8, 6, 0]
            for want in expected:
                # Real run_scout, new State object, real persisted original ledgers.
                # Reuse already verified source bytes only for subsequent replay.
                with patch.object(heritage, "read_catalog", return_value=(self.ideas, self.digest, self.lines)):
                    out = beetle.run_scout(cfg, beetle.State(root), None)
                self.assertEqual(out["new_candidates"], want)
                self.assertEqual(out["errors"], [])
            rows = [json.loads(s) for s in iter_lines(root, "candidates")]
            self.assertEqual(len(rows), 30)
            self.assertEqual(len({r["candidate_id"] for r in rows}), 30)
            self.assertTrue(all(r["historical_only"] and r["epistemic_status"] ==
                "DISCOVERY_CANDIDATE__NOT_VERIFIED__NO_PROOF_AUTHORITY" for r in rows))
            self.assertTrue(all(r["heritage_catalog_sha256"] == self.digest for r in rows))
            # Actual projector, with unrelated lane deliberately matching the keywords.
            other = dict(lanes[0], id="unrelated::FORWARD", base_direction_id="unrelated")
            cfg["directions"] = lanes + [other]
            path = root / "cfg.json"
            path.write_text(json.dumps(cfg))
            with patch("sys.argv", ["projector", "--state-dir", str(root), "--effective-config", str(path)]), contextlib.redirect_stdout(io.StringIO()):
                projector.main()
                projector.main()
            contexts = [json.loads(s) for s in iter_lines(root, "contexts")]
            self.assertEqual(len(contexts), 120)
            self.assertEqual(len({r["context_id"] for r in contexts}), 120)
            self.assertTrue(all(r["base_direction_id"] == heritage.LANE and r["historical_only"] for r in contexts))
            self.assertTrue(all("HISTORICAL_PROPOSAL_NE_EMPIRICAL_EVIDENCE" in r["firewall"] for r in contexts))
            print("HERITAGE_R31_REAL_CATALOG=" + json.dumps({
                "catalog_commit": heritage.COMMIT, "catalog_blob": heritage.BLOB,
                "catalog_sha256": self.digest, "ideas": 30, "candidate_counts": expected,
                "unique_candidates": len(rows), "contexts": len(contexts),
                "production_state_written": False, "weights_changed": False,
                "proof_authority_delta": 0, "paid_calls": 0}, sort_keys=True))

    def test_wrong_blob_and_bounded_response(self):
        class Response:
            status_code = 200
            headers = {}
            raw = io.BytesIO(b"not the pinned catalogue")
            def __enter__(self): return self
            def __exit__(self, *args): pass
        class Session:
            def get(self, *args, **kwargs): return Response()
        budget = beetle.Budget(max_requests=1, max_metadata_bytes=128000)
        with self.assertRaisesRegex(ValueError, "HERITAGE_BLOB_MISMATCH"):
            heritage.read_catalog(Session(), budget)
        self.assertEqual(budget.requests, 1)
        Response.raw = io.BytesIO(b"x" * 100)
        budget = beetle.Budget(max_requests=1, max_metadata_bytes=10)
        with self.assertRaisesRegex(ValueError, "HERITAGE_BYTE_LIMIT"):
            heritage.read_catalog(Session(), budget)
        self.assertEqual(budget.metadata_bytes, 10)

    def test_real_source_scout_once_for_all_mirrors(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = beetle.State(Path(tmp))
            budget = beetle.Budget(max_requests=2, max_metadata_bytes=heritage.MAX_BYTES, max_new_items=8)
            with requests.Session() as session:
                for lens in ("FORWARD", "REVERSE", "COUNTEREVIDENCE", "CONTROL"):
                    beetle.scout_heritage(session, state, budget, make_lane(self.base, lens, {}, 88), {})
            self.assertEqual(budget.requests, 1)
            self.assertEqual(budget.new_items, 8)
            self.assertEqual(len(state.seen), 8)
