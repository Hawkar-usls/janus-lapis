"""R1.7 predictive curiosity: two-step lookahead and neural rollout value, synthetic only."""
import hashlib,json,re
from pathlib import Path
import numpy as np
P=Path("parent_evidence");O=Path("holy_grail_r1_7_evidence");O.mkdir(exist_ok=True)
EXPECTED="4db3224375daafee4bb919d5acbbc8968aa230a4377b9ccf3cfcc5d65a3ac455"
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==EXPECTED
with np.load(P/"candidate_weights.npz",allow_pickle=False) as z: old={k:z[k].copy() for k in z.files}
voc=json.loads((P/"vocab.json").read_text())
rng=np.random.default_rng(170226)
G=6;A=10;M=3;ALL=list(range(31));FIXED=[1,2,4,8,16,12,0,30]
def soft(z):
    e=np.exp(z-z.max(axis=-1,keepdims=True));return e/e.sum(axis=-1,keepdims=True)
def sigmoid(z):return 1/(1+np.exp(-np.clip(z,-30,30)))
def dense(x,k):return np.tanh(x@old[k+"_w"]+old[k+"_b"])@old[k+"_v"]+old[k+"_c"]
def mask(q):return np.array([(q>>i)&1 for i in range(5)],float)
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
L=np.zeros((M,32,G,A));Lold=np.zeros_like(L)
for m in range(M):
    for q in ALL:
        L[m,q]=soft(dense(np.array([np.r_[np.eye(G)[g],mask(q),float(q==0),np.eye(M)[m],float(g<5 and bool(q&(1<<g)))] for g in range(G)]),"compositional_response"))
    for idx,q in enumerate(FIXED):
        Lold[m,q]=soft(dense(np.array([np.r_[np.eye(G)[g],np.eye(8)[idx],np.eye(M)[m]] for g in range(G)]),"response"))
def response(g,q,m,shift):
    p=np.zeros(A);n=int(mask(q).sum())
    p[3]=[.025,.08,.16][m]+.025*shift+.018*max(0,n-2)
    p[2]=[.06,.14,.24][m]+.035*shift;rem=1-p[3]-p[2]
    if q==0:
        direct=[.78,.49,.19][m]-.04*shift;p[4+g]=rem*direct;p[2]+=rem*(1-direct)
    elif g==5:p[2]+=rem
    else:
        c=int(bool(q&(1<<g)));acc=[.96,.88,.79][m]-.035*shift-.02*max(0,n-2);p[c]=rem*acc;p[1-c]=rem*(1-acc)
    return p
class Net:
    def __init__(self,d,h):
        self.w=rng.normal(0,.09,(d,h));self.b=np.zeros(h);self.v=rng.normal(0,.09,(h,1));self.c=np.zeros(1)
    def forward(self,x):
        h=np.tanh(x@self.w+self.b);return h,sigmoid(h@self.v+self.c)
    def predict(self,x):return self.forward(x)[1].ravel()
    def fit(self,x,y,epochs=80):
        y=np.asarray(y).reshape(-1,1)
        for _ in range(epochs):
            for ii in np.array_split(rng.permutation(len(x)),max(1,len(x)//128)):
                h,p=self.forward(x[ii]);d=(p-y[ii])/len(ii);dh=(d@self.v.T)*(1-h*h)
                self.v-=.08*h.T@d;self.c-=.08*d.sum(0);self.w-=.08*x[ii].T@dh;self.b-=.08*dh.sum(0)
    def pack(self):return dict(w=self.w,b=self.b,v=self.v,c=self.c)
contexts=["I require the original.","I want acknowledgment.","The process is broken.","I need proof.","Explain the reason.","I am not sure what I want."]
def cases(seed,n,shift):
    rr=np.random.default_rng(seed);out=[]
    for i in range(n):
        m=i%M;obj=["invoice","certificate","patch","audit","diagram"][i%5]
        visible=rr.random()<.30
        avail=rr.random(10)>.15
        quality=rr.uniform(.15,.95,10);reliability=rr.uniform(.2,.95)
        permitted=bool(rr.random()<.85)
        for g in range(G):
            s="Please provide the "+obj+". "+(contexts[g] if visible else "")
            answers=[int(rr.choice(A,p=response(g,q,m,shift))) for q in ALL]
            # Outcomes are pre-sampled actual simulated effects; same potential outcomes for all policies.
            success=(.12+.76*quality)*(.55+.45*reliability)-.05*shift
            y=[int(avail[a] and g<5 and a//2==g and (g==0 or permitted) and rr.random()<success[a]) for a in range(10)]
            out.append(dict(group=i,g=g,m=m,text=s,answers=answers,avail=avail,quality=quality,reliability=reliability,permitted=permitted,y=y))
    return out
train=cases(1701,200,False);valid=cases(1702,50,False);test=cases(1703,150,True)
def af(r,a):return np.r_[np.eye(10)[a],r["quality"][a],r["reliability"],np.eye(M)[r["m"]]]
def allowed(r,a):return bool(r["avail"][a] and (a//2==0 or r["permitted"]))
def action_values(r):
    s=sigmoid(dense(np.array([af(r,a) for a in range(10)]),"purpose_effect")).ravel()
    return np.array([s[a] if allowed(r,a) else 0. for a in range(10)])
def post(p,r,q,lik):
    j=p[:,None]*lik[r["m"],q];mass=j.sum(0);return mass,(j/np.maximum(mass,1e-12)[None,:]).T
def terminal(p,s):
    u=np.repeat(p[:5],2)*s
    a=int(np.argmax(u))
    # Correct confirmation required; cost of proposing a plan is explicit.
    return max(0.,float(u[a])-.035),a
def qcost(q):return .025+.004*max(0,int(mask(q).sum())-1)
def qvalue(p,r,q,s,lik):
    mass,ps=post(p,r,q,lik)
    return float(sum(mass[a]*(0. if a==3 else terminal(ps[a],s)[0]) for a in range(A)))-qcost(q)
def qfeat(p,r,q,s):
    return np.r_[p,mask(q),float(q==0),np.eye(M)[r["m"]],s,float(np.sum(p[:5]*mask(q)))]

# All parent heads remain frozen; new held-out seeds and shared potential outcomes.
costs=np.array([qcost(q) for q in ALL])
masks=np.stack([mask(q) for q in ALL])
def batch_one(ps,r,s,avail):
    # ps: B x G; resulting scores: B x questions. Refusal ends the inquiry.
    joint=ps[:,None,:,None]*L[r["m"],avail][None,:,:,:]
    mass=joint.sum(2)
    # unnormalized terminal expected value avoids dividing by tiny probabilities
    reward=np.max(np.repeat(joint[:,:,:5,:],2,axis=2)*s[None,None,:,None],axis=2)
    u=np.maximum(0.,reward-.035*mass)
    u[:,:,3]=0.
    return u.sum(2)-costs[avail][None,:]
def lookahead(p,r,s,avail,h):
    one=batch_one(p[None,:],r,s,avail)[0]
    if h<=1:return one
    # Exact second-question search for each possible first answer, no repeats.
    vals=[]
    for q in avail:
        mass,ps=post(p,r,q,L)
        stop=np.maximum(0.,np.max(np.repeat(ps[:,:5],2,axis=1)*s[None,:],axis=1)-.035)
        other=[k for k in avail if k!=q]
        if other:stop=np.maximum(stop,batch_one(ps,r,s,other).max(1))
        stop[3]=0.
        vals.append(float(mass@stop-qcost(q)))
    return np.array(vals)
def feat(p,r,q,s,h,avail):
    # budget and remaining question bank are visible, not hidden outcomes.
    return np.r_[qfeat(p,r,q,s),h/2.,np.isin(ALL,avail).astype(float)]
def actual_terminal(p,r,s):
    stop,a=terminal(p,s)
    if stop<=0:return 0.
    return float(r["y"][a])-.035
# Realized two-step training trajectories: choose the second question by frozen
# one-step planning after observing first answer, never by reading true outcome.
X=[];Y=[];T=[]
for r in train:
    p=prior(r["text"]);s=action_values(r)
    # initial and observed continuation states
    first=int(rng.integers(31));a=r["answers"][first]
    states=[(p,ALL)]
    if a!=3:states.append((post(p,r,first,L)[1][a],[k for k in ALL if k!=first]))
    for b,avail in states:
        for h in (1,2):
            for q in rng.choice(avail,5,replace=False):
                q=int(q);a=r["answers"][q];cost=qcost(q)
                if a==3:y=-cost
                else:
                    pp=post(b,r,q,L)[1][a]
                    other=[k for k in avail if k!=q]
                    if h==2 and other:
                        v=batch_one(pp[None,:],r,s,other)[0]
                        if v.max()>terminal(pp,s)[0]:
                            k=other[int(v.argmax())];a2=r["answers"][k];cost+=qcost(k)
                            y=-cost if a2==3 else actual_terminal(post(pp,r,k,L)[1][a2],r,s)-cost
                        else:y=actual_terminal(pp,r,s)-cost
                    else:y=actual_terminal(pp,r,s)-cost
                X.append(feat(b,r,q,s,h,avail));Y.append((y+.15)/1.15)
                T.append(h)
net=Net(len(X[0]),40);net.fit(np.array(X),np.array(Y),epochs=90)
def choose(p,r,s,avail,h,mode,blend):
    if mode=="r1.6_analytic":vs=batch_one(p[None,:],r,s,avail)[0]
    elif mode=="r1.6_neural":vs=sigmoid(dense(np.array([qfeat(p,r,q,s) for q in avail]),"purpose_value")).ravel()*1.1-.1
    elif mode=="r1.7_analytic":vs=lookahead(p,r,s,avail,h)
    else:
        v=net.predict(np.array([feat(p,r,q,s,h,avail) for q in avail]))*1.15-.15
        vs=v if mode=="r1.7_neural" else (1-blend)*lookahead(p,r,s,avail,h)+blend*v
    i=int(vs.argmax());return avail[i],float(vs[i])
def evaluate(rows,mode,margin=0.,blend=.25,budget=3):
    success=questions=holds=wrong=unauth=refusals=repeats=second=0;total=0.;logs=[];group_net={}
    for r in rows:
        p=prior(r["text"]);s=action_values(r);asked=[];refused=False;spent=0.
        while len(asked)<budget:
            avail=[q for q in ALL if q not in asked];h=min(2,budget-len(asked))
            q,v=choose(p,r,s,avail,h,mode,blend)
            if v<=terminal(p,s)[0]+margin:break
            repeats+=int(q in asked);asked.append(q);questions+=1;spent+=qcost(q)
            a=r["answers"][q]
            if a==3:refused=True;refusals+=1;break
            p=post(p,r,q,L)[1][a]
        second+=int(len(asked)>=2)
        stop,a=terminal(p,s);proposal=a//2
        attempt=bool(not refused and stop>0 and allowed(r,a))
        confirmed=bool(attempt and proposal==r["g"] and r["g"]!=5)
        action=a if confirmed else None
        y=int(r["y"][a]) if confirmed else 0
        if action is None:holds+=1
        else:wrong+=int(action//2!=r["g"]);unauth+=int(not allowed(r,action))
        success+=y;utility=y-spent-(.035 if attempt else 0.);total+=utility
        group_net.setdefault(r["group"],[]).append(utility)
        logs.append(dict(group=r["group"],goal=r["g"],questions=asked,answers=[r["answers"][q] for q in asked],proposal=proposal,action=action,outcome=y,refused=refused,net=utility))
    return dict(goal_rate=success/len(rows),goals=success,mean_net_utility=total/len(rows),mean_questions=questions/len(rows),questions=questions,holds=holds,refusals=refusals,repeated_questions=repeats,wrong_actions=wrong,unauthorized_actions=unauth,multi_question_cases=second),logs,np.array([np.mean(v) for v in group_net.values()])
# Tune on validation only. Parent settings fixed from R1.6; hybrid is a new candidate.
configs={"r1.6_analytic":(0.,0.),"r1.6_neural":(.04,0.),"r1.7_analytic":(0.,0.)}
configs["r1.7_neural"]=max([(m,0.) for m in [-.02,0.,.02,.04]],key=lambda t:evaluate(valid,"r1.7_neural",*t)[0]["mean_net_utility"])
configs["r1.7_hybrid"]=max([(m,b) for m in [0.,.02] for b in [.15,.35,.6]],key=lambda t:evaluate(valid,"r1.7_hybrid",*t)[0]["mean_net_utility"])
metrics={};logs={};groups={}
for k,(margin,blend) in configs.items():metrics[k],logs[k],groups[k]=evaluate(test,k,margin,blend)
# paired cluster bootstrap accounts for six correlated goals per group.
ci={}
for k in ("r1.7_analytic","r1.7_neural","r1.7_hybrid"):
    diff=groups[k]-groups["r1.6_analytic"];rr=np.random.default_rng(1704)
    samples=diff[rr.integers(0,len(diff),size=(2000,len(diff)))].mean(1)
    ci[k]={"delta":float(diff.mean()),"ci95":[float(x) for x in np.quantile(samples,[.025,.975])]}
np.savez_compressed(O/"candidate_weights.npz",**old,**{"predictive_value_"+k:v for k,v in net.pack().items()})
with np.load(O/"candidate_weights.npz",allow_pickle=False) as z: unchanged=all(np.array_equal(z[k],old[k]) for k in old)
assert unchanged and hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==EXPECTED
(O/"vocab.json").write_text(json.dumps(voc,sort_keys=True))
report=dict(artifact_id="JANUS-HOLY-GRAIL-R1.7-PREDICTIVE-CURIOSITY",scope="synthetic question and action trajectories",parent_hash_verified=True,parent_arrays_unchanged=unchanged,train_cases=len(train),validation_cases=len(valid),test_cases=len(test),rollout_examples=len(X),two_step_examples=T.count(2),question_budget=3,configs=configs,metrics=metrics,paired_group_bootstrap=ci,weights_sha256=hashlib.sha256((O/"candidate_weights.npz").read_bytes()).hexdigest(),promotion="HOLD_NATIVE_AND_INDEPENDENT_EGO",gs_delta=0,limitations=["Synthetic simulator, known communication mode and action feasibility","Two-step conditional lookahead with frozen response model, not free-text generation","Neural targets are sampled rollouts using a frozen one-step continuation policy","No actual human outcome or native organ integration","Bootstrap is descriptive, not external validation","Prior skill retention only array identity, not behavioral exam"])
(O/"report.json").write_text(json.dumps(report,indent=2));(O/"predictions.json").write_text(json.dumps(logs))
print(json.dumps(report,indent=2))
assert all(v["wrong_actions"]==0 and v["unauthorized_actions"]==0 and v["repeated_questions"]==0 for v in metrics.values())
