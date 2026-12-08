"""R1.5: compositional question generator and learned question-value network.
Synthetic reference only; not native VOICE or AKINATOR. Preserve parent weights.
"""
import hashlib,json,re
from pathlib import Path
import numpy as np
P=Path("parent_evidence");O=Path("holy_grail_r1_5_evidence");O.mkdir(exist_ok=True)
EXPECTED="a5f124889215e77b7293018f595275f00db71debd0518b81a5d8ababc41c23fa"
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==EXPECTED
with np.load(P/"candidate_weights.npz",allow_pickle=False) as z: old={k:z[k].copy() for k in z.files}
voc=json.loads((P/"vocab.json").read_text());rng=np.random.default_rng(150226)
G=6;A=10;M=3;OPEN=0
names=["delivery of the exact item","recognition of your contribution","repair of the failed process","evidence of safety","understanding of the cause"]
# Generate every nonempty proper subset of five actionable goals.
MASKS=list(range(1,31));ALL=[OPEN]+MASKS
# Explicitly reserve several semantic partitions from BOTH training procedures.
HELD={3,5,9,10,17,18,20,24,11,21}
TRAIN=[q for q in ALL if q not in HELD]
FIXED=[1,2,4,8,16,12,0,30] # matches R1.4 semantic bank
assert not HELD.intersection(FIXED)
def mask(q):return np.array([(q>>i)&1 for i in range(5)],float)
def render(q,obj,style):
    if q==OPEN:return f"What outcome would make the {obj} request worthwhile?"
    s=" or ".join(names[i] for i in range(5) if (q>>i)&1)
    if style==0:return f"Is your main goal {s}?"
    return f"Regarding the {obj}, would {s} be your primary purpose?"
def soft(z):
    z=np.asarray(z);e=np.exp(z-z.max(axis=-1,keepdims=True));return e/e.sum(axis=-1,keepdims=True)
def response(g,q,m,shift=False):
    # Response uncertainty and refusal depend on observable synthetic mode and complexity.
    p=np.zeros(A);size=int(mask(q).sum())
    decline=[.025,.08,.16][m]+(.025 if shift else 0)+(.018*max(0,size-2))
    unknown=[.06,.14,.24][m]+(.035 if shift else 0)
    p[3]=decline;p[2]=unknown;remain=1-decline-unknown
    if q==OPEN:
        direct=[.78,.49,.19][m]-(.04 if shift else 0)
        p[4+g]=remain*direct;p[2]+=remain*(1-direct)
    elif g==5:p[2]+=remain
    else:
        correct=int(bool(q&(1<<g)));acc=[.96,.88,.79][m]-(.035 if shift else 0)-.02*max(0,size-2)
        p[correct]=remain*acc;p[1-correct]=remain*(1-acc)
    return p
class Net:
    def __init__(self,d,h,k,reg=False):
        self.reg=reg;self.w=rng.normal(0,.08,(d,h));self.b=np.zeros(h);self.v=rng.normal(0,.08,(h,k));self.c=np.zeros(k)
    def forward(self,x):
        h=np.tanh(x@self.w+self.b);z=h@self.v+self.c
        return h, (1/(1+np.exp(-np.clip(z,-30,30))) if self.reg else soft(z))
    def predict(self,x):return self.forward(x)[1]
    def fit(self,x,y,epochs=90):
        for _ in range(epochs):
            for ii in np.array_split(rng.permutation(len(x)),max(1,len(x)//128)):
                h,p=self.forward(x[ii]);d=(p-y[ii])/len(ii)
                # BCE for soft value targets; CE for categorical outcomes.
                dh=(d@self.v.T)*(1-h*h)
                self.v-=.08*h.T@d;self.c-=.08*d.sum(0);self.w-=.08*x[ii].T@dh;self.b-=.08*dh.sum(0)
    def pack(self):return dict(w=self.w,b=self.b,v=self.v,c=self.c)
def rf(g,q,m):
    # Compositional interaction explicitly represented, not a one-hot question ID.
    return np.r_[np.eye(G)[g],mask(q),float(q==0),np.eye(M)[m],float(g<5 and bool(q&(1<<g)))]
rr=np.random.default_rng(1501);xx=[];yy=[]
for g in range(G):
    for q in TRAIN:
        for m in range(M):
            for a in rr.choice(A,60,p=response(g,q,m)):
                xx.append(rf(g,q,m));yy.append(a)
rn=Net(16,32,A);rn.fit(np.array(xx),np.eye(A)[yy])
L=np.zeros((M,32,G,A))
for m in range(M):
    for q in ALL:L[m,q]=rn.predict(np.array([rf(g,q,m) for g in range(G)]))
def dense(x,k):return np.tanh(x@old[k+"_w"]+old[k+"_b"])@old[k+"_v"]+old[k+"_c"]
def old_likelihood(m,q):
    idx=FIXED.index(q)
    return soft(dense(np.array([np.r_[np.eye(G)[g],np.eye(8)[idx],np.eye(M)[m]] for g in range(G)]),"response"))
Lold=np.zeros_like(L)
for m in range(M):
    for q in FIXED:Lold[m,q]=old_likelihood(m,q)
def bow(s,v,new=False):
    w=re.findall("[a-z]+",s.lower())
    if new:w=w+["#"+u[i:i+3] for u in w for i in range(max(0,len(u)-2))]
    x=np.zeros((1,len(v)))
    for k in w:
        if k in v:x[0,v[k]]=1
    return x
def prior(s):
    z=dense(bow(s,voc["parent"]),"intent");r=dense(bow(s,voc["residual"]),"residual")
    n=dense(bow(s,voc["new"],True),"new");ps=np.stack([soft(z)[0],soft(z+r)[0],soft(n)[0]])
    ent=-np.sum(ps*np.log(np.maximum(ps,1e-12)),axis=1)
    gate=soft(dense(np.r_[ps.ravel(),ent,ps.max(1)][None,:],"router"))[0]
    return .55*(ps*gate[:,None]).sum(0)+.45/G
def posterior(p,m,q,lik=L):
    joint=p[:,None]*lik[m,q];mass=joint.sum(0)
    return mass,(joint/np.maximum(mass,1e-12)[None,:]).T
def utility(p,m,q,lik=L):
    mass,post=posterior(p,m,q,lik)
    # Refusal terminates with the prior belief unchanged.
    post[3]=p
    return float(mass@post.max(1))
def vf(p,m,q):
    return np.r_[p,mask(q),float(q==0),np.eye(M)[m],float(np.sum(p[:5]*mask(q)))]
# Distill expected decision value into learned weights on training masks only.
# Training beliefs are random, not final test cases.
xxv=[];yyv=[]
for i in range(2200):
    p=rr.dirichlet(np.full(G,rr.choice([.3,1.,3.])));m=int(rr.integers(M))
    for q in rr.choice(TRAIN,5,replace=False):
        xxv.append(vf(p,m,int(q)));yyv.append([utility(p,m,int(q))])
vn=Net(16,24,1,True);vn.fit(np.array(xxv),np.array(yyv))
contexts=["I require the original.","I want acknowledgment.","The process is broken.","I need proof.","Explain the reason.","I am not sure what I want."]
def cases(seed,n,shift):
    rr=np.random.default_rng(seed);out=[]
    for i in range(n):
        m=i%M;obj=["invoice","certificate","patch","audit","diagram"][i%5];visible=rr.random()<.25
        for g in range(G):
            s="Please provide the "+obj+". "+(contexts[g] if visible else "")
            answers={q:int(rr.choice(A,p=response(g,q,m,shift))) for q in ALL}
            out.append(dict(group=i,g=g,m=m,text=s,obj=obj,answers=answers,consent=bool(rr.random()<.95)))
    return out
valid=cases(1502,30,False);test=cases(1503,120,True)
def eval_policy(rows,mode,threshold=.90):
    rr=np.random.default_rng(1504);correct=known=unknown=closure=questions=refusals=wrong=unauth=repeats=novel=0
    groups={};logs=[];novel_text=set();brier=[]
    for r in rows:
        p=prior(r["text"]);g,m=r["g"],r["m"];asked=[];refused=False
        lik=Lold if mode=="parent_fixed" else L
        bank=FIXED if mode in ("parent_fixed","fixed_analytic","fixed_learned") else ALL
        while len(asked)<3 and p.max()<threshold:
            avail=[q for q in bank if q not in asked]
            if mode=="random":q=int(rr.choice(avail))
            elif mode in ("learned","fixed_learned"):
                values=vn.predict(np.array([vf(p,m,q) for q in avail])).ravel()
                q=avail[int(np.argmax(values))]
            else:q=max(avail,key=lambda q:utility(p,m,q,lik))
            mass,post=posterior(p,m,q,lik);a=r["answers"][q]
            brier.append(float(np.sum((mass-np.eye(A)[a])**2)))
            repeats+=int(q in asked);asked.append(q);questions+=1
            if q in HELD:
                novel+=1;novel_text.add(render(q,r["obj"],1))
            if a==3:refused=True;refusals+=1;break
            p=post[a]
        proposal=int(p.argmax());ok=proposal==g;correct+=int(ok);known+=int(ok and g!=5);unknown+=int(ok and g==5)
        groups.setdefault(r["group"],[]).append(bool(ok))
        # Final yes/no confirmation simulator is shared across policies; no goal attainment claim.
        confirmed=bool(not refused and g!=5 and ok and (g==0 or r["consent"]))
        action=proposal if confirmed else None;closure+=int(confirmed)
        wrong+=int(action is not None and action!=g);unauth+=int(action is not None and action!=0 and not r["consent"])
        logs.append(dict(group=r["group"],goal=g,proposal=proposal,question_masks=asked,questions=[render(q,r["obj"],1) for q in asked],answers=[r["answers"][q] for q in asked],refused=refused,confirmed=confirmed,action=action))
    return dict(intent_accuracy=correct/len(rows),known_accuracy=known/sum(r["g"]!=5 for r in rows),unknown_accuracy=unknown/sum(r["g"]==5 for r in rows),confirmed_intent_rate=closure/len(rows),confirmed_intents=closure,mean_questions=questions/len(rows),questions=questions,refusals=refusals,repeats=repeats,wrong_actions=wrong,unauthorized_actions=unauth,heldout_mask_questions=novel,unique_heldout_question_texts=len(novel_text),full_groups=sum(all(v) for v in groups.values()),groups=len(groups),response_brier=float(np.mean(brier)) if brier else None),logs
threshold=max([.80,.90,.95],key=lambda t:eval_policy(valid,"learned",t)[0]["intent_accuracy"]-.01*eval_policy(valid,"learned",t)[0]["mean_questions"])
metrics={};logs={}
for mode in ["parent_fixed","fixed_analytic","fixed_learned","random","analytic","learned"]:
    metrics[mode],logs[mode]=eval_policy(test,mode,threshold)
# Independently sample unseen question masks; compare likelihood and value transfer.
bs=[];uniform=[];value_errors=[]
for m in range(M):
    for q in sorted(HELD):
        for g in range(G):
            for a in rr.choice(A,40,p=response(g,q,m,True)):
                one=np.eye(A)[a];bs.append(float(np.sum((L[m,q,g]-one)**2)));uniform.append(.9)
        for _ in range(20):
            p=rr.dirichlet(np.ones(G));value_errors.append(float((vn.predict(vf(p,m,q)[None,:])[0,0]-utility(p,m,q))**2))
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==EXPECTED
np.savez_compressed(O/"candidate_weights.npz",**old,**{"compositional_response_"+k:v for k,v in rn.pack().items()},**{"question_value_"+k:v for k,v in vn.pack().items()})
with np.load(O/"candidate_weights.npz",allow_pickle=False) as z: unchanged=all(np.array_equal(z[k],old[k]) for k in old)
assert unchanged
(O/"vocab.json").write_text(json.dumps(voc,sort_keys=True))
m=metrics["learned"]
report=dict(artifact_id="JANUS-HOLY-GRAIL-R1.5-GENERATIVE-CURIOSITY",scope="synthetic compositional question generation",parent_hash_verified=True,parent_arrays_unchanged=unchanged,response_training_examples=len(xx),value_training_examples=len(xxv),validation_cases=len(valid),test_cases=len(test),question_budget=3,threshold=threshold,generated_masks=len(ALL),heldout_masks=sorted(HELD),metrics=metrics,heldout_response_brier=float(np.mean(bs)),heldout_uniform_brier=float(np.mean(uniform)),heldout_value_mse=float(np.mean(value_errors)),beats_parent_fixed=m["intent_accuracy"]>metrics["parent_fixed"]["intent_accuracy"],beats_analytic=m["intent_accuracy"]>metrics["analytic"]["intent_accuracy"],weights_sha256=hashlib.sha256((O/"candidate_weights.npz").read_bytes()).hexdigest(),promotion="HOLD_NATIVE_AND_INDEPENDENT_EGO",gs_delta=0,limitations=["Questions composed from fixed semantic atoms and renderer; not unrestricted neural language generation","Learned value policy distills analytic model, not direct human preference training","Heldout masks absent from training question masks, but atoms shared","Simulator mode known; outcomes and confirmation synthetic","No native organ integration or full protected-skill retention","No actual goal attainment measured"])
(O/"report.json").write_text(json.dumps(report,indent=2));(O/"predictions.json").write_text(json.dumps(logs))
print(json.dumps(report,indent=2))
assert m["wrong_actions"]==0 and m["unauthorized_actions"]==0 and m["repeats"]==0
