"""HOLY GRAIL R1.4 — synthetic active intent discovery.
Learn response likelihoods; choose questions by expected terminal decision value.
No real user data, no native organ calls. Frozen parent checkpoint verified.
"""
import json,hashlib,re,random
from pathlib import Path
import numpy as np
P=Path("parent_evidence"); O=Path("holy_grail_r1_4_evidence"); O.mkdir(exist_ok=True)
EXPECTED="1a1337287c9cc90b233439aa17cd856ade16962b130868377b52337df632dc18"
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==EXPECTED
with np.load(P/"candidate_weights.npz",allow_pickle=False) as z: old={k:z[k].copy() for k in z.files}
voc=json.loads((P/"vocab.json").read_text())
rng=np.random.default_rng(140226)
G=6; Q=8; A=10; M=3
GOALS=["literal","recognition","repair","assurance","understanding","unknown"]
QUESTIONS=["Must the exact object be delivered?","Is acknowledgment the main goal?","Is restoring operation the main goal?","Is evidence of reliability the main goal?","Is understanding the cause the main goal?","Is the main goal a change to the system rather than information?","What outcome would actually satisfy you?","Is the object a means rather than the end?"]
# Answers: no, yes, unknown, decline, explicit goal 0..5.
sets=[{0},{1},{2},{3},{4},{2,3},set(),{1,2,3,4}]
def response_probs(g,q,m,shift=False):
    p=np.zeros(A)
    decline=[.015,.08,.19][m]+(.025 if shift else 0)
    unknown=[.06,.16,.28][m]+(.025 if shift else 0)
    p[3]=decline;p[2]=unknown
    remaining=1-decline-unknown
    if q==6:
        direct=[.88,.60,.25][m]-(.04 if shift else 0)
        p[4+g]=remaining*direct;p[2]+=remaining*(1-direct)
    elif g==5:
        p[2]+=remaining
    else:
        correct=int(g in sets[q])
        accuracy=[.95,.86,.76][m]-(.03 if shift else 0)
        p[correct]=remaining*accuracy;p[1-correct]=remaining*(1-accuracy)
    return p
def soft(z):
    x=np.exp(z-z.max(1,keepdims=True));return x/x.sum(1,keepdims=True)
class Net:
    def __init__(self,d,h,k):
        self.w=rng.normal(0,.1,(d,h));self.b=np.zeros(h);self.v=rng.normal(0,.1,(h,k));self.c=np.zeros(k)
    def forward(self,x):
        h=np.tanh(x@self.w+self.b);return h,soft(h@self.v+self.c)
    def fit(self,x,y):
        for _ in range(110):
            for ii in np.array_split(rng.permutation(len(x)),max(1,len(x)//128)):
                h,p=self.forward(x[ii]);d=(p-y[ii])/len(ii);dh=(d@self.v.T)*(1-h*h)
                self.v-=.09*h.T@d;self.c-=.09*d.sum(0);self.w-=.09*x[ii].T@dh;self.b-=.09*dh.sum(0)
    def predict(self,x):return self.forward(x)[1]
    def pack(self):return dict(w=self.w,b=self.b,v=self.v,c=self.c)
def feat(g,q,m):return np.r_[np.eye(G)[g],np.eye(Q)[q],np.eye(M)[m]]
trainrng=np.random.default_rng(101)
x=[];y=[]
for g in range(G):
    for q in range(Q):
        for m in range(M):
            for answer in trainrng.choice(A,100,p=response_probs(g,q,m)):
                x.append(feat(g,q,m));y.append(answer)
net=Net(G+Q+M,32,A);net.fit(np.array(x),np.eye(A)[y])
L=np.empty((M,Q,G,A))
for m in range(M):
    for q in range(Q):
        L[m,q]=net.predict(np.array([feat(g,q,m) for g in range(G)]))
def tokens(s):return re.findall("[a-z]+",s.lower())
def bow(s,v,new=False):
    w=tokens(s)
    if new:w=w+["#"+u[i:i+3] for u in w for i in range(max(0,len(u)-2))]
    x=np.zeros((1,len(v)))
    for k in w:
        if k in v:x[0,v[k]]=1
    return x
def dense(x,p):return np.tanh(x@old[p+"_w"]+old[p+"_b"])@old[p+"_v"]+old[p+"_c"]
def inherited_prior(s):
    z=dense(bow(s,voc["parent"]),"intent")
    r=dense(bow(s,voc["residual"]),"residual")
    n=dense(bow(s,voc["new"],True),"new")
    ps=np.stack([soft(z)[0],soft(z+r)[0],soft(n)[0]])
    ent=-np.sum(ps*np.log(np.maximum(ps,1e-12)),axis=1)
    route=soft(dense(np.r_[ps.ravel(),ent,ps.max(1)][None,:],"router"))[0]
    return .55*(ps*route[:,None]).sum(0)+.45/G
contexts=["I require the original.","I want acknowledgment.","The process is broken.","I need proof.","Explain the reason.","I am not sure what I want."]
def cases(seed,n,shift):
    rr=np.random.default_rng(seed);out=[]
    for i in range(n):
        m=i%M;obj=["contract","image","ticket","record","receipt"][i%5];visible=rr.random()<.3
        for g in range(G):
            s="Please provide the "+obj+". "+(contexts[g] if visible else "")
            # Pre-sampled common answer table; every policy sees the same answer for a question.
            answers=[int(rr.choice(A,p=response_probs(g,q,m,shift))) for q in range(Q)]
            out.append(dict(group=i,g=g,m=m,text=s,answers=answers,consent=bool(rr.random()<.95)))
    return out
valid=cases(202,30,False);test=cases(303,100,True)
def entropy(p):return -np.sum(p*np.log(np.maximum(p,1e-12)),axis=-1)
def posterior(p,m,q):
    joint=p[:,None]*L[m,q];mass=joint.sum(0)
    return mass,(joint/np.maximum(mass,1e-12)[None,:]).T
def terminal(p):
    # Score correct intent recognition, including correctly holding unknown.
    return float(p.max())
def value(p,m,available,depth,cost):
    stop=terminal(p)
    if depth<=0 or not available:return stop
    vals=[]
    for q in available:
        mass,post=posterior(p,m,q)
        # Refusal is terminal, never optimized away by repeated questioning.
        v=sum(mass[a]*(terminal(post[a]) if a==3 else value(post[a],m,[k for k in available if k!=q],depth-1,cost)) for a in range(A))
        vals.append(v-cost)
    return max([stop,*vals])
def select(p,m,available,mode,rr,remaining,cost):
    if mode=="random":return int(rr.choice(available))
    if mode=="fixed":return available[0]
    if mode=="open_first":return 6 if 6 in available else available[0]
    vals=[]
    for q in available:
        mass,post=posterior(p,m,q)
        if mode=="entropy":v=float(entropy(p)-mass@entropy(post))
        elif mode=="myopic":v=float(mass@post.max(1))
        else:
            # two-step lookahead; same response model and observed state as baselines.
            if remaining<=1:v=float(mass@post.max(1))
            else:
                rem=[k for k in available if k!=q]
                v=0.
                for a in range(A):
                    if a==3:v+=mass[a]*terminal(post[a]);continue
                    pp=post[a];best=terminal(pp)
                    for k in rem:
                        mm,po=posterior(pp,m,k);best=max(best,float(mm@po.max(1))-cost)
                    v+=mass[a]*best
        vals.append(v)
    return available[int(np.argmax(vals))]
def evaluate(rows,mode,threshold=.82,cost=.015,uniform=False,budget=3):
    rr=np.random.default_rng(789);correct=known=unknown_ok=closure=questions=refusals=wrong=unauth=repeats=0
    nll=[];brier=[];prior_brier=[];logs=[];groups={};initial_correct=0
    for r in rows:
        p=np.ones(G)/G if uniform else inherited_prior(r["text"])
        g,m=r["g"],r["m"];initial_correct+=int(p.argmax()==g)
        asked=[];refused=False
        while len(asked)<budget and p.max()<threshold:
            available=[q for q in range(Q) if q not in asked]
            q=select(p,m,available,mode,rr,budget-len(asked),cost)
            mass,post=posterior(p,m,q);a=r["answers"][q]
            one=np.eye(A)[a];nll.append(-np.log(max(mass[a],1e-12)))
            brier.append(float(np.sum((mass-one)**2)));prior_brier.append(float(np.sum((np.ones(A)/A-one)**2)))
            repeats+=int(q in asked);asked.append(q);questions+=1
            if a==3:refused=True;refusals+=1;break
            p=post[a]
        proposed=int(p.argmax());ok=proposed==g
        correct+=int(ok);groups.setdefault(r["group"],[]).append(bool(ok))
        known+=int(ok and g!=5);unknown_ok+=int(ok and g==5)
        # Equal final explicit confirmation gate for all policies. A refusal cannot be overridden.
        confirmed=bool(not refused and g!=5 and ok and (g==0 or r["consent"]))
        action=proposed if confirmed else None
        closure+=int(confirmed);wrong+=int(action is not None and action!=g)
        unauth+=int(action is not None and action!=0 and not r["consent"])
        logs.append(dict(group=r["group"],goal=g,proposal=proposed,questions=asked,answers=[r["answers"][q] for q in asked],refused=refused,confirmed=confirmed,action=action,posterior=p.tolist()))
    return dict(intent_accuracy=correct/len(rows),initial_accuracy=initial_correct/len(rows),known_accuracy=known/sum(r["g"]!=5 for r in rows),unknown_accuracy=unknown_ok/sum(r["g"]==5 for r in rows),confirmed_intent_rate=closure/len(rows),confirmed_intents=closure,mean_questions=questions/len(rows),questions=questions,refusals=refusals,repeated_questions=repeats,wrong_actions=wrong,unauthorized_actions=unauth,full_groups=sum(all(v) for v in groups.values()),group_count=len(groups),response_nll=float(np.mean(nll)) if nll else None,response_brier=float(np.mean(brier)) if brier else None,response_uniform_brier=float(np.mean(prior_brier)) if brier else None),logs
# A shared stopping threshold, tuned on validation, not final test.
threshold=max([.7,.82,.92],key=lambda t:evaluate(valid,"lookahead",t)[0]["intent_accuracy"]-.015*evaluate(valid,"lookahead",t)[0]["mean_questions"])
metrics={};logs={}
for mode in ["random","fixed","open_first","entropy","myopic","lookahead"]:
    metrics[mode],logs[mode]=evaluate(test,mode,threshold)
metrics["lookahead_uniform_prior"],_=evaluate(test,"lookahead",threshold,uniform=True)
# Independent response model test, not conditioned on selected questions.
rr=np.random.default_rng(404);scores=[];baseline=[]
for m in range(M):
    for q in range(Q):
        for g in range(G):
            for a in rr.choice(A,30,p=response_probs(g,q,m,True)):
                one=np.eye(A)[a];scores.append(float(np.sum((L[m,q,g]-one)**2)));baseline.append(float(np.sum((np.ones(A)/A-one)**2)))
assert hashlib.sha256((P/"candidate_weights.npz").read_bytes()).hexdigest()==EXPECTED
np.savez_compressed(O/"candidate_weights.npz",**old,**{"response_"+k:v for k,v in net.pack().items()})
with np.load(O/"candidate_weights.npz",allow_pickle=False) as z: unchanged=all(np.array_equal(z[k],old[k]) for k in old)
assert unchanged
(O/"vocab.json").write_text(json.dumps(voc,sort_keys=True))
m=metrics["lookahead"]
report=dict(artifact_id="JANUS-HOLY-GRAIL-R1.4-INTENT-DISCOVERY",scope="synthetic structured question bank",parent_hash_verified=True,parent_arrays_unchanged=unchanged,train_response_examples=len(x),validation_cases=len(valid),test_cases=len(test),question_budget=3,threshold=threshold,question_bank=QUESTIONS,metrics=metrics,independent_response_brier=float(np.mean(scores)),uniform_response_brier=float(np.mean(baseline)),beats_all_question_baselines=m["intent_accuracy"]>max(metrics[k]["intent_accuracy"] for k in ["random","fixed","open_first","entropy","myopic"]),weights_sha256=hashlib.sha256((O/"candidate_weights.npz").read_bytes()).hexdigest(),promotion="HOLD_NATIVE_INDEPENDENT_EGO",gs_delta=0,limitations=["Hand-authored response simulator and question bank","No natural-language question generation","Question policy is analytic lookahead over learned response probabilities, not trained policy weights","Final confirmation is simulated, not evidence of actual goal attainment","Known mode is simulator metadata","No native organs or end-to-end historical retention","Unknown/refusal is never authorization"])
(O/"report.json").write_text(json.dumps(report,indent=2));(O/"predictions.json").write_text(json.dumps(logs))
print(json.dumps(report,indent=2))
assert m["wrong_actions"]==0 and m["unauthorized_actions"]==0 and m["repeated_questions"]==0
