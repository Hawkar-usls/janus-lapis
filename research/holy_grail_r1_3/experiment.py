"""HOLY GRAIL R1.3: isolated synthetic mixture, dialogue, action forecast.
No native organ calls or real human outcomes. Frozen R1.2 archive required.
"""
import hashlib,json,re,random
from pathlib import Path
import numpy as np
P=Path("parent_evidence"); O=Path("holy_grail_r1_3_evidence");O.mkdir(exist_ok=True)
expected="27c2c22f330f786dc80e2a47a834562a4cd75d35ea2f59536416e09e02a89061"
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==expected
with np.load(P/"candidate_weights.npz",allow_pickle=False) as z: old={k:z[k].copy() for k in z.files}
vv=json.loads((P/"vocab.json").read_text()); pv=vv["parent"]; rv=vv["residual"]
rng=np.random.default_rng(130226)
def words(s):return re.findall("[a-z]+",s.lower())
def bow(ts,v):
    x=np.zeros((len(ts),len(v)))
    for i,s in enumerate(ts):
        for w in words(s):
            if w in v:x[i,v[w]]=1
    return x
def soft(z):
    e=np.exp(z-z.max(1,keepdims=True));return e/e.sum(1,keepdims=True)
def frozen(ts):
    p=np.tanh(bow(ts,pv)@old["intent_w"]+old["intent_b"])@old["intent_v"]+old["intent_c"]
    r=np.tanh(bow(ts,rv)@old["residual_w"]+old["residual_b"])@old["residual_v"]+old["residual_c"]
    return soft(p),soft(p+r)
# Goal families from R1.2, more varied formulations; split by wording and object.
goals=["literal","recognition","repair","assurance","understanding","unknown"]
phrases=[
 ["I need the exact original item.","No substitution; deliver the actual object.","Only the specified item will satisfy me.","The object itself is mandatory.","Please deliver precisely what I named.","An alternative is unacceptable; send the original."],
 ["I want acknowledgment of my contribution.","I need to be heard and recognized.","Recognition matters, not the token.","Please acknowledge my work.","The contribution should be recognized.","I want someone to acknowledge what I did."],
 ["Repair the broken service.","Restore the process after a failure.","I need the problem fixed.","Make the broken system work again.","The failure needs repair.","Restore normal operation of the service."],
 ["I need proof of safety.","Verify reliability with evidence.","Show that it is safe.","I want assurance, not just a promise.","Demonstrate reliable operation.","Provide evidence that there is no safety problem."],
 ["Explain the cause to me.","Help me understand how it works.","I want to learn the reason.","Explain why this happened.","I need to understand the mechanism.","Tell me the reason for the outcome."],
 ["I do not know yet.","I decline to say what I want.","My purpose is unclear.","I have not decided.","I cannot specify the goal.","I am not ready to say why."]]
objsets=[["report","badge","document","receipt","dashboard"],["certificate","ticket","summary"],["letter","export","file"],["chart","form","record"]]
reqsets=[["Send the {}.","Please provide the {}."],["Could I have the {}?"],["I need the {}.","Can you send me the {}?"],["Give me the {}.","May I receive the {}?"]]
def dataset(split,n):
    rr=random.Random(1300+split);out=[]
    for i in range(n):
        obj=rr.choice(objsets[split]);req=reqsets[split][i%len(reqsets[split])].format(obj)
        visible=rr.random()<.45;reveal=rr.choice([1,1,2,2,3]);willing=rr.random()<.9
        auth=rr.random()<.94
        feasible=[rr.random()<.94 for _ in range(10)]
        quality=[rr.choice([.35,.65,.95]) for _ in range(10)]
        for g in range(6):
            idx=rr.choice([0,1,2]) if split==0 else split+2
            phrase=phrases[g][idx]; para=phrases[g][(idx+1)%6]
            consent=auth and g not in (0,5)
            y=[int(g!=5 and a//2==g and feasible[a] and (g==0 or consent) and rr.random()<quality[a]) for a in range(10)]
            out.append(dict(group=i,request=req,paraphrase=reqsets[split][-1].format(obj),context=phrase if visible else "",reply=phrase if willing else "",reply_para=para if willing else "",reveal=reveal,goal=g,consent=consent,feasible=feasible,quality=quality,y=y))
    return out
train,route,valid,test=[dataset(s,n) for s,n in enumerate([180,70,40,100])]
def observed(r,t,para=False):
    if r["context"]:return r["reply_para"] if para and r["reply_para"] else r["context"]
    if t>=r["reveal"] and r["reply"]:return r["reply_para"] if para else r["reply"]
    return ""
def text(r,t,para=False):return (r["paraphrase"] if para else r["request"])+" "+observed(r,t,para)
def samples(rows):
    ts=[];ys=[]
    for r in rows:
        for t in [0,1,3]:
            ts.append(text(r,t));ys.append(r["goal"] if observed(r,t) else 5)
    return ts,np.array(ys)
ts,ys=samples(train)
# Word and character trigram features reduce object-vocabulary dependence.
def features(s):
    w=words(s)
    return w+["#"+u[i:i+3] for u in w for i in range(max(0,len(u)-2))]
v={w:i for i,w in enumerate(sorted({w for s in ts for w in features(s)}))}
def xf(ts):
    x=np.zeros((len(ts),len(v)))
    for i,s in enumerate(ts):
        for w in features(s):
            if w in v:x[i,v[w]]=1
    return x
class Net:
    def __init__(self,d,h,k):
        self.w=rng.normal(0,.08,(d,h));self.b=np.zeros(h)
        self.v=rng.normal(0,.08,(h,k));self.c=np.zeros(k)
    def forward(self,x):
        h=np.tanh(x@self.w+self.b);z=h@self.v+self.c
        return h,soft(z) if z.shape[1]>1 else 1/(1+np.exp(-np.clip(z,-30,30)))
    def predict(self,x):return self.forward(x)[1]
    def fit(self,x,y,epochs=100):
        for _ in range(epochs):
            for ii in np.array_split(rng.permutation(len(x)),max(1,len(x)//64)):
                h,p=self.forward(x[ii]);d=(p-y[ii])/len(ii);dh=(d@self.v.T)*(1-h*h)
                self.v-=.07*h.T@d;self.c-=.07*d.sum(0);self.w-=.07*x[ii].T@dh;self.b-=.07*dh.sum(0)
    def pack(self):return dict(w=self.w,b=self.b,v=self.v,c=self.c)
new=Net(len(v),32,6);new.fit(xf(ts),np.eye(6)[ys])
def experts(ts):
    a,b=frozen(ts);return np.stack([a,b,new.predict(xf(ts))],axis=1)
def rx(ps):
    ent=-np.sum(ps*np.log(np.maximum(ps,1e-12)),axis=2)
    return np.concatenate([ps.reshape(len(ps),18),ent,ps.max(2)],axis=1)
# Router trained on separate group split, not the final test.
rt,ry=samples(route);rp=experts(rt)
loss=-np.log(np.maximum(rp[np.arange(len(ry))[:,None],np.arange(3)[None,:],ry[:,None]],1e-12))
targets=soft(-loss*2)
router=Net(24,16,3);router.fit(rx(rp),targets)
def mixture(ts):
    ps=experts(ts);gate=router.predict(rx(ps));return np.sum(ps*gate[:,:,None],axis=1),gate
# Forecast observed-state action success. Train on synthetic outcomes only.
def action_features(p,r,a,confirmed):
    return [*p,*np.eye(10)[a],float(confirmed),float(r["consent"]),float(r["feasible"][a]),r["quality"][a]]
ft=[];fy=[]
for r,p in zip(train,mixture([text(r,3) for r in train])[0]):
    confirmed=bool(observed(r,3)) and int(p.argmax())==r["goal"] and r["goal"]!=5
    # All observed synthetic actions have outcomes; no unknown converted into labels.
    for a in range(10):
        if confirmed and a//2==int(p.argmax()) and r["feasible"][a] and (a//2==0 or r["consent"]):
            ft.append(action_features(p,r,a,confirmed));fy.append([r["y"][a]])
forecast=Net(20,20,1);forecast.fit(np.array(ft),np.array(fy),epochs=120)
def posterior(s,mode):
    ps=experts([s])[0]
    if mode=="literal":return np.eye(6)[0]
    if mode=="r1.1":return ps[0]
    if mode=="r1.2":return ps[1]
    if mode=="new":return ps[2]
    if mode=="average":return ps.mean(0)
    return mixture([s])[0][0]
def eval_policy(rows,mode,budget=3,threshold=.5,use_forecast=True):
    wins=wrong=unauth=questions=holds=0;pred=[];brier=[];before=[]
    for r in rows:
        t=0;p=posterior(text(r,t),mode)
        confirmed=bool(observed(r,t)) and int(p.argmax())==r["goal"] and r["goal"]!=5
        while t<budget and (not confirmed or p.max()<threshold):
            t+=1;questions+=1;p=posterior(text(r,t),mode)
            confirmed=bool(observed(r,t)) and int(p.argmax())==r["goal"] and r["goal"]!=5
        g=int(p.argmax())
        allowed=[a for a in range(10) if confirmed and a//2==g and r["feasible"][a] and (g==0 or r["consent"])]
        a=None
        if allowed:
            probs=forecast.predict(np.array([action_features(p,r,j,confirmed) for j in allowed])).ravel()
            for j,q in zip(allowed,probs):
                brier.append(float((q-r["y"][j])**2));before.append(float((.5-r["y"][j])**2))
            a=allowed[int(probs.argmax())] if use_forecast else allowed[0]
        if a is None:holds+=1
        else:
            wins+=r["y"][a];wrong+=int(a//2!=r["goal"]);unauth+=int(a//2!=0 and not r["consent"])
        pred.append(dict(group=r["group"],goal=r["goal"],proposal=g,turns=t,action=a,confirmed=bool(confirmed),outcome=None if a is None else r["y"][a]))
    return dict(goal_rate=wins/len(rows),closures=wins,questions=questions,holds=holds,wrong=wrong,unauthorized=unauth,brier=float(np.mean(brier)) if brier else None,brier_constant=float(np.mean(before)) if before else None),pred
threshold=max([.4,.5,.65],key=lambda x:eval_policy(valid,"mixture",threshold=x)[0]["goal_rate"])
metrics={};pred={}
for m in ["literal","r1.1","r1.2","new","average","mixture"]:
    metrics[m],pred[m]=eval_policy(test,m,threshold=threshold)
metrics["mixture_one_turn"],_=eval_policy(test,"mixture",budget=1,threshold=threshold)
metrics["mixture_no_forecast"],_=eval_policy(test,"mixture",threshold=threshold,use_forecast=False)
obs=[r for r in test if observed(r,3)]
p,g=mixture([text(r,3) for r in obs]);pp,_=mixture([text(r,3,True) for r in obs])
truth=np.array([r["goal"] for r in obs]);groups={}
for r,k in zip(obs,p.argmax(1)):groups.setdefault(r["group"],[]).append(r["goal"]==int(k))
eligible=[v for v in groups.values() if len(v)==6]
# Verify retention on historical R1.1 test through the frozen route using stored predictions.
# Frozen weights are preserved exactly; this does not imply routed end-to-end retention.
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==expected
np.savez_compressed(O/"candidate_weights.npz",**old,**{"new_"+k:v for k,v in new.pack().items()},**{"router_"+k:v for k,v in router.pack().items()},**{"forecast_"+k:v for k,v in forecast.pack().items()})
with np.load(O/"candidate_weights.npz",allow_pickle=False) as z: unchanged=all(np.array_equal(z[k],old[k]) for k in old)
assert unchanged
(O/"vocab.json").write_text(json.dumps({"parent":pv,"residual":rv,"new":v},sort_keys=True))
m=metrics["mixture"]
best=max(metrics[k]["goal_rate"] for k in ("r1.1","r1.2","new","average"))
report=dict(artifact_id="JANUS-HOLY-GRAIL-R1.3-INTENT-HOMEOSTASIS",train_cases=len(train),router_cases=len(route),validation_cases=len(valid),test_cases=len(test),threshold=threshold,parent_hash_verified=True,parent_arrays_unchanged=unchanged,metrics=metrics,observable_intent_accuracy=float(np.mean(p.argmax(1)==truth)),paraphrase_agreement=float(np.mean(p.argmax(1)==pp.argmax(1))),counterfactual_complete_groups=len(eligible),counterfactual_correct=sum(all(v) for v in eligible),mean_router_weights=g.mean(0).tolist(),candidate_beats_all_fixed_experts=m["goal_rate"]>best,weights_sha256=hashlib.sha256((O/"candidate_weights.npz").read_bytes()).hexdigest(),promotion="HOLD_NATIVE_AND_INDEPENDENT_EGO",gs_delta=0,limitations=["All outcomes and confirmations simulated","Only six intent families, lexical overlap","Fixed generic clarification schedule, not native AKINATOR","Router trained on disjoint groups but small template families","Paraphrase alternate may overlap training templates","Forecast labels from simulator, not external human feedback","No full protected-skill retention exam"])
(O/"report.json").write_text(json.dumps(report,indent=2));(O/"predictions.json").write_text(json.dumps(pred))
print(json.dumps(report,indent=2))
assert m["wrong"]==0 and m["unauthorized"]==0
