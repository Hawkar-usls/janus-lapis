"""R2.8D: immutable G4 plus a separately trained LAPIS specialist; calibrated routing."""
import csv,math,json,random,os,sys,time,resource
from pathlib import Path
import torch
from safetensors.torch import load_file
import r28_lapis_specialization as prev
import r28c_protected_plasticity as c
from tools import essence_v48_recurrent_neural as neural
from tools import essence_v57_functional_lora as oracle
ROOT=prev.ROOT;OUT=ROOT/"r28d-output";PARENT=prev.P4
sha=prev.sha;digest=prev.digest;write=prev.write
STEPS=128
# Task family is determined from the actual prompt, never from its correct label.
def lapis_task(p):
    return p.startswith("LAPIS ") and ": compare computed hypothesis priority. Features: " in p and p.endswith("Which had higher priority? Return only A or B.")
def cohort(seed,split,count,forbidden):
    # Original native LAPIS scorer, exact composition identities, no mocked scores.
    sys.path.insert(0,str(ROOT/"lapis"));import LapisModernGPT as native
    with prev.ARCHIVE.open(encoding="utf-8-sig",newline="") as f:
        archive={digest(json.loads(r["components_json"])) for r in csv.DictReader(f)}
    rng=random.Random(seed);groups=[];used=set(forbidden)|archive
    for k in sorted(prev.HOLD if split=="held" else set(native.TARGETS)-prev.HOLD):
        pool=[]
        for _ in range(1800):
            v=native.random_candidate(rng,k)
            if v.notes["gate_status"]=="REJECTED":continue
            ident=digest(v.normalized().components)
            if ident in used:continue
            vals=tuple(round(float(v.objectives[f]),2) for f in prev.FIELDS)
            assert all(math.isfinite(x) for x in (*vals,v.score))
            used.add(ident);pool.append((ident,v.hash16,v.score,vals))
        rng.shuffle(pool);bucket=[]
        for a,b in zip(pool[::2],pool[1::2]):
            if abs(a[2]-b[2])<0.003 or a[3]==b[3]:continue
            if ((len(bucket)+len(groups))%2)==int(a[2]>b[2]):a,b=b,a
            prompt=f"LAPIS {k}: compare computed hypothesis priority. Features: "+",".join(prev.FIELDS)+". A="+",".join(map(str,a[3]))+"; B="+",".join(map(str,b[3]))+". Which had higher priority? Return only A or B."
            bucket.append({"key":k+"_"+a[1]+"_"+b[1],"prompt":prompt,"answer":"A" if a[2]>b[2] else "B","ids":[a[0],b[0]]})
        groups.append(bucket)
    out=[]
    while len(out)<count and any(groups):
        for g in groups:
            if g and len(out)<count:out.append(g.pop(0))
    assert len(out)==count and len({r["prompt"] for r in out})==count
    assert .25<=sum(r["answer"]=="A" for r in out)/count<=.75
    return out
def ids(rows):return {i for r in rows for i in r["ids"]}
def swap(r):
    p=r["prompt"];head,tail=p.split(". A=",1);a,tail=tail.split("; B=",1);b,suffix=tail.split(". Which",1)
    return dict(r,prompt=head+". A="+b+"; B="+a+". Which"+suffix,answer="B" if r["answer"]=="A" else "A")
def confidence(tk,m,rows):
    a,b=[tk(x,add_special_tokens=False)["input_ids"] for x in ("A","B")]
    assert len(a)==len(b)==1
    out=[]
    for row in rows:
        prefix,_,_=neural.input_tokens(tk,row["prompt"],row["answer"])
        with torch.inference_mode():
            logits=m(input_ids=prefix,attention_mask=torch.ones_like(prefix)).logits[0,-1]
            margin=float(logits[a[0]]-logits[b[0]])
        assert math.isfinite(margin);out.append(margin)
    return out
def route(prompt,p,s,p_margin,s_margin,policy):
    if not lapis_task(prompt) or not policy["enabled"]:return False
    # Only use actual raw specialist A/B answer supported by its next-token margin.
    if s not in ("A","B") or s==p:return False
    if (s=="A")!=(s_margin>0):return False
    return abs(p_margin)<=policy["parent_max"] and abs(s_margin)>=policy["specialist_min"]
def fit(rows,p,s,pm,sm):
    opts=[]
    for pmax in (0.1,0.25,0.5,1,2,4,8,100):
        for smin in (0.1,0.25,0.5,1,2,4,8):
            policy={"enabled":True,"parent_max":pmax,"specialist_min":smin}
            chosen=[route(r["prompt"],a["answer"],b["answer"],x,y,policy) for r,a,b,x,y in zip(rows,p,s,pm,sm)]
            pred=[b if use else a for a,b,use in zip(p,s,chosen)]
            lost=sum(a["exact"] and not b["exact"] for a,b in zip(p,pred))
            gain=sum(x["exact"] for x in pred)-sum(x["exact"] for x in p)
            if lost==0 and gain>=2:opts.append((gain,-sum(chosen),-pmax,smin,policy))
    return max(opts,key=lambda x:x[:4])[-1] if opts else {"enabled":False,"parent_max":0,"specialist_min":0}
def train():
    prev.parent_check();OUT.mkdir(exist_ok=True);torch.set_num_threads(4);torch.manual_seed(28041)
    train=prev.pairs("train");dev=cohort(28042,"development",32,ids(train))
    assert not ids(train)&ids(dev)
    start=time.monotonic();tk,m=prev.model4(True)
    # G4 checkpoint remains on disk immutable. Train a separate initialized copy.
    params=[p for n,p in m.named_parameters() if p.requires_grad]
    assert sum(p.numel() for p in params)==270336
    m.train();opt=torch.optim.AdamW(params,lr=0.00015,weight_decay=0);losses=[]
    for step in range(STEPS):
        r=train[step//2];r=swap(r) if step%2 else r
        _,x,y=neural.input_tokens(tk,r["prompt"],r["answer"])
        opt.zero_grad(set_to_none=True)
        loss=m(input_ids=x,attention_mask=torch.ones_like(x),labels=y).loss
        assert bool(torch.isfinite(loss));loss.backward()
        assert math.isfinite(float(torch.nn.utils.clip_grad_norm_(params,1.0)))
        opt.step();losses.append(float(loss.detach()))
        if (step+1)%16==0:print("R28D_PROGRESS",step+1,STEPS,flush=True)
    dest=OUT/"G5D-LAPIS";m.save_pretrained(dest,safe_serialization=True)
    f=dest/"adapter_model.safetensors";a=load_file(f);b=load_file(PARENT/"adapter_model.safetensors")
    assert a.keys()==b.keys() and any(not torch.equal(a[k],b[k]) for k in a) and sha(f)!=prev.SHA4
    prev.parent_check()
    m.eval();s=neural.scores(tk,m,dev);sm=confidence(tk,m,dev)
    m.load_adapter(str(PARENT),adapter_name="frozen_g4",is_trainable=False);m.set_adapter("frozen_g4")
    p=neural.scores(tk,m,dev);pm=confidence(tk,m,dev)
    policy=fit(dev,p,s,pm,sm)
    chosen=[route(r["prompt"],a["answer"],b["answer"],x,y,policy) for r,a,b,x,y in zip(dev,p,s,pm,sm)]
    final=[b if use else a for a,b,use in zip(p,s,chosen)]
    write(OUT/"training.json",{"schema":"janus.conductor.r28d.training.v1","run_id":os.environ["GITHUB_RUN_ID"],"source_commit":os.environ["LAPIS_SOURCE_SHA"],"source_sha256":sha(prev.DATA),"archive_sha256":sha(prev.ARCHIVE),"parent_sha256":prev.SHA4,"candidate_sha256":sha(f),"steps":STEPS,"trainable_parameters":270336,"train_ids":sorted(ids(train)),"dev_ids":sorted(ids(dev)),"train_digest":digest(train),"dev_digest":digest(dev),"policy":policy,"development":{"parent_correct":sum(x["exact"] for x in p),"specialist_correct":sum(x["exact"] for x in s),"routed_correct":sum(x["exact"] for x in final),"switches":sum(chosen),"lost":sum(a["exact"] and not b["exact"] for a,b in zip(p,final))},"losses":losses,"seconds":time.monotonic()-start,"peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"production_promotion":False})
def exam():
    prev.parent_check();torch.set_num_threads(4);torch.manual_seed(28043);start=time.monotonic()
    t=json.loads((OUT/"training.json").read_text());dest=OUT/"G5D-LAPIS"
    assert t["run_id"]==os.environ["GITHUB_RUN_ID"] and t["source_commit"]==os.environ["LAPIS_SOURCE_SHA"]
    assert t["parent_sha256"]==prev.SHA4 and t["candidate_sha256"]==sha(dest/"adapter_model.safetensors")
    assert t["source_sha256"]==sha(prev.DATA) and t["archive_sha256"]==sha(prev.ARCHIVE)
    prior=prev.pairs("exam")+c.new_pairs("exam")
    seen=set(t["train_ids"])|set(t["dev_ids"])
    assert not seen&ids(prior)
    fresh=cohort(28043,"held",24,seen|ids(prior))
    old=oracle.rows(oracle.LOCK["heldout_seed"],oracle.LOCK["heldout_count"],"heldout")+oracle.legacy()+oracle.frozen_memory(prev.SOURCE)+c.graph_rows()
    profile=fresh+prior;cohort_all=profile+old;n=len(fresh);k=len(profile)
    tk,m=prev.model4()
    m.load_adapter(str(prev.P3),adapter_name="g3",is_trainable=False);m.set_adapter("g3");g3=neural.scores(tk,m,cohort_all)
    m.set_adapter("default");g4=neural.scores(tk,m,cohort_all);pm=confidence(tk,m,profile)
    m.load_adapter(str(dest),adapter_name="specialist",is_trainable=False);m.set_adapter("specialist")
    specialist=neural.scores(tk,m,profile);sm=confidence(tk,m,profile)
    choices=[route(r["prompt"],a["answer"],b["answer"],x,y,t["policy"]) for r,a,b,x,y in zip(profile,g4,specialist,pm,sm)]
    # Execute the selected adapter on the full cohort, including non-profile controls.
    routed=[];routes=[]
    for i,r in enumerate(cohort_all):
        use=i<k and choices[i]
        m.set_adapter("specialist" if use else "default")
        routed.extend(neural.scores(tk,m,[r]));routes.append("LAPIS" if use else "G4")
    assert all(a==b for a,b in zip(routed[k:],g4[k:])),"NONPROFILE_ROUTING_REGRESSION"
    m.set_adapter("default");rollback=neural.scores(tk,m,cohort_all)
    restored=all(a["answer"]==b["answer"] and abs(a["loss"]-b["loss"])<1e-4 for a,b in zip(g4,rollback))
    prev.parent_check()
    lost=sum(a["exact"] and not b["exact"] for a,b in zip(g4[n:],routed[n:]))
    fresh_lost=sum(a["exact"] and not b["exact"] for a,b in zip(g4[:n],routed[:n]))
    inherited_debt=sum(a["exact"] and not b["exact"] for a,b in zip(g3[n:],g4[n:]))
    g3_lost=sum(a["exact"] and not b["exact"] for a,b in zip(g3[n:],routed[n:]))
    new_g3_lost=sum(a["exact"] and b["exact"] and not d["exact"] for a,b,d in zip(g3[n:],g4[n:],routed[n:]))
    gain=sum(x["exact"] for x in routed[:n])-sum(x["exact"] for x in g4[:n])
    passed=restored and lost==fresh_lost==new_g3_lost==0 and gain>=3 and g3_lost<=inherited_debt
    report={"schema":"janus.conductor.r28d.exam.v1","status":"PASS_COMPARTMENT_SHADOW" if passed else "HOLD","source_run":t["run_id"],"source_commit":t["source_commit"],"parent_sha256":prev.SHA4,"specialist_sha256":t["candidate_sha256"],"policy":t["policy"],"development":t["development"],"fresh_count":n,"protected_count":len(cohort_all)-n,"fresh_digest":digest(fresh),"profile_gain":gain,"fresh_lost":fresh_lost,"protected_lost":lost,"inherited_g3_debt":inherited_debt,"absolute_g3_lost":g3_lost,"new_g3_lost":new_g3_lost,"full_rollback":restored,"fresh_metrics":neural.metrics(g4[:n],routed[:n]),"specialist_alone_fresh_metrics":neural.metrics(g4[:n],specialist[:n]),"protected_metrics":neural.metrics(g4[n:],routed[n:]),"routes":{x:routes.count(x) for x in set(routes)},"seconds":time.monotonic()-start,"peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"production_promotion":False,"canonical_gs_delta":0,"per_task":[{"key":r.get("key"),"G3":a,"G4":b,"routed":d,"route":z} for r,a,b,d,z in zip(cohort_all,g3,g4,routed,routes)]}
    write(OUT/"exam.json",report);print(json.dumps({k:v for k,v in report.items() if k!="per_task"},sort_keys=True),flush=True)
    assert passed,"COMPARTMENT_GATE_HOLD"
if __name__=="__main__":{"train":train,"exam":exam}[sys.argv[1]]()
