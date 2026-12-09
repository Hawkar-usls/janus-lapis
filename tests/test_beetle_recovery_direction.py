import json
from pathlib import Path
import unittest

from tools.beetle_director_overlay import make_lane

ROOT=Path(__file__).resolve().parents[1]

class RecoveryDirectionTests(unittest.TestCase):
    def test_recovery_direction_has_no_new_budget_or_authority(self):
        c=json.loads((ROOT/"data/beetle/directions.json").read_text())
        rows=[x for x in c["directions"] if x["id"]=="software_recovery_utility"]
        self.assertEqual(len(rows),1)
        r=rows[0]
        self.assertIs(r["enabled"],True)
        self.assertEqual(r["priority"],85)
        self.assertEqual(r["mirror_lenses"],["FORWARD","REVERSE","COUNTEREVIDENCE","CONTROL"])
        self.assertEqual(set(r["target_repositories"]),{"Hawkar-usls/Janus-Demiurge","Hawkar-usls/janus-meta-registry","Hawkar-usls/Simptomat"})
        self.assertEqual(c["global_budget"],{"max_requests_per_run":28,"max_new_candidates_per_run":48,"max_metadata_bytes_per_run":5000000})
        self.assertEqual({s["kind"] for s in r["sources"]},{"arxiv","github","zenodo"})
        for s in r["sources"]:
            self.assertIs(s["enabled"],True)
            self.assertLessEqual(s["max_results"],8)
        for lens in r["mirror_lenses"]:
            lane=make_lane(r,lens,{"weight":1,"terms":["counterexample","benchmark"]},85)
            self.assertEqual(lane["id"],r["id"]+"::"+lens)
            self.assertEqual(lane["target_repositories"],r["target_repositories"])
        self.assertFalse(any(t.get("direction_id")==r["id"] for t in c["grazer_tasks"] if isinstance(t,dict)))

if __name__=="__main__":
    unittest.main()
