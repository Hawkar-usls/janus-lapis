"""Bounded R2.2 foraging: derive search requests from actual prior R2.1 receipts.
Native Universal Beetle scouts; no global queue mutation or source-to-gradient shortcut.
"""
import hashlib,json,os,pathlib,subprocess,sys
from universal_beetle import State,run_scout
from beetle_shard_store import iter_lines
P=pathlib.Path
ROOT=P("foraging-evidence")
def sha(b):return hashlib.sha256(b).hexdigest()
def dump(p,x):p.write_text(json.dumps(x,sort_keys=True,indent=2,ensure_ascii=False,allow_nan=False)+"\n")
SOURCES=[("Janus-AGAPE",48413316747,"AGAPE"),("Simptomat",48413332492,"SIMPTOMAT")]
TEMPLATES={
"missing_temporal":{"keywords":["missing modality","temporal reasoning","partial observation","multimodal learning"],"query":'("missing modality" OR "partial observation") AND ("temporal" OR "multimodal")'},
"missing_value":{"keywords":["selective knowledge transfer","active feature acquisition","value of information","missing modality"],"query":'("active feature acquisition" OR "value of information") AND ("learning" OR "prediction")'}}
def main():
    ROOT.mkdir(exist_ok=True)
    requests=[]
    for name,run,role in SOURCES:
        p=ROOT/f"parent-{role}"
        subprocess.run(["gh","run","download",str(run),"--repo",f"Hawkar-usls/{name}","--name","tether-r21-evidence","--dir",str(p)],check=True,timeout=90)
        f=p/"r21-evidence/result.json";raw=f.read_bytes();d=json.loads(raw)
        assert d["repo"]==f"Hawkar-usls/{name}" and str(d["run_id"])==str(run) and d["qualified"] is True
        for group in TEMPLATES:
            rows=[x["metrics"] for x in d["results"]]
            missing=sum(z["never"]["groups"][group]["n"]-z["never"]["groups"][group]["correct"] for z in rows)
            query=sum(z["learned"]["groups"][group]["queries"] for z in rows)
            if missing==0:continue
            requests.append({"organ":role,"target_repository":f"Hawkar-usls/{name}","gap":group,"misses":missing,"queries":query,"parent_run":run,"parent_receipt_sha256":sha(raw),"priority":missing+query*.04})
    requests.sort(key=lambda q:(-q["priority"],q["organ"],q["gap"]))
    dump(ROOT/"requests.json",requests)
    # Four directions share two queries. Per-gap search only once; exact
    # destination list comes from the measured demand, not source text.
    directions=[]
    for gap in dict.fromkeys(q["gap"] for q in requests):
        t=TEMPLATES[gap]
        targets=sorted({q["target_repository"] for q in requests if q["gap"]==gap})
        # Two explicitly different search lenses; no global schedule/queue edits.
        for lens,query in (("FORWARD",t["query"]),("COUNTEREVIDENCE",t["query"]+' AND ("limitations" OR "benchmark" OR "failure")')):
            directions.append({"id":f"r22_{gap}_{lens}","title":gap+" "+lens,"enabled":True,"priority":80,"min_score":1,"keywords":t["keywords"],"priority_keywords":t["keywords"][:2],"target_repositories":targets,"mirror_lens":lens,"sources":[{"kind":"arxiv","enabled":True,"query":query,"max_results":8}]})
    config={"schema":"janus.universal_beetle.directions.v1","global_budget":{"max_requests_per_run":4,"max_new_candidates_per_run":24,"max_metadata_bytes_per_run":2000000},"directions":directions}
    dump(ROOT/"effective_directions.json",config)
    state=State(ROOT/"native-state")
    summary=run_scout(config,state,None)
    candidates=[json.loads(x) for x in iter_lines(state.root,"candidates") if x.strip()]
    dump(ROOT/"discoveries.json",candidates)
    # Source metadata only. No claim validation, no automatic labels.
    report={"schema":"janus.agape.simptomat.foraging.r22.v1","run_id":os.getenv("GITHUB_RUN_ID"),"requests":requests,"scout":summary,"candidate_count":len(candidates),"candidate_sha256":sha((ROOT/"discoveries.json").read_bytes()),"source_status":"DISCOVERY_ONLY_UNVERIFIED","training_admitted":0,"paid_resources_requested":False,"global_queue_changed":False,"GS_delta_awarded":0}
    dump(ROOT/"result.json",report);print(json.dumps(report,indent=2),flush=True)
if __name__=="__main__":main()
