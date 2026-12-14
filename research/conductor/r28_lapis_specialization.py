"""R2.8B: actual native LAPIS candidate scoring; no mocked scores or laboratory claims."""
import csv, hashlib, json, math, os, random, resource, sys, time
from pathlib import Path
import torch
from peft import PeftModel
from safetensors.torch import load_file
from tools import essence_v48_recurrent_neural as neural
from tools import essence_v57_functional_lora as oracle
from tools import essence_v48_recurrent_state as state

ROOT=Path(os.environ["GITHUB_WORKSPACE"])
SOURCE=ROOT/"weights"
P3=SOURCE/"models/v54gen0003"
P4=SOURCE/"models/v57funcgen0004"
OUT=ROOT/"r28-output"
SHA3="bc05f07916cab24ae4fe814971b1de7e4b60a948bad1e99df19bbad720b2ef8d"
SHA4="b9241064a6b0622df82c1402b256deee2a56cc87658f7e5cd3d02b2d6b6b4f1e"
L4="55e74eee352a2e90a8ac7ff52e565fb05e4abe62da28eec8eeca474ee347682c"
DATA=ROOT/"lapis/LapisModernGPT.py"
ARCHIVE=ROOT/"lapis/examples/janus_lapis_all_archetypes.csv"
HOLD={"LAPIS_STAGEKEEPER","LAPIS_HEALER","LAPIS_ENERGY"}
FIELDS=("transformation","purification","self_healing","structure_strength","durability","bio_safety","energy_conversion","testability","low_hazard","closed_loop_learning","safe_containment")
def sha(p): return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def digest(x): return hashlib.sha256(json.dumps(x,sort_keys=True,separators=(",",":")).encode()).hexdigest()
def write(p,x): Path(p).write_text(json.dumps(x,sort_keys=True,indent=2)+"\n")
def parent_check():
    assert sha(P3/"adapter_model.safetensors")==SHA3
    assert sha(P4/"adapter_model.safetensors")==SHA4
    l=oracle.checked(state.load(P4/"lineage.json"))
    d=oracle.checked(state.load(SOURCE/"research/essence/functional_v57_state/ledger.json"))
    assert l["sha256"]==L4 and l["adapter_sha256"]==SHA4 and l["parent_adapter_sha256"]==SHA3
    assert d["candidate_adapter_sha256"]==SHA4 and d["shadow_accepted"] is True and d["production_promotion"] is False
def records(split):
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
    rng=random.Random(28071 if split=="exam" else 28011)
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
def pairs(split):
    groups=records(split)
    buckets=[]
    for k in sorted(groups):
        available=sorted(groups[k].items())
        rng=random.Random(28071 if split=="exam" else 28011)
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
def model4(train=False):
    tk,base=neural.v46.tokenizer_and_base({})
    base.config.use_cache=not train
    if train:
        base.gradient_checkpointing_enable()
        base.enable_input_require_grads()
    return tk,PeftModel.from_pretrained(base,str(P4),is_trainable=train).to("cpu")
def train():
    parent_check(); OUT.mkdir(exist_ok=True)
    rows=pairs("train")
    replay=oracle.rows(oracle.LOCK["replay_seed"],oracle.LOCK["replay_count"],"replay")
    old=oracle.legacy()+oracle.frozen_memory(SOURCE)
    torch.manual_seed(28011); torch.set_num_threads(4)
    start=time.monotonic(); tk,m=model4(True); m.train()
    params=[v for n,v in m.named_parameters() if v.requires_grad]
    assert sum(p.numel() for p in params)==270336 and all("lora_" in n for n,p in m.named_parameters() if p.requires_grad)
    optim=torch.optim.AdamW(params,lr=0.0001); losses=[]
    for i in range(128):
        lane=i%4
        row=rows[(i//4*2+lane)%len(rows)] if lane<2 else replay[(i//4)%len(replay)] if lane==2 else old[(i//4)%len(old)]
        _,ids,labels=neural.input_tokens(tk,row["prompt"],row["answer"])
        optim.zero_grad(set_to_none=True)
        loss=m(input_ids=ids,attention_mask=torch.ones_like(ids),labels=labels).loss
        assert bool(torch.isfinite(loss)); loss.backward()
        assert math.isfinite(float(torch.nn.utils.clip_grad_norm_(params,1.0)))
        optim.step(); losses.append(float(loss.detach()))
    dest=OUT/"G5-LAPIS"; m.save_pretrained(dest,safe_serialization=True)
    f=dest/"adapter_model.safetensors"; candidate=sha(f)
    a=load_file(f); b=load_file(P4/"adapter_model.safetensors")
    assert a.keys()==b.keys() and any(not torch.equal(a[k],b[k]) for k in a)
    assert candidate!=SHA4
    write(OUT/"training.json",{"schema":"janus.conductor.r28.training.v1","generation":"G5-LAPIS","parent_sha256":SHA4,"candidate_sha256":candidate,"base_revision":oracle.LOCK["base_model_revision"],"source_sha256":sha(DATA),"source_commit":os.environ["LAPIS_SOURCE_SHA"],"archive_sha256":sha(ARCHIVE),"data_origin":"NATIVE_LAPIS_COMPUTATIONAL_SCORER","train_digest":digest(rows),"train_ids":sorted({i for r in rows for i in r["ids"]}),"steps":128,"trainable_parameters":270336,"losses":losses,"seconds":time.monotonic()-start,"peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"run_id":os.environ["GITHUB_RUN_ID"],"promotion":False})
def exam():
    parent_check(); torch.set_num_threads(4); torch.manual_seed(28071)
    start=time.monotonic()
    t=json.loads((OUT/"training.json").read_text())
    dest=OUT/"G5-LAPIS"
    assert t["parent_sha256"]==SHA4 and t["candidate_sha256"]==sha(dest/"adapter_model.safetensors") and t["source_sha256"]==sha(DATA)
    assert t["archive_sha256"]==sha(ARCHIVE) and t["data_origin"]=="NATIVE_LAPIS_COMPUTATIONAL_SCORER"
    assert t["source_commit"]==os.environ["LAPIS_SOURCE_SHA"] and t["run_id"]==os.environ["GITHUB_RUN_ID"]
    fresh=pairs("exam")
    assert not set(t["train_ids"]) & {i for r in fresh for i in r["ids"]}
    historic=oracle.rows(oracle.LOCK["heldout_seed"],oracle.LOCK["heldout_count"],"heldout")
    old=oracle.legacy()+oracle.frozen_memory(SOURCE)
    cohort=fresh+historic+old
    tk,m=model4()
    with m.disable_adapter(): base=neural.scores(tk,m,cohort)
    m.load_adapter(str(P3),adapter_name="g3",is_trainable=False); m.set_adapter("g3")
    g3=neural.scores(tk,m,cohort)
    m.set_adapter("default"); g4=neural.scores(tk,m,cohort)
    m.load_adapter(str(dest),adapter_name="g5",is_trainable=False); m.set_adapter("g5")
    g5=neural.scores(tk,m,cohort)
    m.set_adapter("default"); rollback=neural.scores(tk,m,cohort)
    restored=all(a["answer"]==b["answer"] and abs(a["loss"]-b["loss"])<0.0001 for a,b in zip(g4,rollback))
    n=len(fresh)
    metrics={}
    for label,scores in (("base",base),("G3",g3),("G4",g4),("G5-LAPIS",g5)):
        metrics[label]={"profile_exact":sum(x["exact"] for x in scores[:n]),"protected_exact":sum(x["exact"] for x in scores[n:]),"profile_nll":sum(x["loss"] for x in scores[:n])/n}
    lost=sum(a["exact"] and not b["exact"] for a,b in zip(g4[n:],g5[n:]))
    local_lost=sum(a["exact"] and not b["exact"] for a,b in zip(g4[:n],g5[:n]))
    gain=metrics["G5-LAPIS"]["profile_exact"]-metrics["G4"]["profile_exact"]
    passed=restored and lost==0 and local_lost==0 and gain>=3 and metrics["G5-LAPIS"]["profile_exact"]>max(metrics["G3"]["profile_exact"],metrics["base"]["profile_exact"])
    report={"schema":"janus.conductor.r28.exam.v1","status":"PASS_SHADOW_PROFILE" if passed else "HOLD","source_sha256":sha(DATA),"source_commit":t["source_commit"],"run_id":t["run_id"],"candidate_sha256":t["candidate_sha256"],"parent_sha256":SHA4,"profile_count":n,"protected_count":len(cohort)-n,"archive_sha256":sha(ARCHIVE),"data_origin":"NATIVE_LAPIS_COMPUTATIONAL_SCORER","holdout_archetypes":sorted(HOLD),"exam_digest":digest(fresh),"metrics":metrics,"profile_gain":gain,"protected_lost":lost,"profile_lost":local_lost,"full_rollback":restored,"seconds":time.monotonic()-start,"peak_rss_kib":resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,"profile_delta_pp":100*gain/n,"canonical_gs_delta":0,"production_promotion":False,"agent_migrations":0,"external_validation":False,"per_task":[{"key":r.get("key"),"base":a,"G3":b,"G4":c,"G5":d} for r,a,b,c,d in zip(cohort,base,g3,g4,g5)]}
    write(OUT/"exam.json",report)
    print(json.dumps({k:v for k,v in report.items() if k!="per_task"},sort_keys=True))
    assert restored,"ROLLBACK_FAILURE"
if __name__=="__main__":
    {"train":train,"exam":exam}[sys.argv[1]]()
