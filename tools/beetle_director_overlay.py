#!/usr/bin/env python3
from __future__ import annotations
import argparse, copy, datetime as dt, hashlib, json, pathlib
from typing import Any
import requests
if __package__:
    from .beetle_essence_core_binding import filter_core_topics
else:
    try:
        from beetle_essence_core_binding import filter_core_topics
    except ModuleNotFoundError:
        from tools.beetle_essence_core_binding import filter_core_topics

MIRROR_ORDER=("FORWARD","REVERSE","COUNTEREVIDENCE","CONTROL")

def now_dt(): return dt.datetime.now(dt.timezone.utc)
def now(): return now_dt().isoformat().replace('+00:00','Z')

def load_local(p): return json.loads(pathlib.Path(p).read_text(encoding='utf-8'))
def load_remote(url: str) -> dict[str,Any]:
    try:
        r=requests.get(url,timeout=30,headers={'User-Agent':'JANUS-Beetle-Director-Overlay/1.3'})
        r.raise_for_status(); obj=r.json(); return obj if isinstance(obj,dict) else {}
    except Exception:
        return {}

def atomic(path: pathlib.Path,obj: Any):
    path.parent.mkdir(parents=True,exist_ok=True)
    tmp=path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')
    tmp.replace(path)

def parse_time(s: str|None):
    if not s: return None
    try: return dt.datetime.fromisoformat(s.replace('Z','+00:00'))
    except Exception: return None

def source_with_lens(src: dict[str,Any], terms: list[str], lens: str) -> dict[str,Any]:
    out=copy.deepcopy(src)
    if lens=='FORWARD' or not terms: return out
    kind=out.get('kind'); q=str(out.get('query','')).strip(); t=terms[:4]
    if kind=='arxiv':
        suffix=' OR '.join(f'all:"{x}"' for x in t)
        out['query']=f'({q}) AND ({suffix})' if q else suffix
    elif kind in {'github','zenodo'}:
        out['query']=(q+' '+' '.join(t[:3])).strip()
    return out

def make_lane(direction: dict[str,Any], lens: str, lens_cfg: dict[str,Any], priority: float) -> dict[str,Any]:
    d=copy.deepcopy(direction)
    base=d['id']; terms=[str(x) for x in lens_cfg.get('terms',[])]
    d['id']=f'{base}::{lens}'
    d['base_direction_id']=base
    d['mirror_lens']=lens
    d['title']=f"{d.get('title',base)} [{lens}]"
    d['effective_priority']=round(priority*float(lens_cfg.get('weight',1.0)),4)
    if terms:
        d['keywords']=list(dict.fromkeys(list(d.get('keywords',[]))+terms))
        d['priority_keywords']=list(dict.fromkeys(list(d.get('priority_keywords',[]))+terms[:4]))
    d['sources']=[source_with_lens(s,terms,lens) for s in d.get('sources',[])]
    return d

def adhoc_to_direction(row: dict[str,Any]) -> dict[str,Any]:
    kws=[str(x) for x in row.get('keywords',[]) if str(x).strip()][:12]
    q=' '.join(kws[:5])
    aq=' OR '.join(f'all:"{x}"' for x in kws[:5])
    return {
      'id':row['id'],'title':row.get('title',row['id']),'enabled':True,
      'priority':float(row.get('priority',65)),'min_score':1.0,
      'mirror_lenses':['FORWARD','REVERSE','COUNTEREVIDENCE','CONTROL'],
      'priority_keywords':kws[:4],'keywords':kws,
      'target_repositories':row.get('target_repositories',[]),
      'sources':[{'kind':'arxiv','enabled':True,'query':aq,'max_results':8},{'kind':'zenodo','enabled':True,'query':q,'max_results':8},{'kind':'github','enabled':True,'query':q,'max_results':8}]
    }

def choose_lanes(ranked:list[tuple],max_lanes:int,fairness_direction:str|None=None)->list[tuple]:
    selected=[]; selected_keys=set()
    if fairness_direction:
        fair=[x for x in ranked if x[3]['id']==fairness_direction]
        if fair:
            selected.append(fair[0]); selected_keys.add(fair[0][2])
    if max_lanes>=4:
        for required_lens in MIRROR_ORDER:
            if any(x[4]==required_lens for x in selected): continue
            options=[x for x in ranked if x[4]==required_lens and x[2] not in selected_keys]
            if options:
                pick=options[0]; selected.append(pick); selected_keys.add(pick[2])
    for x in ranked:
        if len(selected)>=max_lanes: break
        if x[2] not in selected_keys:
            selected.append(x); selected_keys.add(x[2])
    return selected[:max_lanes]


# No arbitrary Oracle/Demiurge-generated search terms may reach the worker.
# Its only admitted input is a source-matched ID mapping to frozen queries here.
ROWAN_QUERY_TEMPLATES = {
    'RAW_ASSAY_LINEAGE': {
        'arxiv': 'all:"Tsuboyama" AND (all:"protein stability" OR all:"proteolysis")',
        'zenodo': 'Tsuboyama 2023 BBC1 1TG0 experimental protein stability raw assay',
        'github': 'ProteinGym BBC1 Tsuboyama raw assay preprocessing',
    },
    'EXTERNAL_HOLDOUT': {
        'arxiv': 'all:"protein stability" AND (all:"independent benchmark" OR all:"mutation")',
        'zenodo': 'independent proteolysis stability mutants protein benchmark',
        'github': 'ProteinGym external holdout mutation stability benchmark',
    },
}
def rowan_digest(o: dict[str,Any]) -> str:
    return hashlib.sha256(json.dumps(o,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest()

def verify_rowan_focus(meta: dict[str,Any], council: dict[str,Any]) -> str|None:
    """A stale, rehashed or authority-escalated council never steers discovery."""
    if not isinstance(meta,dict) or not isinstance(council,dict):
        return None
    if meta.get('schema_id')!='janus.rowan.observer_state.v1' or council.get('schema_id')!='janus.demiurge.rowan_council_proposal.v1':
        return None
    c=dict(council)
    if c.pop('content_sha256',None)!=rowan_digest(c):
        return None
    row=council.get('sources',{}).get('meta_registry',{})
    if row.get('canonical_run')!=meta.get('latest_durable_external_run') or row.get('sha256')!=rowan_digest(meta):
        return None
    if row.get('source_artifact_sha256')!=meta.get('underlying_state_is_derived_from'):
        return None
    if council.get('next_beetle_direction_id')!='protein_stability_falsifiers':
        return None
    gates=council.get('gates',{})
    if any(gates.get(k) is not False for k in (
       'rowan_credit_spend_new','rowan_job_submission_new',
       'beetle_candidates_empirical_evidence','aura_predictions_empirical_evidence',
       'production_model_weight_promotion')):
        return None
    if council.get('scientific_authority')!='NONE__PROPOSAL_NOT_EXPERIMENT':
        return None
    if council.get('completed_pilot_cases')!=meta.get('last_completed_mutants'):
        return None
    question=council.get('next_aura_question_id')
    if question not in ROWAN_QUERY_TEMPLATES:
        return None
    if question=='EXTERNAL_HOLDOUT' and meta.get('last_completed_mutants')!=8:
        return None
    if question=='RAW_ASSAY_LINEAGE' and meta.get('last_completed_mutants')==8:
        return None
    return question

def focus_rowan_direction(direction: dict[str,Any], question: str|None) -> dict[str,Any]:
    d=copy.deepcopy(direction)
    if d.get('id')!='protein_stability_falsifiers' or question not in ROWAN_QUERY_TEMPLATES:
        return d
    for source in d.get('sources',[]):
        kind=source.get('kind')
        if kind in ROWAN_QUERY_TEMPLATES[question]:
            source['query']=ROWAN_QUERY_TEMPLATES[question][kind]
    d['source_bound_research_question_id']=question
    d['source_bound_research_question_is_evidence']=False
    return d

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--base',required=True); ap.add_argument('--static-url',required=True); ap.add_argument('--live-url',required=True)
    ap.add_argument('--state-dir',required=True); ap.add_argument('--out',required=True)
    ap.add_argument('--rowan-council-url',default=None)
    ap.add_argument('--rowan-meta-url',default=None)
    ap.add_argument('--essence-core-url',default=None)
    ap.add_argument('--max-primary',type=int,default=None)
    ap.add_argument('--max-lanes',type=int,default=None)
    a=ap.parse_args()
    base=load_local(a.base); static=load_remote(a.static_url); live=load_remote(a.live_url)
    live,essence_core_verified=filter_core_topics(
        live,load_remote(a.essence_core_url) if a.essence_core_url else {})
    rowan_question=(verify_rowan_focus(load_remote(a.rowan_meta_url),load_remote(a.rowan_council_url))
        if a.rowan_meta_url and a.rowan_council_url else None)
    state_dir=pathlib.Path(a.state_dir); sched_path=state_dir/'scheduler.json'
    sched=json.loads(sched_path.read_text()) if sched_path.exists() else {'lanes':{},'directions':{},'runs':0}
    sched.setdefault('lanes',{}); sched.setdefault('directions',{})
    priorities={d['id']:float(d.get('priority',0)) for d in base.get('directions',[])}
    priorities.update({k:float(v) for k,v in static.get('base_priorities',{}).items() if k in priorities})
    priorities.update({k:float(v) for k,v in live.get('direction_priorities',{}).items() if k in priorities})
    directions=[focus_rowan_direction(d,rowan_question) for d in base.get('directions',[]) if d.get('enabled',True)]
    allow=set(static.get('allowed_target_repositories',[]))
    for ad in live.get('ad_hoc_directions',[]) if isinstance(live.get('ad_hoc_directions',[]),list) else []:
        targets=[x for x in ad.get('target_repositories',[]) if x in allow]
        if targets and ad.get('keywords'):
            z=dict(ad); z['target_repositories']=targets; directions.append(adhoc_to_direction(z)); priorities[z['id']]=float(z.get('priority',65))
    static_max_primary=int(static.get('scheduling',{}).get('max_primary_directions_per_hour',5))
    static_max_lanes=int(static.get('scheduling',{}).get('max_mirror_lanes_per_hour',8))
    max_primary=max(1,int(a.max_primary if a.max_primary is not None else static_max_primary))
    max_lanes=max(1,int(a.max_lanes if a.max_lanes is not None else static_max_lanes))
    fairness=bool(static.get('scheduling',{}).get('reserve_one_fairness_slot',True))
    tnow=now_dt()

    # Most primary slots follow Demiurge attention. One slot goes to the least-recently
    # selected base direction, so low-priority organs can never starve indefinitely.
    by_priority=sorted(directions,key=lambda d:(priorities.get(d['id'],float(d.get('priority',0))),d['id']),reverse=True)
    priority_slots=max_primary-1 if fairness and max_primary>1 and len(directions)>1 else max_primary
    primary=by_priority[:priority_slots]
    fairness_direction=None
    if fairness and len(primary)<max_primary and directions:
        def dir_stale(d):
            last=parse_time(sched['directions'].get(d['id'],{}).get('last_selected_at'))
            return (tnow-last).total_seconds()/3600 if last else 999999.0
        oldest=max(directions,key=lambda d:(dir_stale(d),d['id']))
        fairness_direction=oldest['id']
        if oldest['id'] not in {x['id'] for x in primary}:
            primary.append(oldest)
        elif len(primary)<max_primary:
            for d in by_priority:
                if d['id'] not in {x['id'] for x in primary}:
                    primary.append(d); break
    primary=primary[:max_primary]
    selected_at=now()
    for d in primary:
        rec=sched['directions'].setdefault(d['id'],{})
        rec['last_selected_at']=selected_at
        rec['times_selected']=int(rec.get('times_selected',0))+1

    lens_defs=static.get('mirror_lenses',{}) or {x:{'weight':1.0,'terms':[]} for x in base.get('default_mirror_lenses',[]) }
    candidates=[]
    for d in primary:
        for lens in d.get('mirror_lenses',base.get('default_mirror_lenses',['FORWARD'])):
            lc=lens_defs.get(lens,{'weight':1.0,'terms':[]}); key=f"{d['id']}::{lens}"
            last=parse_time(sched['lanes'].get(key,{}).get('last_selected_at'))
            stale_h=(tnow-last).total_seconds()/3600 if last else 999.0
            p=priorities.get(d['id'],float(d.get('priority',0)))*float(lc.get('weight',1.0))
            rank=p+min(20.0,stale_h*float(static.get('scheduling',{}).get('staleness_bonus_per_hour',0.02)))
            candidates.append((rank,stale_h,key,d,lens,lc,p))

    ranked=sorted(candidates,key=lambda x:(x[0],x[1],x[2]),reverse=True)
    selected=choose_lanes(ranked,max_lanes,fairness_direction)

    lanes=[]
    lane_at=now()
    for _,_,key,d,lens,lc,p in selected:
        lanes.append(make_lane(d,lens,lc,p))
        rec=sched['lanes'].setdefault(key,{})
        rec['last_selected_at']=lane_at
        rec['times_selected']=int(rec.get('times_selected',0))+1
    sched['runs']=int(sched.get('runs',0))+1; sched['last_run_at']=now(); atomic(sched_path,sched)
    eff=copy.deepcopy(base); eff['version']=str(base.get('version','2.0'))+'-effective'; eff['directions']=lanes
    base_ids={d['id'] for d in base.get('directions',[]) if isinstance(d,dict) and isinstance(d.get('id'),str)}
    ad_hoc_ids=sorted({d.get('base_direction_id',d['id'].split('::',1)[0]) for d in lanes
                       if d.get('base_direction_id',d['id'].split('::',1)[0]) not in base_ids})
    active_lenses=sorted({d.get('mirror_lens') for d in lanes if d.get('mirror_lens')})
    eff['effective_meta']={
      'generated_at':now(),'static_directives_loaded':bool(static),'live_priorities_loaded':bool(live),
      'live_source_scout_run_id':live.get('source_scout_run_id'),'selected_base_directions':[d['id'] for d in primary],
      'selected_lanes':[d['id'] for d in lanes], 'active_mirror_lenses':active_lenses,
      'ad_hoc_direction_ids':ad_hoc_ids,'allowed_target_repositories':sorted(allow),
      'all_four_mirror_lenses_present':all(x in active_lenses for x in MIRROR_ORDER) if max_lanes>=4 else False,
      'priority_semantics':'ATTENTION_ONLY_NOT_EVIDENCE','base_direction_fairness_slot':fairness,
      'base_direction_fairness_lane':fairness_direction,
      'rowan_source_bound_focus':rowan_question or 'UNAVAILABLE_OR_STALE__BASE_QUERIES_ONLY',
      'rowan_council_authority_delta':0,
      'essence_core_bridge_verified':essence_core_verified,
      'essence_core_bridge_receipt_sha256':live.get('essence_core_bridge_receipt_sha256') if essence_core_verified else None,
      'essence_core_scientific_authority_delta':0,
      'scheduler_width':{'max_primary':max_primary,'max_lanes':max_lanes,'static_max_primary':static_max_primary,'static_max_lanes':static_max_lanes},
      'mirror_invariant':'FORWARD_REVERSE_COUNTEREVIDENCE_CONTROL_EACH_CYCLE_WHEN_MAX_LANES_GE_4'
    }
    atomic(pathlib.Path(a.out),eff); print(json.dumps(eff['effective_meta'],ensure_ascii=False))
    return 0
if __name__=='__main__': raise SystemExit(main())