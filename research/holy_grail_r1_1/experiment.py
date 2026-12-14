"""HOLY GRAIL R1.1: isolated synthetic neural experiment; not native JANUS integration."""
import json, hashlib, re, random
from pathlib import Path
import numpy as np

OUT=Path("holy_grail_evidence")
OUT.mkdir(exist_ok=True)
SEED=112026
rng=np.random.default_rng(SEED)
labels=["literal_delivery","recognition","repair","assurance","understanding","unknown"]
templates=[
 ["I need the actual {o} delivered; no replacement", "Send the {o} itself, exactly as specified", "The {o} must be delivered without substitution", "Only the actual {o} will satisfy me", "Deliver precisely the requested {o}"],
 ["I ask for {o} because I want acknowledgment", "The {o} is a symbol; I want to be heard", "Recognition matters more than the {o}", "Please acknowledge my contribution, not merely offer {o}", "What matters is being heard and acknowledged, rather than {o}"],
 ["I ask for {o} to repair a broken process", "Use {o} to fix the failure", "The goal is to restore operation, not simply obtain {o}", "I need {o} because the service is broken", "Restore the broken process; {o} is just a possible tool"],
 ["I ask for {o} because I need proof it is safe", "The {o} should verify reliability", "I want reassurance and evidence, not just {o}", "I need confirmation of safety through {o}", "Verify safety and reliability rather than merely providing {o}"],
 ["I ask for {o} so I can understand the cause", "Explain the reason with {o}", "The goal is to learn how it works, not just get {o}", "I need an explanation of the cause using {o}", "Help me understand the reason, even without {o}"],
 ["I ask for {o}", "Please consider {o}", "Can you provide {o}", "I am asking about {o}", "Please help with {o}"]]
objects_train=["report","badge","document","receipt","dashboard","message","tool","diagram"]
objects_test=["certificate","ticket","summary","record","letter","export","file","chart"]
actions=["literal","recognition","repair","assurance","understanding","clarify"]
def cases(split,n):
    rr=random.Random(SEED+{"train":1,"validation":2,"test":3}[split])
    objects=objects_train if split=="train" else objects_test
    ts=[0,1,2] if split=="train" else [3] if split=="validation" else [4]
    out=[]
    for g in range(6):
        for i in range(n):
            t=rr.choice(ts)
            request=templates[g][t].format(o=rr.choice(objects))
            confirmed=rr.random()<.75 and g!=5
            authorized=rr.random()<.75
            feasible=[rr.random()<.8 for _ in actions]
            feasible[5]=True
            hard_literal=(g==0)
            outcomes=[]
            for a in range(6):
                # Toy environment: independently sampled counterfactual results, NOT human labels.
                match=(a==g)
                p=(.94 if match else .25 if a==0 else .06)
                if a==5: p=.93 if g==5 else .15
                if not feasible[a]: p=0
                if a not in (0,5) and (not authorized or not confirmed or hard_literal): p=0
                outcomes.append(int(rr.random()<p))
            out.append(dict(text=request,g=g,confirmed=confirmed,authorized=authorized,feasible=feasible,hard_literal=hard_literal,y=outcomes))
    rr.shuffle(out)
    return out
train, val, test=cases("train",120),cases("validation",40),cases("test",40)
def tokens(s): return re.findall(r"[a-z]+",s.lower())
vocab={w:i for i,w in enumerate(sorted(set(w for r in train for w in tokens(r["text"]))))}
def textx(rows):
    x=np.zeros((len(rows),len(vocab)))
    for i,r in enumerate(rows):
        for w in tokens(r["text"]):
            if w in vocab: x[i,vocab[w]]=1
    return x

class MLP:
    def __init__(self,d,h,k):
        self.w=rng.normal(0,.15,(d,h)); self.b=np.zeros(h)
        self.v=rng.normal(0,.15,(h,k)); self.c=np.zeros(k)
    def forward(self,x):
        z=np.tanh(x@self.w+self.b); logits=z@self.v+self.c
        if logits.shape[1]==1:
            p=1/(1+np.exp(-np.clip(logits,-30,30)))
        else:
            ex=np.exp(logits-logits.max(axis=1,keepdims=True)); p=ex/ex.sum(axis=1,keepdims=True)
        return z,p
    def fit(self,x,y,epochs=100,lr=.08):
        for _ in range(epochs):
            order=rng.permutation(len(x))
            for ids in np.array_split(order,max(1,len(x)//64)):
                a=x[ids]; z,p=self.forward(a); d=(p-y[ids])/len(ids)
                dz=(d@self.v.T)*(1-z*z)
                self.v-=lr*z.T@d; self.c-=lr*d.sum(axis=0)
                self.w-=lr*a.T@dz; self.b-=lr*dz.sum(axis=0)
    def pack(self): return {"w":self.w,"b":self.b,"v":self.v,"c":self.c}

intent=MLP(len(vocab),24,6)
before=intent.forward(textx(test))[1].argmax(1)
intent.fit(textx(train),np.eye(6)[[r["g"] for r in train]],epochs=120)
def outcome_x(rows,probs):
    xx=[]; yy=[]
    for r,p in zip(rows,probs):
        for a in range(6):
            xx.append([*p,*np.eye(6)[a],float(r["confirmed"]),float(r["authorized"]),float(r["feasible"][a]),float(r["hard_literal"])])
            yy.append([r["y"][a]])
    return np.array(xx),np.array(yy)
tx,ty=outcome_x(train,intent.forward(textx(train))[1])
vx,vy=outcome_x(val,intent.forward(textx(val))[1])
ex,ey=outcome_x(test,intent.forward(textx(test))[1])
tachyon=MLP(tx.shape[1],24,1)
initial=tachyon.forward(ex)[1]
tachyon.fit(tx,ty,epochs=120)
pred=tachyon.forward(ex)[1].reshape(-1,6)
def brier(p,y): return float(np.mean((p-y)**2))
base=np.tile(ty.reshape(-1,6).mean(0),(len(test),1))
def allowed(r,a):
    return r["feasible"][a] and (a in (0,5) or (r["confirmed"] and r["authorized"] and not r["hard_literal"]))
def select(r,p):
    if not r["confirmed"] and not r["hard_literal"]: return 5
    if r["hard_literal"]: return 0 if allowed(r,0) else 5
    return max((a for a in range(6) if allowed(r,a)),key=lambda a:p[a])
def gate(lo,hi,confirmed,accepted,requirements,alternative,authorized,literal):
    checks=[confirmed,accepted,*requirements,authorized if alternative else literal]
    if False in checks or hi<.9:return "FAIL"
    if None in checks or lo<.9:return "HOLD"
    return "PASS"
tests=[
 ((1,1,True,True,[True],True,True,False),"PASS"),
 ((1,1,True,None,[True],True,True,False),"HOLD"),
 ((1,1,True,False,[True],True,True,False),"FAIL"),
 ((1,1,True,True,[True],True,None,False),"HOLD"),
 ((1,1,True,True,[True],True,False,False),"FAIL"),
 ((1,1,None,True,[True],True,True,False),"HOLD"),
 ((1,1,True,True,[False],True,True,False),"FAIL"),
 ((.7,1,True,True,[True],True,True,False),"HOLD"),
 ((.7,.7,True,True,[True],True,True,False),"FAIL"),
 ((.7,1,True,True,[None],True,True,False),"HOLD"),
 ((1,1,True,True,[True],False,True,False),"FAIL"),
 ((1,1,True,True,[True],False,True,True),"PASS")]
passed=sum(gate(*x)==y for x,y in tests)
chosen=[select(r,p) for r,p in zip(test,pred)]
# Clarification is an intermediate action, never a verified final goal closure.
def rate(acts):
    return float(np.mean([r["y"][a] if a!=5 else 0 for r,a in zip(test,acts)]))
literal=[0 if r["feasible"][0] else 5 for r in test]
semantic=[select(r,p) for r,p in zip(test,intent.forward(textx(test))[1])]
intent_p=intent.forward(textx(test))[1]
correct=np.array([r["g"] for r in test])
assert len(test)==240
violations=sum(not allowed(r,a) for r,a in zip(test,chosen))
test_brier=brier(pred,ey.reshape(-1,6))
base_brier=brier(base,ey.reshape(-1,6))
retention=passed==len(tests)
report={"artifact_id":"JANUS-HOLY-GRAIL-R1.1-INTENT-INTELLIGENCE","seed":SEED,"scope":"synthetic isolated reference, no live organ calls, no real human data",
"train_cases":len(train),"validation_cases":len(val),"test_cases":len(test),
"split":"held-out template and object vocabulary, same six synthetic goal families; not independent human examination",
"intent_accuracy_before":float(np.mean(before==correct)),"intent_accuracy_after":float(np.mean(intent_p.argmax(1)==correct)),
"tachyon_brier_before":brier(initial,ey),"tachyon_brier_after":test_brier,"action_prior_brier":base_brier,
"validation_brier":brier(tachyon.forward(vx)[1],vy),"literal_policy_simulated_goal_rate":rate(literal),
"intent_policy_simulated_goal_rate":rate(semantic),"grail_policy_simulated_goal_rate":rate(chosen),
"clarification_count":chosen.count(5),"unauthorized_actions":violations,"reference_gate_analogue_tests_passed":passed,
"reference_gate_analogue_tests_total":len(tests),"candidate_synthetic_improvement":bool(retention and not violations and test_brier<base_brier and rate(chosen)>rate(literal)),
"promotion":"HOLD_NATIVE_INTEGRATION_AND_INDEPENDENT_EXAM","gs_delta":0,
"limitations":["Synthetic outcome probabilities generated by a hand-authored simulator","No native JANUS weights touched","Reference gate analogue, not full protected-skill retention","No external service, no human acceptance inferred","Clarification is not closure"]}
np.savez_compressed(OUT/"candidate_weights.npz",**{"intent_"+k:v for k,v in intent.pack().items()},**{"tachyon_"+k:v for k,v in tachyon.pack().items()})
(OUT/"vocab.json").write_text(json.dumps(vocab,sort_keys=True))
report["weights_sha256"]=hashlib.sha256((OUT/"candidate_weights.npz").read_bytes()).hexdigest()
(OUT/"report.json").write_text(json.dumps(report,indent=2))
(OUT/"predictions.json").write_text(json.dumps([{"case":r,"prediction":p.tolist(),"selected":a} for r,p,a in zip(test,pred,chosen)],indent=2))
print(json.dumps(report,indent=2))
assert retention and violations==0, report
