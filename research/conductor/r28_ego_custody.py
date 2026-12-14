"""Independent runner, same owner: recompute claims and invoke original EGO and AUTODIDACT journal."""
import hashlib,json,os,sys,subprocess,math
from pathlib import Path
root=Path(os.environ["GITHUB_WORKSPACE"])
sys.path.insert(0,str(root/"autodidact/tools"))
sys.path.insert(0,str(root/"ego/research/ego"))
import janus_autodidact_method_memory as memory
import critic
import incorruptible
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def read(p):return memory.strict(p.read_bytes())
def run(mode):
    path=root/"source-exam/exam.json"
    training=root/"source-train/training.json"
    e=read(path);t=read(training)
    expected={"b":("48367822088","ac938dfb905f7122dab62e5ca08829f48e74a03e","G5-LAPIS","G5",24,56),"c":("48372936881","b3d099c3176957782116c7e880516704412572f1","G5C","G5C",24,92)}[mode]
    source,head,metric,candidate,n,protected=expected
    assert e["run_id"]==t["run_id"]==source and e["source_commit"]==t["source_commit"]==head
    assert e["parent_sha256"]==t["parent_sha256"]=="b9241064a6b0622df82c1402b256deee2a56cc87658f7e5cd3d02b2d6b6b4f1e"
    weights=root/"source-train"/("G5-LAPIS" if mode=="b" else "G5C-LAPIS")/"adapter_model.safetensors"
    assert sha(weights)==e["candidate_sha256"]==t["candidate_sha256"]!=e["parent_sha256"]
    assert e["production_promotion"] is False and e["canonical_gs_delta"]==0
    rows=e["per_task"];assert len(rows)==n+protected
    assert all(type(x[k]["exact"]) is bool and math.isfinite(x[k]["loss"]) for x in rows for k in ("G3","G4",candidate))
    def score(rows,k):return {"correct":sum(x[k]["exact"] for x in rows),"total":len(rows)}
    before={"profile":score(rows[:n],"G4"),"protected":score(rows[n:],"G4")}
    after={"profile":score(rows[:n],candidate),"protected":score(rows[n:],candidate)}
    profile_gain=after["profile"]["correct"]-before["profile"]["correct"]
    lost=sum(x["G4"]["exact"] and not x[candidate]["exact"] for x in rows[n:])
    profile_lost=sum(x["G4"]["exact"] and not x[candidate]["exact"] for x in rows[:n])
    earlier=sum(x["G3"]["exact"] and not x[candidate]["exact"] for x in rows[n:])
    assert e["profile_gain"]==profile_gain and e["protected_lost"]==lost and e["profile_lost"]==profile_lost
    if mode=="c":assert e["earlier_generation_lost"]==earlier
    local_pass=e["full_rollback"] is True and profile_gain>=3 and lost==profile_lost==0 and after["profile"]["correct"]>score(rows[:n],"G3")["correct"]
    if mode=="b":local_pass=local_pass and after["profile"]["correct"]>score(rows[:n],"base")["correct"]
    else:local_pass=local_pass and earlier==0
    assert (e["status"]==("PASS_SHADOW_PROFILE" if mode=="b" else "PASS_PROTECTED_SHADOW"))==local_pass
    # Original method-memory implementation: paired metrics + append-only chain.
    journal_raw={"source":{"repository":"Hawkar-usls/janus-lapis","commit":head,"blob":memory.gitblob(path.read_bytes()),"path":"exam.json"},"run":source,"scope":"LOCAL_SHADOW_EXAM_RECOUNT","method":"fixed_replay_full_lora" if mode=="b" else "adaptive_replay_projected_b_only","skill":"lapis_priority_and_retention","model_family":"Qwen2.5-0.5B LoRA","parent":e["parent_sha256"],"candidate":e["candidate_sha256"],"measurements":{"class_deltas":memory.paired_metrics(before,after),"profile_lost":profile_lost,"protected_lost":lost,"g3_lost":earlier},"cost":memory.costs(wall_seconds=t["seconds"],optimizer_updates=t["steps"],gradient_evaluations=t["steps"]*(1 if mode=="b" else 3),peak_rss_bytes=t["peak_rss_kib"]*1024),"decision":"SHADOW_CONFIRMED" if local_pass else "HOLD","decision_reason":"local paired receipt only; no independent custody"}
    journal,added=memory.append([],journal_raw);assert added and memory.verify_chain(journal)==journal[-1]["event_sha256"]
    # EGO original implementation deliberately cannot turn unsigned claims into PASS.
    obs={"CONTINUAL_LEARNING":{"verdict":"PASS" if local_pass else "FAIL","receipt_sha256":sha(path),"change_sha":head}}
    review=critic.review(head,obs)
    assert review["results"]["CONTINUAL_LEARNING"]["verdict"]=="UNKNOWN" and review["authority"] is False
    plan=incorruptible.shadow_plan({},budget=0)
    out={"schema":"janus.conductor.ego_custody.v1","source_run":source,"source_head":head,"source_exam_sha256":sha(path),"candidate_sha256":sha(weights),"local_gate":"PASS" if local_pass else "HOLD","recomputed":{"profile_gain":profile_gain,"protected_lost":lost,"profile_lost":profile_lost,"earlier_lost":earlier,"before":before,"after":after},"original_ego_review":review,"original_ego_plan":plan,"original_autodidact_journal":journal,"independent_custodian":False,"raw_inference_reproduced":False,"same_owner_separate_runner":True,"gs_delta":0,"production_promotion":False}
    (root/"audit.json").write_text(json.dumps(out,indent=2,sort_keys=True)+"\n")
    print(json.dumps({"source_run":source,"local_gate":out["local_gate"],"recomputed":out["recomputed"],"ego_verdict":review["results"]["CONTINUAL_LEARNING"]["verdict"],"journal_head":journal[-1]["event_sha256"]},sort_keys=True))
if __name__=="__main__":run(sys.argv[1])
