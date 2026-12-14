"""Live-source inter-organ handoff of actual LAPIS weights/results; no fabricated observations."""
import hashlib,json,os,sys,subprocess,time
from pathlib import Path
ROOT=Path(os.environ["GITHUB_WORKSPACE"]);OUT=ROOT/"native-cycle";OUT.mkdir(exist_ok=True)
for p in ("aura/tools","swarm/tools","autodidact/tools","ego/research/ego","samurai/tools","conductor/tools","nimb/tools"):
    sys.path.insert(0,str(ROOT/p))
from aura_semantic_predictive_core_v2 import AuraIndex
from kenshi_swarm_blackboard import KenshiSwarmBlackboard
import janus_autodidact_method_memory as memory
import critic,incorruptible
import conductor_organism_observation as conductor
from nimb_r2 import Journal
def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def read(p):return memory.strict(Path(p).read_bytes())
def write(p,x):Path(p).write_text(json.dumps(x,sort_keys=True,indent=2,allow_nan=False)+"\n")
def bus():
    b=KenshiSwarmBlackboard(active_window=128)
    for organ,role in (("CONDUCTOR","orchestration"),("LAPIS","neural hypothesis scoring"),("AURA","semantic retrieval"),("SWARM","handoff"),("SAMURAI","cognitive integrity"),("AUTODIDACT","method journal"),("EGO","critic"),("NIMB","custody")):
        b.register_agent(organ,role,lineage_id="JANUS_AGENT_LINEAGE::"+organ)
    return b
def handoff(b,src,dst,payload,parent=None):
    e=b.handoff(src,[dst],payload,parent_event_ids=[parent] if parent else [])
    received=b.inbox(dst)[-1]
    assert received["event_id"]==e.event_id and received["payload"]==payload
    return received
def samurai(e,rows,n,child):
    counts=lambda subset,key:sum(x[key]["exact"] for x in subset)
    parent=counts(rows[:n],"G4");after=counts(rows[:n],child)
    old=counts(rows[n:],"G4");ret=counts(rows[n:],child)
    lost=sum(x["G4"]["exact"] and not x[child]["exact"] for x in rows[n:])
    gained=sum(not x["G4"]["exact"] and x[child]["exact"] for x in rows[n:])
    claim=lambda ident,value,op:{"id":ident,"value":value,"expression":op}
    const=lambda ident,n:claim(ident,n,{"op":"const","n":n})
    calc=lambda ident,val,op,a,b:claim(ident,val,{"op":op,"args":[a,b]})
    # Arithmetic claims from observed paired receipt; not externally authenticated facts.
    inp={"identity":"LAPIS","claims":[const("parent",parent),const("after",after),const("old",old),const("lost",lost),const("gained",gained),calc("gain",e["profile_gain"],"sub","after","parent"),calc("remaining",old-lost,"sub","old","lost"),calc("retained",ret,"add","remaining","gained")],"observations":[]}
    module=ROOT/"samurai/tools/samurai_cognitive_integrity.js"
    output=subprocess.check_output(["node","-e","const m=require(process.argv[1]);let s='';process.stdin.on('data',x=>s+=x);process.stdin.on('end',()=>console.log(JSON.stringify(m.examine(JSON.parse(s)))));",str(module)],input=json.dumps(inp),text=True,timeout=10)
    report=json.loads(output)
    assert report["counts"]["CORRECTED"]==0 and report["counts"]["HOLD"]==0 and lost==e["protected_lost"]
    return report
def journal(b,e,t,rows,n,child,head,source,receipt_path):
    m=lambda rs,k:{"correct":sum(x[k]["exact"] for x in rs),"total":len(rs)}
    before={"profile":m(rows[:n],"G4"),"protected":m(rows[n:],"G4")}
    after={"profile":m(rows[:n],child),"protected":m(rows[n:],child)}
    x={"source":{"repository":"Hawkar-usls/janus-lapis","commit":head,"blob":memory.gitblob(receipt_path.read_bytes()),"path":"exam.json"},"run":source,"scope":"ACTUAL_PAIRED_RECEIPT","method":"compartment_with_original_aura_swarm" if child=="routed" else "projected_b_only","skill":"lapis_priority_and_retention","model_family":"Qwen2.5-0.5B LoRA","parent":e["parent_sha256"],"candidate":t["candidate_sha256"],"measurements":{"class_deltas":memory.paired_metrics(before,after),"protected_lost":e["protected_lost"]},"cost":memory.costs(wall_seconds=t["seconds"],optimizer_updates=t["steps"],peak_rss_bytes=t["peak_rss_kib"]*1024),"decision":"SHADOW_CONFIRMED" if e["status"].startswith("PASS") else "HOLD"}
    logs,added=memory.append([],x);assert added and memory.verify_chain(logs)==logs[-1]["event_sha256"]
    event=handoff(b,"SAMURAI","AUTODIDACT",{"exam_sha256":sha(receipt_path),"journal_head":logs[-1]["event_sha256"]})
    review=critic.review(head,{"CONTINUAL_LEARNING":{"verdict":"PASS" if e["status"].startswith("PASS") else "FAIL","receipt_sha256":sha(receipt_path),"change_sha":head}})
    assert review["results"]["CONTINUAL_LEARNING"]["verdict"]=="UNKNOWN" and review["authority"] is False
    event=handoff(b,"AUTODIDACT","EGO",{"journal_head":logs[-1]["event_sha256"],"review_sha256":review["review_sha256"]},event["event_id"])
    j=Journal(OUT/"nimb.sqlite");record={"source_run":source,"candidate_sha256":t["candidate_sha256"],"exam_sha256":sha(receipt_path),"review_sha256":review["review_sha256"],"method_head":logs[-1]["event_sha256"]}
    state=j.state(record);branch=j.fork(0,state,nonce=source)
    assert Journal(OUT/"nimb.sqlite").state(record)==state
    handoff(b,"EGO","NIMB",{"state":state,"branch":branch},event["event_id"])
    return {"journal":logs,"ego":review,"ego_plan":incorruptible.shadow_plan({},budget=0),"nimb_state":state,"nimb_branch":branch,"local_archive_only":True}
def preflight():
    # Use existing CONDUCTOR code, observing all canonical members; no dispatch masquerades as liveness.
    report=conductor.collect();write(OUT/"organism.json",report)
    b=bus()
    epath=ROOT/"old-exam/exam.json";tpath=ROOT/"old-train/training.json";e=read(epath);t=read(tpath)
    assert e["run_id"]==t["run_id"]=="48372936881" and e["candidate_sha256"]==t["candidate_sha256"]==sha(ROOT/"old-train/G5C-LAPIS/adapter_model.safetensors")
    assert e["source_commit"]==t["source_commit"]=="b3d099c3176957782116c7e880516704412572f1"
    # AURA sees actual previous exam report, not a synthetic knowledge base.
    idx=AuraIndex(OUT/"aura-history.sqlite");ingest=idx.ingest_file(epath);hits=idx.semantic_search("profile_gain protected_lost metrics rollback",limit=8);idx.close()
    assert hits
    ev=handoff(b,"LAPIS","AURA",{"exam_sha256":sha(epath),"candidate_sha256":t["candidate_sha256"]})
    ev=handoff(b,"AURA","SAMURAI",{"source_hashes":[h["content_hash"] for h in hits],"exam_sha256":sha(epath)},ev["event_id"])
    sam=samurai(e,e["per_task"],e["fresh_count"],"G5C")
    j=journal(b,e,t,e["per_task"],e["fresh_count"],"G5C",e["source_commit"],e["run_id"],epath)
    b.save(OUT/"swarm-preflight.json")
    write(OUT/"preflight.json",{"schema":"janus.conductor.native_cycle.preflight.v1","source_exam_sha256":sha(epath),"aura_ingest":ingest,"aura_hits":hits,"samurai":sam,**j,"member_count":report["member_count"],"observed_member_count":report["observed_member_count"],"whole_organism_live":False,"production_promotion":False})
    print("NATIVE_PREFLIGHT",json.dumps({"member_count":report["member_count"],"observed":report["observed_member_count"],"swarm_events":len(b.events),"samurai":sam["counts"],"ego":j["ego"]["results"]["CONTINUAL_LEARNING"]["verdict"],"nimb_state":j["nimb_state"]}),flush=True)
def exam():
    # Import the original R2.8D and native scorer. Reuse the actual trained weights, no repeat training.
    import r28d_compartmentalized as d
    import r28_lapis_specialization as prev
    from tools import essence_v48_recurrent_neural as neural
    from tools import essence_v57_functional_lora as oracle
    import torch
    tpath=ROOT/"r28d-output/training.json";t=read(tpath)
    assert t["run_id"]=="48379155973" and t["source_commit"]=="2edd2cfad309a28763bf489c336853e2ae79e361"
    assert t["parent_sha256"]==prev.SHA4 and t["candidate_sha256"]==sha(ROOT/"r28d-output/G5D-LAPIS/adapter_model.safetensors")
    prev.parent_check();torch.set_num_threads(4);torch.manual_seed(28053);start=time.monotonic()
    train=prev.pairs("train");assert prev.digest(train)==t["train_digest"]
    # Only prompts from the real training cohort and protected replay enter the semantic index.
    replay=oracle.rows(oracle.LOCK["replay_seed"],oracle.LOCK["replay_count"],"replay")+oracle.legacy()+oracle.frozen_memory(prev.SOURCE)
    lp=OUT/"lapis-training-prompts.json";gp=OUT/"g4-replay-prompts.json"
    write(lp,[{"prompt":r["prompt"]} for r in train]);write(gp,[{"prompt":r["prompt"]} for r in replay])
    idx=AuraIndex(OUT/"aura-route.sqlite");idx.ingest_file(lp);idx.ingest_file(gp)
    b=bus();parent=handoff(b,"CONDUCTOR","AURA",{"training_receipt_sha256":sha(tpath),"candidate_sha256":t["candidate_sha256"],"frozen_policy":t["policy"]})
    prior=prev.pairs("exam")+d.c.new_pairs("exam")
    forbidden=set(t["train_ids"])|set(t["dev_ids"])|d.ids(prior)
    old_fresh=d.cohort(28043,"held",24,forbidden)
    fresh=d.cohort(28053,"held",24,forbidden|d.ids(old_fresh))
    old=oracle.rows(oracle.LOCK["heldout_seed"],oracle.LOCK["heldout_count"],"heldout")+oracle.legacy()+oracle.frozen_memory(prev.SOURCE)+d.c.graph_rows()
    profile=fresh+prior+old_fresh;rows=profile+old;n=len(fresh);k=len(profile)
    tk,m=prev.model4()
    m.load_adapter(str(prev.P3),adapter_name="g3",is_trainable=False);m.set_adapter("g3");g3=neural.scores(tk,m,rows)
    m.set_adapter("default");g4=neural.scores(tk,m,rows);pm=d.confidence(tk,m,profile)
    m.load_adapter(str(ROOT/"r28d-output/G5D-LAPIS"),adapter_name="specialist",is_trainable=False);m.set_adapter("specialist");spec=neural.scores(tk,m,profile);sm=d.confidence(tk,m,profile)
    routed=[];routes=[];retrieval=[]
    for i,r in enumerate(rows):
        # AURA receives prompt only. SWARM message is the actual actuator input.
        hits=idx.semantic_search(r["prompt"],limit=1)
        top=Path(hits[0]["source_path"]).name if hits else None
        allow=top==lp.name and i<k and d.route(r["prompt"],g4[i]["answer"],spec[i]["answer"],pm[i],sm[i],t["policy"])
        event=handoff(b,"AURA","LAPIS",{"task":prev.digest(r["prompt"]),"adapter":"specialist" if allow else "default","semantic_hit":hits[0]["content_hash"] if hits else None},parent["event_id"])
        actual=event["payload"]["adapter"];m.set_adapter(actual);routed.extend(neural.scores(tk,m,[r]));routes.append(actual);retrieval.append(top)
    idx.close();m.set_adapter("default");rollback=neural.scores(tk,m,rows);prev.parent_check()
    restored=all(a["answer"]==b["answer"] and abs(a["loss"]-b["loss"])<1e-4 for a,b in zip(g4,rollback))
    lost=sum(a["exact"] and not b["exact"] for a,b in zip(g4[n:],routed[n:]))
    flost=sum(a["exact"] and not b["exact"] for a,b in zip(g4[:n],routed[:n]))
    debt=sum(a["exact"] and not b["exact"] for a,b in zip(g3[n:],g4[n:]))
    total_debt=sum(a["exact"] and not b["exact"] for a,b in zip(g3[n:],routed[n:]))
    new_g3_lost=sum(a["exact"] and b["exact"] and not z["exact"] for a,b,z in zip(g3[n:],g4[n:],routed[n:]))
    gain=sum(x["exact"] for x in routed[:n])-sum(x["exact"] for x in g4[:n])
    passed=restored and lost==flost==new_g3_lost==0 and gain>=3 and total_debt<=debt
    per=[{"key":r.get("key"),"G3":a,"G4":b,"routed":z,"adapter":rt,"aura_top":h} for r,a,b,z,rt,h in zip(rows,g3,g4,routed,routes,retrieval)]
    report={"schema":"janus.conductor.r28e.native_cycle.exam.v1","status":"PASS_NATIVE_SHADOW" if passed else "HOLD","source_run":t["run_id"],"source_commit":t["source_commit"],"parent_sha256":t["parent_sha256"],"specialist_sha256":t["candidate_sha256"],"fresh_count":n,"protected_count":len(rows)-n,"profile_gain":gain,"protected_lost":lost,"fresh_lost":flost,"inherited_g3_debt":debt,"absolute_g3_debt":total_debt,"new_g3_lost":new_g3_lost,"full_rollback":restored,"fresh_metrics":neural.metrics(g4[:n],routed[:n]),"protected_metrics":neural.metrics(g4[n:],routed[n:]),"specialist_alone":neural.metrics(g4[:n],spec[:n]),"routes":{x:routes.count(x) for x in set(routes)},"seconds":time.monotonic()-start,"per_task":per,"production_promotion":False,"canonical_gs_delta":0}
    path=OUT/"exam.json";write(path,report)
    handoff(b,"LAPIS","SAMURAI",{"exam_sha256":sha(path),"candidate_sha256":t["candidate_sha256"]})
    sam=samurai(report,per,n,"routed");j=journal(b,report,t,per,n,"routed",os.environ["NATIVE_HEAD"],os.environ["GITHUB_RUN_ID"],path)
    b.save(OUT/"swarm-exam.json");write(OUT/"custody.json",{"samurai":sam,**j,"native_source_code_executed":True,"whole_organism_live":False})
    print("NATIVE_EXAM",json.dumps({k:v for k,v in report.items() if k!="per_task"},sort_keys=True),flush=True)
    assert passed,"NATIVE_SYMBIOSIS_HOLD"
if __name__=="__main__":{"preflight":preflight,"exam":exam}[sys.argv[1]]()
