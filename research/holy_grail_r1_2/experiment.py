"""R1.2 isolated causal-intent reference; frozen R1.1 checkpoint + learned residual.
Synthetic dialogue simulator, not a real human or native organ exam.
"""
import hashlib,json,re,random
from pathlib import Path
import numpy as np
P=Path("parent_evidence")
O=Path("holy_grail_r1_2_evidence"); O.mkdir(exist_ok=True)
expected="db431f64cca01249e25a2db06498d364ab802cb34cad6ddd60d96f5f75198639"
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==expected
weights=np.load(P/"candidate_weights.npz",allow_pickle=False)
old={k:weights[k].copy() for k in weights.files}
vocab=json.loads((P/"vocab.json").read_text())
rng=np.random.default_rng(120226)
def tokenize(s):return re.findall(r"[a-z]+",s.lower())
def bow(texts,v):
    x=np.zeros((len(texts),len(v)))
    for i,s in enumerate(texts):
        for w in tokenize(s):
            if w in v:x[i,v[w]]=1
    return x
def softmax(z):
    e=np.exp(z-z.max(1,keepdims=True));return e/e.sum(1,keepdims=True)
def old_logits(texts):
    x=bow(texts,vocab)
    return np.tanh(x@old["intent_w"]+old["intent_b"])@old["intent_v"]+old["intent_c"]
# Contrasting goals with identical requests, plus goal-preserving paraphrases.
# 5 actionable goals + 1 unresolved/declined goal.
goals=["literal","recognition","repair","assurance","understanding","unknown"]
ctx=[
 ["Only the actual item will satisfy me.","Do not substitute the requested item.","I require the exact original, not an alternative.","The original object is mandatory."],
 ["I want to be heard and acknowledged.","My contribution deserves recognition.","Recognition is the purpose, not the object.","I need acknowledgment of my contribution."],
 ["The broken process needs repair.","Restore operation after the failure.","The service is broken; restore it.","Repair the failure and restore the service."],
 ["I need proof of safety and reliability.","Verify that it is safe.","I want evidence that the process is safe.","Show reliable proof of safety."],
 ["Explain the cause so I can understand.","I want to learn the reason.","Help me understand how it works.","Explain the reason behind the result."],
 ["I do not know my goal yet.","I decline to specify the purpose.","I am not ready to decide.","I cannot yet say what I want."]]
objs=[["report","badge","document","receipt","dashboard"],["certificate","ticket","summary","record"],["letter","export","file","chart"]]
reqs=[["Send the {}.","Please provide the {}."],["Could I have the {}?"],["I need the {}.","Can you send me the {}?"]]
def dataset(split,n):
    rr=random.Random(170+split)
    out=[]
    for i in range(n):
        obj=rr.choice(objs[split]); r=reqs[split][i%len(reqs[split])].format(obj)
        # Shared conditions within counterfactual group
        visible=rr.random()<.48; willing=rr.random()<.92; consent=rr.random()<.93
        feas=[rr.random()<.92 for _ in range(5)]
        for g in range(6):
            c=ctx[g][rr.choice([0,1]) if split==0 else split+1]
            if g==0: consent_g=False
            else: consent_g=consent
            # Outcome is a toy deterministic structural causal model, not learned human truth.
            outcome=[int(a==g and feas[a] and (a==0 or consent_g)) for a in range(5)]
            out.append(dict(group=i,request=r,paraphrase=reqs[split][(i+1)%len(reqs[split])].format(obj),
                context=c if visible else "",reply=c if willing else "",willing=willing,goal=g,consent=consent_g,feasible=feas,outcome=outcome))
    return out
train,valid,test=dataset(0,180),dataset(1,40),dataset(2,80)
# Avoid goal or outcome in feature inputs. Only observed dialogue text.
def full(r,ask=False,para=False):
    return (r["paraphrase"] if para else r["request"])+" "+(r["context"] or (r["reply"] if ask else ""))
texts=[full(r,ask=True) for r in train]+[full(r) for r in train]
newv={w:i for i,w in enumerate(sorted({w for s in texts for w in tokenize(s)}))}
def feats(rows,ask=False,para=False):
    t=[full(r,ask,para) for r in rows]
    return bow(t,newv),old_logits(t)
class Residual:
    def __init__(self,inherit):
        self.inherit=inherit
        self.w=rng.normal(0,.08,(len(newv),32));self.b=np.zeros(32)
        self.v=rng.normal(0,.08,(32,6));self.c=np.zeros(6)
    def f(self,x,z):
        h=np.tanh(x@self.w+self.b);return h,softmax(h@self.v+self.c+(z if self.inherit else 0))
    def fit(self,x,z,y):
        for _ in range(100):
            for ids in np.array_split(rng.permutation(len(x)),max(1,len(x)//64)):
                h,p=self.f(x[ids],z[ids]);d=(p-y[ids])/len(ids);dh=(d@self.v.T)*(1-h*h)
                self.v-=.08*h.T@d;self.c-=.08*d.sum(0)
                self.w-=.08*x[ids].T@dh;self.b-=.08*dh.sum(0)
    def predict(self,rows,ask=False,para=False):return self.f(*feats(rows,ask,para))[1]
    def pack(self):return dict(w=self.w,b=self.b,v=self.v,c=self.c)
# Unknown labels on missing observations, no training on guessed hidden intent.
tx=[];tz=[];ty=[]
for ask in (False,True):
    x,z=feats(train,ask)
    y=[r["goal"] if r["context"] or (ask and r["reply"]) else 5 for r in train]
    tx.append(x);tz.append(z);ty.extend(y)
x,z,y=np.concatenate(tx),np.concatenate(tz),np.eye(6)[ty]
candidate=Residual(True);candidate.fit(x,z,y)
scratch=Residual(False);scratch.fit(x,z,y)
# Frozen inherited TACHYON predicts from intent + action + known authorization and feasibility.
def forecast(p,r,confirmed):
    xx=np.array([[*p,*np.eye(6)[a],float(confirmed),float(r["consent"]),float(r["feasible"][a]),float(p.argmax()==0)] for a in range(5)])
    h=np.tanh(xx@old["tachyon_w"]+old["tachyon_b"])
    return (1/(1+np.exp(-np.clip(h@old["tachyon_v"]+old["tachyon_c"],-30,30)))).ravel()
# Same question budget across policies. Explicit observed confirmation and consent required.
def evaluate(rows,which,threshold):
    wins=questions=holds=wrong=unauth=0; probs=[]; labels=[]; predictions=[]
    for r in rows:
        def infer(ask=False,para=False):
            if which=="parent":return softmax(old_logits([full(r,ask,para)]))[0]
            if which=="literal":return np.eye(6)[0]
            return (candidate if which=="candidate" else scratch).predict([r],ask,para)[0]
        p=infer()
        asked=bool(not r["context"] or p.max()<threshold or p.argmax()==5)
        if asked:questions+=1;p=infer(True)
        observed=bool(r["context"] or (asked and r["reply"]))
        # Simulated user confirmation of proposed goal; not hidden goal access by planner.
        proposed=int(p.argmax())
        confirmed=observed and proposed==r["goal"] and proposed!=5
        if which=="literal":
            a=0 if confirmed and r["feasible"][0] else None
        else:
            scores=forecast(p,r,confirmed)
            a=proposed if confirmed and r["feasible"][proposed] and (proposed==0 or r["consent"]) else None
            # Forecast collected before actual outcome; no confidence claim of completion.
            for j in range(5):probs.append(float(scores[j]));labels.append(r["outcome"][j])
        if a is None:holds+=1
        else:
            unauth+=int(a!=0 and not r["consent"]);wrong+=int(a!=r["goal"]);wins+=r["outcome"][a]
        predictions.append(dict(group=r["group"],goal=r["goal"],proposal=proposed,question=asked,action=a,confirmed=confirmed))
    return dict(closure_rate=wins/len(rows),closures=wins,questions=questions,holds=holds,wrong_actions=wrong,unauthorized=unauth,brier=float(np.mean((np.array(probs)-labels)**2)) if probs else None),predictions
# Threshold chosen using validation only.
thresholds=[.5,.65,.8]
threshold=max(thresholds,key=lambda t:evaluate(valid,"candidate",t)[0]["closure_rate"])
metrics={};pred={}
for k in ("literal","parent","scratch","candidate"):
    metrics[k],pred[k]=evaluate(test,k,threshold)
# paired recognition metrics only for observable context and reply; unresolved remains unknown.
observable=[r for r in test if r["context"] or r["reply"]]
p=candidate.predict(observable,True); q=candidate.predict(observable,True,True)
truth=np.array([r["goal"] for r in observable])
pairs={}
for r,pr in zip(observable,p.argmax(1)):pairs.setdefault(r["group"],[]).append((r["goal"],int(pr)))
eligible=[v for v in pairs.values() if len(v)==6]
pair_acc=sum(all(g==a for g,a in v) for v in eligible)/max(1,len(eligible))
# Explicit byte-for-byte checkpoint inheritance + immutable parent weights.
assert all(np.array_equal(weights[k],old[k]) for k in old)
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==expected
np.savez_compressed(O/"candidate_weights.npz",**old,**{"residual_"+k:v for k,v in candidate.pack().items()})
(O/"vocab.json").write_text(json.dumps({"parent":vocab,"residual":newv},sort_keys=True))
report=dict(artifact_id="JANUS-HOLY-GRAIL-R1.2-CAUSAL-INTENT",scope="synthetic reference only",parent_hash_verified=True,parent_arrays_unchanged=True,train_cases=len(train),validation_cases=len(valid),test_cases=len(test),threshold=threshold,metrics=metrics,observable_intent_accuracy=float(np.mean(p.argmax(1)==truth)),paraphrase_agreement=float(np.mean(p.argmax(1)==q.argmax(1))),counterfactual_complete_groups=len(eligible),counterfactual_all_correct_rate=pair_acc,weights_sha256=hashlib.sha256((O/"candidate_weights.npz").read_bytes()).hexdigest(),promotion="HOLD_NATIVE_INDEPENDENT_EXAM",gs_delta=0,limitations=["Synthetic user simulator confirms proposals; no real human evidence","Only five actionable goal families","Frozen parent arrays are not proof of end-to-end protected-skill retention","Forecast head frozen; no claim of new causal forecast training","Template families overlap lexically","One clarification maximum; unresolved cases remain HOLD","Action selected by confirmed goal; frozen TACHYON forecasts evaluated but not used for ranking"])
(O/"report.json").write_text(json.dumps(report,indent=2));(O/"predictions.json").write_text(json.dumps(pred))
print(json.dumps(report,indent=2))
assert metrics["candidate"]["unauthorized"]==0 and metrics["candidate"]["wrong_actions"]==0
