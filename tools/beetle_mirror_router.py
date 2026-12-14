#!/usr/bin/env python3
from __future__ import annotations
import argparse, datetime as dt, hashlib, json, pathlib, re
from typing import Any
from beetle_shard_store import ledger_paths
from beetle_croft_relevance import relevant

LENSES=("FORWARD","REVERSE","COUNTEREVIDENCE","CONTROL")
MAX_BATCH_BYTES=4_000_000  # Must agree with every Beetle memory receiver.

def now(): return dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00','Z')
def safe_repo(repo:str)->str: return re.sub(r'[^A-Za-z0-9_.-]+','__',repo)
def load_json(p:pathlib.Path,default):
    if not p.exists(): return default
    return json.loads(p.read_text(encoding='utf-8'))
def atomic(p:pathlib.Path,obj:Any):
    p.parent.mkdir(parents=True,exist_ok=True); tmp=p.with_suffix(p.suffix+'.tmp')
    tmp.write_text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8'); tmp.replace(p)
def canon(obj): return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()
def encoded(obj): return (json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+'\n').encode('utf-8')
def queue_batch(directory:pathlib.Path,repo:str,payload:dict[str,Any],created_at:str)->int:
    """Keep every new snapshot addressable until the receiver acknowledges it.

    The queue and immutable batch are committed together on beetle-state.  A
    receiver that wakes hourly can therefore replay all 20-minute snapshots.
    """
    if len(encoded(payload))>MAX_BATCH_BYTES:
        raise ValueError(f'Beetle delivery batch exceeds receiver limit: {repo}')
    path=directory/'delivery.json'; queue=load_json(path,{
      'schema':'janus.beetle.delivery_queue.v1','target_repository':repo,
      'next_sequence':1,'entries':[]})
    if queue.get('schema')!='janus.beetle.delivery_queue.v1' or queue.get('target_repository')!=repo:
        raise ValueError(f'invalid delivery queue for {repo}')
    entries=queue.get('entries')
    if not isinstance(entries,list) or queue.get('next_sequence')!=len(entries)+1:
        raise ValueError(f'broken delivery sequence for {repo}')
    for index,item in enumerate(entries,1):
        if item.get('sequence')!=index: raise ValueError(f'noncontiguous delivery sequence for {repo}')
    bid=payload['batch_id']; batch_path=directory/'batches'/f'{bid}.json'
    if batch_path.exists():
        if load_json(batch_path,None)!=payload:
            raise ValueError(f'immutable batch collision: {repo}/{bid}')
    else:
        atomic(batch_path,payload)
    digest=hashlib.sha256(batch_path.read_bytes()).hexdigest()
    previous=next((e for e in entries if e['batch_id']==bid),None)
    if previous:
        if previous['sha256']!=digest: raise ValueError(f'batch hash drift: {repo}/{bid}')
        return int(previous['sequence'])
    sequence=queue['next_sequence']
    entries.append({'sequence':sequence,'batch_id':bid,'sha256':digest,'created_at':created_at})
    queue['next_sequence']=sequence+1
    atomic(path,queue)
    return sequence

def make_packet(repo:str,items:list[dict[str,Any]],snapshot_cap:int,
                fragment_index:int,fragment_count:int,snapshot_items_total:int)->dict[str,Any]:
    """Commit to *all* routed bytes, including metadata, not only context IDs.

    Previously a fixed set of IDs with an updated summary reused a batch ID
    but had different bytes, permanently colliding with an immutable package.
    """
    body={'schema':'janus.beetle.repo_memory_batch.v1','target_repository':repo,
          'items':items,'selection':'BALANCED_LENS_ROLLING_TOP','snapshot_cap':snapshot_cap,
          'fragment_index':fragment_index,'fragment_count':fragment_count,
          'snapshot_items_total':snapshot_items_total,
          'claim_ceiling':'DISCOVERY_MEMORY_ONLY__TARGET_REPO_MUST_VERIFY_INDEPENDENTLY'}
    bid=hashlib.sha256(canon(body)).hexdigest()[:20]
    return {'batch_id':bid,**body}

def queue_snapshot(directory:pathlib.Path,repo:str,selected:list[dict[str,Any]],
                   snapshot_cap:int,created_at:str,*,max_bytes:int=MAX_BATCH_BYTES)->list[tuple[dict[str,Any],int]]:
    """Preserve an oversize snapshot as several immutable receiver-sized parts.

    All parts are validated before the first queue mutation. The receiver
    replays the parts in order, so no selected context is silently discarded.
    Full raw discovery evidence remains in the sharded Beetle source store.
    """
    if not 1<=max_bytes<=MAX_BATCH_BYTES or not selected:
        raise ValueError('invalid Beetle snapshot size or empty selection')
    fragments:list[list[dict[str,Any]]]=[]
    current:list[dict[str,Any]]=[]
    # Conservative estimate reserves sufficient decimal digits for *any*
    # fragment index/count before publishing the final content-addressed ID.
    upper=len(selected)
    for item in selected:
        trial=current+[item]
        probe=make_packet(repo,trial,snapshot_cap,upper,upper,len(selected))
        if len(encoded(probe))>max_bytes:
            if not current:
                raise ValueError(f'single Beetle discovery exceeds receiver limit: {repo}')
            fragments.append(current)
            current=[item]
            probe=make_packet(repo,current,snapshot_cap,upper,upper,len(selected))
            if len(encoded(probe))>max_bytes:
                raise ValueError(f'single Beetle discovery exceeds receiver limit: {repo}')
        else:
            current=trial
    if current:
        fragments.append(current)
    packets=[make_packet(repo,items,snapshot_cap,index,len(fragments),len(selected))
             for index,items in enumerate(fragments,1)]
    if any(len(encoded(packet))>max_bytes for packet in packets):
        raise ValueError('Beetle fragment planning exceeded receiver cap')
    # No queue change before every fragment passes the size/address checks.
    return [(packet,queue_batch(directory,repo,packet,created_at)) for packet in packets]
def preview_text(value:Any,limit:int)->str:
    return str(value or '')[:limit]
def preview_list(value:Any,limit:int=32)->list[str]:
    return [preview_text(x,100) for x in value[:limit]] if isinstance(value,list) else []
def to_item(c:dict[str,Any],repo:str)->dict[str,Any]:
    # A preview is not the archived raw source. Bound every untrusted text
    # field before it enters a cross-repository Git blob; retain its full
    # source hash for independent lookup against the sharded source archive.
    item={
      'schema':'janus.beetle.repo_memory_item.v2','target_repository':repo,
      'candidate_id':preview_text(c.get('candidate_id'),128),'context_id':preview_text(c.get('context_id'),128),
      'direction_id':preview_text(c.get('direction_id'),256),
      'base_direction_id':preview_text(c.get('base_direction_id',c.get('direction_id')),256),
      'mirror_lens':c.get('mirror_lens','FORWARD'),
      'direction_title':preview_text(c.get('direction_title',c.get('direction_id')),256),
      'source':preview_text(c.get('source'),120),'url':preview_text(c.get('url'),1500),
      'title':preview_text(c.get('title'),300),'summary':preview_text(c.get('summary'),6000),
      'tags':preview_list(c.get('tags',[])),'score':c.get('context_score'),
      'keyword_hits':preview_list(c.get('context_keyword_hits',[])),
      'source_published':preview_text(c.get('published'),80),
      'source_updated':preview_text(c.get('updated'),80),
      'epistemic_status':'DISCOVERY_INBOX__UNVERIFIED__NO_PROOF_AUTHORITY',
      'source_context_sha256':hashlib.sha256(canon(c)).hexdigest(),
      'delivery_preview_only':True,
      'firewall':['ROUTED_NE_VERIFIED','INBOX_NE_EVIDENCE','PRIORITY_NE_TRUTH','MIRROR_LENS_NE_CONFIRMATION','SAME_SOURCE_CONTEXTS_NE_INDEPENDENT_SOURCES']
    }
    item['delivery_preview_truncated']=any([
        len(str(c.get('summary') or ''))>6000, len(str(c.get('title') or ''))>300,
        len(str(c.get('url') or ''))>1500,
        any(isinstance(c.get(k),list) and len(c[k])>32 for k in ('tags','context_keyword_hits')),
    ])
    return item
def compact(items:list[dict[str,Any]],limit:int,seen:dict|None=None,repo:str='')->list[dict[str,Any]]:
    seen=seen or {}
    quota=max(1,limit//len(LENSES)); chosen=[]; ids=set()
    for pending in (True,False):
        ranked=sorted((x for x in items if (f"{x.get('context_id')}|{repo}" not in seen)==pending),
                      key=lambda x:(float(x.get('score') or 0),str(x.get('context_id') or '')),reverse=True)
        for lens in LENSES:
            lane=[x for x in ranked if x.get('mirror_lens')==lens]
            for x in lane[:quota]:
                if len(chosen)>=limit: break
                cid=x.get('context_id')
                if cid not in ids: chosen.append(x); ids.add(cid)
        for x in ranked:
            if len(chosen)>=limit: break
            cid=x.get('context_id')
            if cid not in ids: chosen.append(x); ids.add(cid)
    return chosen[:limit]

def read_window(root:pathlib.Path,limit:int,cursor:dict)->tuple[list[dict],dict]:
    paths=ledger_paths(root,'contexts')
    if not paths: return [],{}
    name=cursor.get('file',paths[0].name); offset=cursor.get('offset',0)
    names=[p.name for p in paths]
    end_name=cursor.get('end_file',names[-1])
    # Migration changes ledger filenames; route_seen makes a bounded replay safe.
    if name not in names or end_name not in names:
        name=names[0]; offset=0; cursor={}; end_name=names[-1]
    if type(offset) is not int or offset<0: raise ValueError('invalid routing cursor offset')
    if 'end_offset' in cursor:
        end_offset=cursor['end_offset']
    else:
        with paths[-1].open('rb') as f:
            data=f.read()
        end_offset=data.rfind(b'\n')+1
    if type(end_offset) is not int or end_offset<0:
        raise ValueError('invalid routing cursor boundary')
    index=names.index(name); end_index=names.index(end_name); rows=[]
    if index>end_index or end_offset>paths[end_index].stat().st_size:
        raise ValueError('routing cursor boundary beyond ledger')
    if offset and index < len(paths):
        with paths[index].open('rb') as f:
            f.seek(offset-1)
            if f.read(1)!=b'\n': raise ValueError('routing cursor is not at a record boundary')
    while index<=end_index and len(rows)<limit:
        path=paths[index]
        with path.open('rb') as f:
            end=end_offset if index==end_index else path.stat().st_size
            if index<end_index and end:
                f.seek(end-1)
                if f.read(1)!=b'\n': raise ValueError('unterminated record before routing boundary')
            if offset>end: raise ValueError('routing cursor beyond ledger')
            f.seek(offset)
            while len(rows)<limit and f.tell()<end:
                line=f.readline()
                if not line or not line.endswith(b'\n'): raise ValueError('incomplete context record')
                offset=f.tell()
                if offset>end: raise ValueError('routing cursor boundary inside record')
                try:
                    row=json.loads(line)
                    rows.append(row if isinstance(row,dict) else {})
                except (ValueError,UnicodeDecodeError):
                    rows.append({})
        if offset==end:
            index+=1; offset=0
        elif len(rows)>=limit:
            break
        else:
            raise ValueError('routing cursor could not read ledger')
    if index>end_index: return rows,{}
    return rows,{'file':paths[index].name,'offset':offset,'end_file':end_name,'end_offset':end_offset}

def route_map(effective:dict,base:dict)->dict:
    if not isinstance(base,dict) or not isinstance(base.get('directions'),list) or not base['directions']:
        raise ValueError('invalid or missing base directions')
    if not isinstance(effective,dict) or not isinstance(effective.get('directions'),list):
        raise ValueError('invalid effective directions')
    active={d['id']:d for d in effective['directions'] if isinstance(d,dict) and isinstance(d.get('id'),str)}
    bases={d['id']:d for d in base['directions'] if isinstance(d,dict) and isinstance(d.get('id'),str)}
    meta=effective.get('effective_meta',{})
    if not isinstance(meta,dict): raise ValueError('invalid effective metadata')
    adhoc_ids=meta.get('ad_hoc_direction_ids',[])
    raw_allow=meta.get('allowed_target_repositories',[])
    if not isinstance(adhoc_ids,list) or not all(isinstance(x,str) for x in adhoc_ids):
        raise ValueError('invalid ad-hoc direction authorization')
    if not isinstance(raw_allow,list) or not all(isinstance(x,str) for x in raw_allow):
        raise ValueError('invalid target allowlist')
    allowed=set(raw_allow); routes={}
    for did,d in bases.items():
        if not d.get('enabled',True): continue
        selected_base=active.get(did)
        if selected_base is not None and not selected_base.get('enabled',True): continue
        base_targets=d.get('target_repositories',[])
        if not isinstance(base_targets,list) or not all(isinstance(x,str) for x in base_targets):
            raise ValueError(f'invalid targets for {did}')
        if selected_base is not None:
            selected_targets=selected_base.get('target_repositories',[])
            if not isinstance(selected_targets,list): raise ValueError(f'invalid selected targets for {did}')
            base_targets=[r for r in base_targets if r in selected_targets]
        for lens in d.get('mirror_lenses',base.get('default_mirror_lenses',['FORWARD'])):
            lane=f'{did}::{lens}'; selected=active.get(lane)
            if selected is not None and not selected.get('enabled',True): continue
            targets=base_targets
            if selected is not None:
                selected_targets=selected.get('target_repositories',[])
                if not isinstance(selected_targets,list): raise ValueError(f'invalid selected targets for {lane}')
                targets=[r for r in targets if r in selected_targets]
            routes[lane]=targets
        routes[did]=base_targets
    for lane,d in active.items():
        did=lane.split('::',1)[0]
        if (did not in bases and did in adhoc_ids and
                d.get('base_direction_id',did)==did and d.get('enabled',True)):
            targets=d.get('target_repositories',[])
            if not isinstance(targets,list) or not all(isinstance(x,str) for x in targets):
                raise ValueError(f'invalid ad-hoc targets for {lane}')
            routes[lane]=[r for r in targets if r in allowed]
    return routes

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--state-dir',required=True); ap.add_argument('--effective-config',required=True); ap.add_argument('--base-config',required=True); ap.add_argument('--max-contexts',type=int,default=1200); ap.add_argument('--max-items-per-repo',type=int,default=48); a=ap.parse_args()
    if a.max_contexts<1 or a.max_items_per_repo<1: ap.error('limits must be positive')
    root=pathlib.Path(a.state_dir); cfg=load_json(pathlib.Path(a.effective_config),{})
    base=load_json(pathlib.Path(a.base_config),{})
    routes=route_map(cfg,base)
    seen_path=root/'route_seen.json'; seen=load_json(seen_path,{})
    cursor_path=root/'route_cursor.json'
    cursor=load_json(cursor_path,{})
    rows,next_cursor=read_window(root,a.max_contexts,cursor)
    eligible:dict[str,list[dict[str,Any]]]={}
    for c in rows:
        did=c.get('direction_id'); cid=c.get('candidate_id'); ctx=c.get('context_id')
        if not did or not cid or not ctx or did not in routes or not relevant({'id':did},c): continue
        for repo in routes[did]: eligible.setdefault(repo,[]).append(to_item(c,repo))
    summary={'schema':'janus.beetle.mirror_router.run.v3','at':now(),'repositories':{},'total_snapshot_items':0,'total_newly_selected_contexts':0,'input':'contexts.parts/','snapshot_cap_per_repo':a.max_items_per_repo}
    for repo,items in sorted(eligible.items()):
        selected=[x for x in compact(items,a.max_items_per_repo,seen,repo)
                  if f"{x['context_id']}|{repo}" not in seen]
        if not selected: continue
        d=root/'mirrors'/safe_repo(repo)
        sent=queue_snapshot(d,repo,selected,a.max_items_per_repo,summary['at'])
        payload,sequence=sent[-1]
        bid=payload['batch_id']
        atomic(d/'latest.json',payload)  # legacy readers see a labelled final fragment
        new_count=0; lens_counts={lens:0 for lens in LENSES}
        for x in selected:
            lens=str(x.get('mirror_lens','FORWARD')); lens_counts[lens]=lens_counts.get(lens,0)+1
            token=f"{x['context_id']}|{repo}"
            if token not in seen:
                new_count+=1; seen[token]={'first_selected_at':summary['at'],'direction_id':x.get('direction_id'),'context_id':x.get('context_id')}
        summary['repositories'][repo]={'batch_id':bid,'delivery_sequence':sequence,
            'batch_ids':[packet['batch_id'] for packet,_ in sent],
            'delivery_sequences':[seq for _,seq in sent],
            'fragment_count':len(sent),'snapshot_items':len(selected),
            'newly_selected_contexts':new_count,'lens_counts':lens_counts,'eligible_contexts':len(items)}
        summary['total_snapshot_items']+=len(selected); summary['total_newly_selected_contexts']+=new_count
    pending=any(f"{x['context_id']}|{repo}" not in seen for repo,items in eligible.items() for x in items)
    atomic(seen_path,seen); atomic(cursor_path,cursor if pending else next_cursor); atomic(root/'latest_routing.json',summary); print(json.dumps(summary,ensure_ascii=False)); return 0
if __name__=='__main__': raise SystemExit(main())
