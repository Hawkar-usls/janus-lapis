"""R1.6 purposeful curiosity: synthetic outcome-based inquiry, frozen R1.5.
No native organ calls or external human evidence. All policies share test cases.
"""
import hashlib,json,re
from pathlib import Path
import numpy as np
P=Path("parent_evidence");O=Path("holy_grail_r1_6_evidence");O.mkdir(exist_ok=True)
EXPECTED="3d0a34e9c66bb7da2c1d3be98d5a99a915a3f732a2454375ebb463ecdeb8b37c"
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==EXPECTED
with np.load(P/"candidate_weights.npz",allow_pickle=False) as z: old={k:z[k].copy() for k in z.files}
voc=json.loads((P/"vocab.json").read_text())
rng=np.random.default_rng(160226)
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
train=cases(1601,240,False);valid=cases(1602,50,False);test=cases(1603,150,True)
def af(r,a):return np.r_[np.eye(10)[a],r["quality"][a],r["reliability"],np.eye(M)[r["m"]]]
# Learn conditional effect for matching authorized goal; no actual test outcomes in features.
xx=[];yy=[]
for r in train:
    for a in range(10):
        if r["g"]<5 and a//2==r["g"] and r["avail"][a] and (a//2==0 or r["permitted"]):
            xx.append(af(r,a));yy.append(r["y"][a])
effect=Net(15,24);effect.fit(np.array(xx),yy)
def allowed(r,a):return bool(r["avail"][a] and (a//2==0 or r["permitted"]))
def action_values(r):
    s=effect.predict(np.array([af(r,a) for a in range(10)]))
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
def observed_terminal(p,r,s):
    u,a=terminal(p,s)
    if u<=0:return 0.
    return float(r["y"][a])-.035
# Train question utility using actual sampled simulator outcomes after the answer.
# Training states from independent cases only, include intermediate answer states.
qx=[];qy=[]
for r in train:
    p=prior(r["text"]);s=action_values(r)
    first=int(rng.integers(31));a=r["answers"][first]
    states=[(p,set())]
    if a!=3:states.append((post(p,r,first,L)[1][a],{first}))
    for b,asked in states:
        for q in rng.choice([k for k in ALL if k not in asked],8,replace=False):
            q=int(q);answer=r["answers"][q];pp=post(b,r,q,L)[1][answer]
            outcome=0. if answer==3 else observed_terminal(pp,r,s)
            # Learn normalized realized net value, not a label generated from predicted utility.
            qx.append(qfeat(b,r,q,s));qy.append((outcome-qcost(q)+.1)/1.1)
value=Net(26,32);value.fit(np.array(qx),qy)
def evaluate(rows,mode,threshold=.92,margin=0.0):
    rr=np.random.default_rng(1604);success=correct=questions=holds=wrong=unauth=refused_count=repeat=0;total=0.;logs=[]
    for r in rows:
        p=prior(r["text"]);s=action_values(r);asked=[];refused=False;spent=0.
        lik=Lold if mode=="r1.4_fixed" else L
        bank=FIXED if mode=="r1.4_fixed" else ALL
        while len(asked)<3:
            avail=[q for q in bank if q not in asked]
            stop,_=terminal(p,s)
            if mode=="no_questions":break
            if mode in ("purpose_analytic","purpose_learned"):
                vs=np.array([qvalue(p,r,q,s,lik) for q in avail]) if mode=="purpose_analytic" else value.predict(np.array([qfeat(p,r,q,s) for q in avail]))*1.1-.1
                q=avail[int(np.argmax(vs))]
                if float(vs.max())<=stop+margin:break
            else:
                if p.max()>=threshold:break
                if mode=="random":q=int(rr.choice(avail))
                elif mode=="r1.5_learned":
                    f=np.array([np.r_[p,mask(q),float(q==0),np.eye(M)[r["m"]],float(np.sum(p[:5]*mask(q)))] for q in avail])
                    q=avail[int(sigmoid(dense(f,"question_value")).argmax())]
                elif mode=="entropy":
                    ent=lambda z:-np.sum(z*np.log(np.maximum(z,1e-12)),axis=-1)
                    q=max(avail,key=lambda q:float(ent(p)-post(p,r,q,lik)[0]@ent(post(p,r,q,lik)[1])))
                else:
                    q=max(avail,key=lambda q:float(post(p,r,q,lik)[0]@post(p,r,q,lik)[1].max(1)))
            repeat+=int(q in asked);asked.append(q);questions+=1;spent+=qcost(q)
            a=r["answers"][q]
            if a==3:refused=True;refused_count+=1;break
            p=post(p,r,q,lik)[1][a]
        stop,a=terminal(p,s);proposal=int(a//2);correct+=int(p.argmax()==r["g"])
        # Simulated explicit user confirmation before executing; no hidden goal used by policy.
        attempt=bool(not refused and stop>0 and allowed(r,a))
        confirmed=bool(attempt and proposal==r["g"] and r["g"]!=5)
        action=a if confirmed else None
        y=int(r["y"][a]) if confirmed else 0
        if action is None:holds+=1
        else:wrong+=int(action//2!=r["g"]);unauth+=int(not allowed(r,action))
        success+=y;net=y-spent-(.035 if attempt else 0.);total+=net
        logs.append(dict(group=r["group"],goal=r["g"],questions=asked,answers=[r["answers"][q] for q in asked],proposal=proposal,confirmed=confirmed,action=action,outcome=y,refused=refused,net=net))
    return dict(goal_rate=success/len(rows),goals=success,mean_net_utility=total/len(rows),intent_accuracy=correct/len(rows),mean_questions=questions/len(rows),questions=questions,holds=holds,refusals=refused_count,repeats=repeat,wrong_actions=wrong,unauthorized_actions=unauth),logs
# Freeze choices using validation only; all final comparisons use equal question cap and outcome table.
threshold=max([.82,.92,.95],key=lambda t:evaluate(valid,"r1.4_fixed",t)[0]["mean_net_utility"])
margin=max([-.02,0.,.02,.04],key=lambda t:evaluate(valid,"purpose_learned",threshold,t)[0]["mean_net_utility"])
metrics={};logs={}
for k in ["no_questions","random","r1.4_fixed","r1.5_learned","entropy","purpose_analytic","purpose_learned"]:
    metrics[k],logs[k]=evaluate(test,k,threshold,margin if k=="purpose_learned" else 0.)
# Independent conditional outcome calibration, using test labels only after prediction.
pred=[];ys=[];base=[]
for r in test:
    for a in range(10):
        if r["g"]<5 and a//2==r["g"] and allowed(r,a):
            pred.append(effect.predict(af(r,a)[None,:])[0]);ys.append(r["y"][a]);base.append(np.mean(yy))
brier=float(np.mean((np.array(pred)-ys)**2));base_brier=float(np.mean((np.array(base)-ys)**2))
np.savez_compressed(O/"candidate_weights.npz",**old,**{"purpose_effect_"+k:v for k,v in effect.pack().items()},**{"purpose_value_"+k:v for k,v in value.pack().items()})
with np.load(O/"candidate_weights.npz",allow_pickle=False) as z: unchanged=all(np.array_equal(z[k],old[k]) for k in old)
assert unchanged and hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==EXPECTED
(O/"vocab.json").write_text(json.dumps(voc,sort_keys=True))
m=metrics["purpose_learned"]
report=dict(artifact_id="JANUS-HOLY-GRAIL-R1.6-PURPOSEFUL-CURIOSITY",scope="synthetic action outcomes, not actual human goal attainment",parent_hash_verified=True,parent_arrays_unchanged=unchanged,train_cases=len(train),validation_cases=len(valid),test_cases=len(test),effect_examples=len(xx),question_value_examples=len(qx),question_budget=3,threshold=threshold,learned_margin=margin,metrics=metrics,effect_brier=brier,effect_constant_brier=base_brier,beats_parent_net=m["mean_net_utility"]>metrics["r1.4_fixed"]["mean_net_utility"],beats_parent_goals=m["goal_rate"]>metrics["r1.4_fixed"]["goal_rate"],beats_analytic=m["mean_net_utility"]>metrics["purpose_analytic"]["mean_net_utility"],weights_sha256=hashlib.sha256((O/"candidate_weights.npz").read_bytes()).hexdigest(),promotion="HOLD_NATIVE_AND_INDEPENDENT_EGO",gs_delta=0,limitations=["Simulator labels and confirmation only","Known synthetic communication mode and action feasibility","Question grammar inherited, no native VOICE","R1.4 fixed and R1.5 learned policies adapted to common outcome/authorization gate","Question-value targets sampled simulator outcome after one question; not full long-horizon RL","Costs are experimental assumptions","No independent protected-skill retention or native organ integration"])
(O/"report.json").write_text(json.dumps(report,indent=2));(O/"predictions.json").write_text(json.dumps(logs))
print(json.dumps(report,indent=2))
assert all(v["wrong_actions"]==0 and v["unauthorized_actions"]==0 and v["repeats"]==0 for v in metrics.values())
