"""R2.8C: protected LoRA plasticity from accepted G4; separate fresh holdout."""
import csv,hashlib,json,math,os,random,resource,sys,time
from pathlib import Path
import torch
from safetensors.torch import load_file
import r28_lapis_specialization as prev
from tools import essence_v48_recurrent_neural as neural
from tools import essence_v57_functional_lora as oracle
ROOT=prev.ROOT;SOURCE=prev.SOURCE;P3=prev.P3;P4=prev.P4
DATA=prev.DATA;ARCHIVE=prev.ARCHIVE;HOLD=prev.HOLD;FIELDS=prev.FIELDS
sha=prev.sha;digest=prev.digest;write=prev.write
OUT=ROOT/"r28c-output"
STEPS=128
def new_records(split):
    # Run the original LAPIS organ, not a surrogate, with its native scorer.
    # Candidate proposals are computational, not physical observations.
    sys.path.insert(0,str(ROOT/"lapis"))
    import LapisModernGPT as native
    archive_ids=set()
    with ARCHIVE.open(encoding="utf-8-sig",newline="") as f:
        for r in csv.DictReader(f):
            archive_ids.add(digest(json.loads(r["components_json"])))
    groups={}
    eligible=sorted(HOLD if split=="exam" else set(native.TARGETS)-HOLD)
    assert HOLD <= native.TARGETS.keys()
    rng=random.Random(28093 if split=="exam" else 28011)
    for k in eligible:
        group={}
        for _ in range(1000):
            c=native.random_candidate(rng,k)
            if c.notes["gate_status"]=="REJECTED": continue
            cid=digest(c.normalized().components)
            if cid in archive_ids: continue
            vals=tuple(round(float(c.objectives[f]),2) for f in FIELDS)
            assert all(math.isfinite(x) for x in (*vals,c.score))
            group.setdefault(cid,(c.hash16,c.score,vals))
        groups[k]=group
    return groups
def new_pairs(split):
    groups=new_records(split)
    buckets=[]
    for k in sorted(groups):
        available=sorted(groups[k].items())
        rng=random.Random(28093 if split=="exam" else 28011)
        rng.shuffle(available)
        local=[]
        for i in range(0,len(available)-1,2):
            (ida,a),(idb,b)=available[i:i+2]
            if abs(a[1]-b[1])<0.003 or a[2]==b[2]: continue
            if (len(local)+len(buckets))%2 != int(a[1]>b[1]): a,b=b,a;ida,idb=idb,ida
            prompt=f"LAPIS {k}: compare computed hypothesis priority. Features: "+",".join(FIELDS)+". A="+",".join(map(str,a[2]))+"; B="+",".join(map(str,b[2]))+". Which had higher priority? Return only A or B."
            local.append({"key":k+"_"+a[0]+"_"+b[0],"prompt":prompt,"answer":"A" if a[1]>b[1] else "B","ids":[ida,idb]})
        buckets.append(local)
    target=24 if split=="exam" else 64
    rows=[]
    while len(rows)<target and any(buckets):
        for b in buckets:
            if b and len(rows)<target: rows.append(b.pop(0))
    assert len(rows)==target and 0.25<=sum(r["answer"]=="A" for r in rows)/target<=0.75,"INSUFFICIENT_ARCHIVED_COHORT"
    assert len({r["prompt"] for r in rows})==target
    return rows

def loss_for(tk,m,row):
    _,ids,labels=neural.input_tokens(tk,row["prompt"],row["answer"])
    loss=m(input_ids=ids,attention_mask=torch.ones_like(ids),labels=labels).loss
    assert bool(torch.isfinite(loss))
    return loss
def grad(tk,m,row,params):
    loss=loss_for(tk,m,row)
    gs=torch.autograd.grad(loss,params,allow_unused=False)
    flat=torch.cat([g.detach().flatten() for g in gs])
    assert bool(torch.isfinite(flat).all())
    return float(loss.detach()),flat
def flatten(params):return torch.cat([p.detach().flatten() for p in params])
@torch.no_grad()
def assign(params,flat,gradient=False):
    offset=0
    for p in params:
        v=flat[offset:offset+p.numel()].view_as(p)
        if gradient:p.grad=v.clone()
        else:p.copy_(v)
        offset+=p.numel()
    assert offset==flat.numel()
def train():
    prev.parent_check();OUT.mkdir(exist_ok=True)
    profile=prev.pairs("train")
    replay=oracle.rows(oracle.LOCK["replay_seed"],oracle.LOCK["replay_count"],"replay")
    old=oracle.legacy()+oracle.frozen_memory(SOURCE)
    bank=replay+old
    assert len(profile)==64 and len(bank)==80
    torch.manual_seed(28031);torch.set_num_threads(4);rng=random.Random(28031)
    start=time.monotonic();tk,m=prev.model4(True)
    # Restrict plasticity to B factors; all A factors and base weights remain frozen.
    for n,p in m.named_parameters():p.requires_grad_("lora_B" in n and ".default." in n)
    named=[(n,p) for n,p in m.named_parameters() if p.requires_grad];params=[p for n,p in named]
    assert params and all("lora_B" in n for n,p in named)
    count=sum(p.numel() for p in params);assert 0<count<270336
    m.eval()
    with torch.no_grad():baseline=[float(loss_for(tk,m,r)) for r in bank]
    last=baseline.copy();visits=[0]*len(bank)
    # Evaluation mode disables dropout but preserves autograd; base is frozen.
    opt=torch.optim.AdamW(params,lr=0.00015,weight_decay=0)
    trace=[];conflicts=0;delta_projections=0
    for i in range(STEPS):
        # One coverage sample plus one priority sample, selected from training/replay only.
        first=i%len(bank)
        pool=[j for j in range(len(bank)) if j!=first]
        weights=[1+4*max(0,last[j]-baseline[j])+1/(1+visits[j]) for j in pool]
        second=rng.choices(pool,weights=weights,k=1)[0]
        a,ga=grad(tk,m,bank[first],params);b,gb=grad(tk,m,bank[second],params)
        for j,l in ((first,a),(second,b)):last[j]=l;visits[j]+=1
        retain=(ga+gb)/2
        lp,gp=grad(tk,m,profile[i%len(profile)],params)
        norm2=torch.dot(retain,retain)
        dot=torch.dot(gp,retain)
        conflict=float(dot)<0 and float(norm2)>1e-20
        if conflict:
            gp=gp-dot/norm2*retain;conflicts+=1
        # Adaptive replay pressure rises with observed degradation relative to G4.
        drift=max(0,(a-baseline[first]+b-baseline[second])/2)
        pressure=min(2.0,0.4+2*drift)
        merged=gp+pressure*retain
        opt.zero_grad(set_to_none=True);assign(params,merged,gradient=True)
        assert math.isfinite(float(torch.nn.utils.clip_grad_norm_(params,1.0)))
        before=flatten(params);opt.step()
        # Adam moments can rotate the update: check the actual parameter displacement.
        delta=flatten(params)-before; harmful=torch.dot(delta,retain)
        if float(harmful)>0 and float(norm2)>1e-20:
            delta=delta-harmful/norm2*retain
            assign(params,before+delta);delta_projections+=1
        actual=flatten(params)-before
        assert bool(torch.isfinite(actual).all())
        trace.append({"step":i+1,"profile_loss":lp,"replay_loss":[a,b],"replay_indices":[first,second],"pressure":pressure,"gradient_conflict":conflict,"retention_update_dot":float(torch.dot(actual,retain))})
        if (i+1)%16==0:print("R28C_PROGRESS",i+1,"/",STEPS,"conflicts",conflicts,"replay_drift",round(drift,6),flush=True)
    dest=OUT/"G5C-LAPIS";m.save_pretrained(dest,safe_serialization=True)
    f=dest/"adapter_model.safetensors";a=load_file(f);b=load_file(P4/"adapter_model.safetensors")
    assert a.keys()==b.keys()
    changed=sorted(k for k in a if not torch.equal(a[k],b[k]))
    assert changed and all("lora_B" in k for k in changed) and sha(f)!=prev.SHA4
    write(OUT/"training.json",{"schema":"janus.conductor.r28c.training.v1","parent_sha256":prev.SHA4,"candidate_sha256":sha(f),"source_commit":os.environ["LAPIS_SOURCE_SHA"],"source_sha256":sha(DATA),"archive_sha256":sha(ARCHIVE),"run_id":os.environ["GITHUB_RUN_ID"],"steps":STEPS,"trainable_parameters":count,"changed_tensors":changed,"frozen_a":True,"train_ids":sorted({i for r in profile for i in r["ids"]}),"train_digest":digest(profile),"replay_digest":digest(bank),"replay_visits":visits,"gradient_conflicts":conflicts,"actual_update_projections":delta_projections,"trace":trace,"seconds":time.monotonic()-start,"peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"production_promotion":False})
def graph_rows():
    rng=random.Random(2709);out=[]
    for i in range(12):
        direct=rng.randint(201,399);hop=rng.randint(90,180);second=rng.randint(95,185)
        out.append({"key":"lapis_graph_"+str(i),"prompt":f"Directed weighted graph: A to C costs {direct}; A to B costs {hop}; B to C costs {second}. What is the shortest route cost from A to C? Return only the integer.","answer":str(min(direct,hop+second))})
    return out
def exam():
    prev.parent_check();torch.set_num_threads(4);torch.manual_seed(28093)
    t=json.loads((OUT/"training.json").read_text());dest=OUT/"G5C-LAPIS"
    assert t["candidate_sha256"]==sha(dest/"adapter_model.safetensors") and t["parent_sha256"]==prev.SHA4
    assert t["source_commit"]==os.environ["LAPIS_SOURCE_SHA"] and t["run_id"]==os.environ["GITHUB_RUN_ID"]
    assert t["source_sha256"]==sha(DATA) and t["archive_sha256"]==sha(ARCHIVE)
    assert t["steps"]==STEPS and t["frozen_a"] is True
    fresh=new_pairs("exam"); prior=prev.pairs("exam")
    ids=lambda rows:{i for r in rows for i in r["ids"]}
    assert not ids(fresh)&(ids(prior)|set(t["train_ids"]))
    assert not ids(prior)&set(t["train_ids"])
    hist=oracle.rows(oracle.LOCK["heldout_seed"],oracle.LOCK["heldout_count"],"heldout")
    old=oracle.legacy()+oracle.frozen_memory(SOURCE);graph=graph_rows()
    protected=prior+hist+old+graph;cohort=fresh+protected;n=len(fresh)
    tk,m=prev.model4();start=time.monotonic()
    m.load_adapter(str(P3),adapter_name="g3",is_trainable=False);m.set_adapter("g3")
    g3=neural.scores(tk,m,cohort)
    m.set_adapter("default");g4=neural.scores(tk,m,cohort)
    m.load_adapter(str(dest),adapter_name="g5c",is_trainable=False);m.set_adapter("g5c")
    g5=neural.scores(tk,m,cohort)
    m.set_adapter("default");rollback=neural.scores(tk,m,cohort)
    restored=all(a["answer"]==b["answer"] and abs(a["loss"]-b["loss"])<0.0001 for a,b in zip(g4,rollback))
    lost=sum(a["exact"] and not b["exact"] for a,b in zip(g4[n:],g5[n:]))
    earlier_lost=sum(a["exact"] and not b["exact"] for a,b in zip(g3[n:],g5[n:]))
    profile_lost=sum(a["exact"] and not b["exact"] for a,b in zip(g4[:n],g5[:n]))
    metrics={k:{"fresh_exact":sum(x["exact"] for x in v[:n]),"protected_exact":sum(x["exact"] for x in v[n:]),"fresh_nll":sum(x["loss"] for x in v[:n])/n} for k,v in (("G3",g3),("G4",g4),("G5C",g5))}
    gain=metrics["G5C"]["fresh_exact"]-metrics["G4"]["fresh_exact"]
    passed=restored and lost==earlier_lost==profile_lost==0 and gain>=3 and metrics["G5C"]["fresh_exact"]>metrics["G3"]["fresh_exact"]
    report={"schema":"janus.conductor.r28c.exam.v1","status":"PASS_PROTECTED_SHADOW" if passed else "HOLD","run_id":t["run_id"],"candidate_sha256":t["candidate_sha256"],"parent_sha256":prev.SHA4,"source_commit":t["source_commit"],"fresh_count":n,"protected_count":len(protected),"fresh_digest":digest(fresh),"profile_gain":gain,"protected_lost":lost,"earlier_generation_lost":earlier_lost,"profile_lost":profile_lost,"full_rollback":restored,"metrics":metrics,"seconds":time.monotonic()-start,"peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"canonical_gs_delta":0,"production_promotion":False,"per_task":[{"key":r.get("key"),"G3":a,"G4":b,"G5C":c} for r,a,b,c in zip(cohort,g3,g4,g5)]}
    write(OUT/"exam.json",report);print(json.dumps({k:v for k,v in report.items() if k!="per_task"},sort_keys=True),flush=True)
    assert passed,"PROTECTED_PLASTICITY_GATE_HOLD"
if __name__=="__main__":{"train":train,"exam":exam}[sys.argv[1]]()
