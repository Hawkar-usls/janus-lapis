#!/usr/bin/env python3
"""
JANUS UNIVERSAL BEETLE v1.0

A bounded, resumable, provenance-first research scout for large/public data.
It is intentionally split into two roles:

  SCOUT  -> discover small metadata records from configured public sources
  GRAZER -> keep consuming already-approved large targets in bounded bites

State is external to the code and is designed to live on a dedicated Git branch.
The runner can die after every invocation; the next run resumes from receipts and
checkpoints.

Core law:
    DIRECTION -> DISCOVER -> SCORE -> DEDUPE -> BITE -> RECEIPT -> CHECKPOINT -> NEXT

This tool does NOT promote discoveries to truth. All discovered items are candidates.
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any, Iterable

import requests
from beetle_shard_store import append as append_ledger, latest_row
from beetle_chronosync import ChronoConflict
from beetle_croft_relevance import relevant
from wolfram_public_sources import FEED_URL, REPO_URL, FEED_MAX_BYTES, REPO_MAX_BYTES, discover, validate_final_url
from wolfram_mcp_one_shot import CASES as WOLFRAM_MCP_CASES, MCPHold, MCP_CLIENT_REVISION, one_shot

VERSION = "1.0.0"
UA = "JANUS-Universal-Beetle/1.0 (+https://github.com/Hawkar-usls/janus-lapis)"
DEFAULT_TIMEOUT = 45


def now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def canonical_json(obj: Any) -> bytes:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def sha256_obj(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj)).hexdigest()


def sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8", "replace")).hexdigest()


def load_json(path: pathlib.Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def atomic_json(path: pathlib.Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def safe_https(url: str) -> str:
    p = urllib.parse.urlparse(url)
    if p.scheme != "https" or not p.netloc:
        raise ValueError(f"Only absolute HTTPS URLs are allowed: {url!r}")
    return url


def norm_text(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


def item_id(source: str, url: str, title: str = "") -> str:
    return sha256_text(f"{source}\n{url}\n{title}")[:24]


def session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept": "*/*"})
    return s


@dataclasses.dataclass
class Budget:
    max_requests: int = 24
    max_new_items: int = 40
    max_metadata_bytes: int = 4_000_000
    requests: int = 0
    new_items: int = 0
    metadata_bytes: int = 0

    def can_request(self) -> bool:
        return self.requests < self.max_requests and self.metadata_bytes < self.max_metadata_bytes

    def note_request(self, nbytes: int = 0) -> None:
        self.requests += 1
        self.metadata_bytes += max(0, nbytes)

    def can_add(self) -> bool:
        return self.new_items < self.max_new_items

    def note_add(self) -> None:
        self.new_items += 1


class State:
    def __init__(self, root: pathlib.Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.seen_path = root / "seen.json"
        self.cursor_path = root / "cursors.json"
        self.candidates_path = root / "candidates.parts"
        self.receipts_path = root / "receipts.parts"
        self.latest_path = root / "latest_run.json"
        self.seen: dict[str, dict[str, Any]] = load_json(self.seen_path, {})
        self.cursors: dict[str, Any] = load_json(self.cursor_path, {})
        self.prev_receipt = self._last_receipt_hash()

    def _last_receipt_hash(self) -> str | None:
        last = latest_row(self.root, "receipts")
        return last.get("receipt_sha256") if last else None

    def receipt(self, event: str, payload: dict[str, Any]) -> str:
        body = {
            "schema": "janus.universal_beetle.receipt.v1",
            "tool_version": VERSION,
            "at": now(),
            "event": event,
            "prev_receipt_sha256": self.prev_receipt,
            "payload": payload,
        }
        digest = sha256_obj(body)
        row = {"receipt_sha256": digest, **body}
        append_ledger(self.root, "receipts", row)
        self.prev_receipt = digest
        return digest

    def save(self) -> None:
        atomic_json(self.seen_path, self.seen)
        atomic_json(self.cursor_path, self.cursors)


def keyword_score(direction: dict[str, Any], title: str, summary: str, tags: Iterable[str] = ()) -> tuple[float, list[str]]:
    hay = " ".join([title, summary, " ".join(tags)]).lower()
    hits: list[str] = []
    score = 0.0
    for kw in direction.get("keywords", []):
        k = str(kw).strip().lower()
        if k and k in hay:
            hits.append(k)
            score += 1.0 + min(2.0, len(k) / 24.0)
    for kw in direction.get("priority_keywords", []):
        k = str(kw).strip().lower()
        if k and k in hay:
            hits.append(k)
            score += 3.0
    return score, sorted(set(hits))


def rowan_domain_scope(direction: dict[str, Any], item: dict[str, Any]) -> bool:
    """Reject cross-domain noise only for the dedicated protein-stability lane.

    This is a discovery relevance predicate, NOT a TOPA validation gate.
    Negative controls from protein stability remain eligible. Existing
    durable candidates and other Beetle directions are never rewritten.
    """
    lane=str(direction.get("base_direction_id", direction.get("id",""))).split("::",1)[0]
    if lane!="protein_stability_falsifiers":
        return True
    hay=" ".join((str(item.get("title") or ""),str(item.get("summary") or ""),
                  " ".join(str(t) for t in (item.get("tags") or [])))).casefold()
    identity=any(x in hay for x in ("protein", "proteolysis", "proteome", "proteingym",
                                    "t suboyama", "tsuboyama", "bbc1", "1tg0"))
    changed=any(x in hay for x in ("mutat", "substitut", "variant", "ddg", "ΔΔg".casefold(), "t suboyama",
                                   "tsuboyama", "bbc1", "1tg0"))
    measurement=any(x in hay for x in ("stabil", "proteolys", "thermodynam", "ddg",
                                       "ΔΔg".casefold(), "fold", "assay", "fitness"))
    return identity and changed and measurement


def record_candidate(state: State, budget: Budget, direction: dict[str, Any], item: dict[str, Any]) -> bool:
    if not rowan_domain_scope(direction, item) or not relevant(direction, item):
        return False
    iid = item_id(item["source"], item["url"], item.get("title", ""))
    if iid in state.seen:
        return False
    score, hits = keyword_score(direction, item.get("title", ""), item.get("summary", ""), item.get("tags", []))
    threshold = float(direction.get("min_score", 1.0))
    if score < threshold or not budget.can_add():
        return False
    row = {
        "schema": "janus.universal_beetle.candidate.v1",
        "candidate_id": iid,
        "discovered_at": now(),
        "direction_id": direction["id"],
        "direction_title": direction.get("title", direction["id"]),
        "score": round(score, 4),
        "keyword_hits": hits,
        "epistemic_status": "DISCOVERY_CANDIDATE__NOT_VERIFIED__NO_PROOF_AUTHORITY",
        **item,
    }
    append_ledger(state.root, "candidates", row)
    state.seen[iid] = {
        "first_seen_at": row["discovered_at"],
        "direction_id": direction["id"],
        "source": item["source"],
        "url": item["url"],
        "score": row["score"],
    }
    budget.note_add()
    state.receipt("CANDIDATE_ADDED", {"candidate_id": iid, "direction_id": direction["id"], "score": score, "url": item["url"]})
    return True


def _get(sess: requests.Session, budget: Budget, url: str, **kwargs: Any) -> requests.Response:
    if not budget.can_request():
        raise RuntimeError("request budget exhausted")
    safe_https(url)
    r = sess.get(url, timeout=DEFAULT_TIMEOUT, **kwargs)
    budget.note_request(len(r.content))
    r.raise_for_status()
    return r


def scout_arxiv(sess: requests.Session, state: State, budget: Budget, direction: dict[str, Any], source_cfg: dict[str, Any]) -> None:
    terms = source_cfg.get("query") or " OR ".join(f'all:"{k}"' for k in direction.get("keywords", [])[:6])
    max_results = int(source_cfg.get("max_results", 12))
    url = "https://export.arxiv.org/api/query?" + urllib.parse.urlencode({"search_query": terms, "start": 0, "max_results": max_results, "sortBy": "submittedDate", "sortOrder": "descending"})
    r = _get(sess, budget, url)
    root = ET.fromstring(r.content)
    ns = {"a": "http://www.w3.org/2005/Atom"}
    for e in root.findall("a:entry", ns):
        title = norm_text(e.findtext("a:title", default="", namespaces=ns))
        summary = norm_text(e.findtext("a:summary", default="", namespaces=ns))
        link = e.findtext("a:id", default="", namespaces=ns)
        if not link:
            continue
        tags = [c.attrib.get("term", "") for c in e.findall("a:category", ns)]
        record_candidate(state, budget, direction, {"source": "arxiv", "url": link.replace("http://", "https://"), "title": title, "summary": summary[:4000], "tags": tags, "published": e.findtext("a:published", default=None, namespaces=ns), "updated": e.findtext("a:updated", default=None, namespaces=ns)})


def scout_zenodo(sess: requests.Session, state: State, budget: Budget, direction: dict[str, Any], source_cfg: dict[str, Any]) -> None:
    query = source_cfg.get("query") or " ".join(direction.get("keywords", [])[:5])
    size = int(source_cfg.get("max_results", 12))
    url = "https://zenodo.org/api/records?" + urllib.parse.urlencode({"q": query, "size": size, "sort": "mostrecent"})
    r = _get(sess, budget, url)
    for rec in r.json().get("hits", {}).get("hits", []):
        meta = rec.get("metadata", {})
        rid = rec.get("id")
        if not rid:
            continue
        title = norm_text(meta.get("title", ""))
        desc = re.sub(r"<[^>]+>", " ", meta.get("description", "") or "")
        record_candidate(state, budget, direction, {"source": "zenodo", "url": f"https://zenodo.org/records/{rid}", "title": title, "summary": norm_text(desc)[:4000], "tags": list(meta.get("keywords", []) or []), "published": meta.get("publication_date"), "record_id": rid, "files": [{"key": f.get("key"), "size": f.get("size"), "checksum": f.get("checksum")} for f in rec.get("files", [])[:20]]})


def scout_github(sess: requests.Session, state: State, budget: Budget, direction: dict[str, Any], source_cfg: dict[str, Any]) -> None:
    query = source_cfg.get("query") or " ".join(direction.get("keywords", [])[:4])
    per_page = min(20, int(source_cfg.get("max_results", 12)))
    url = "https://api.github.com/search/repositories?" + urllib.parse.urlencode({"q": query, "sort": "updated", "order": "desc", "per_page": per_page})
    headers = {"Accept": "application/vnd.github+json"}
    token = os.getenv("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    r = _get(sess, budget, url, headers=headers)
    for repo in r.json().get("items", []):
        record_candidate(state, budget, direction, {"source": "github_repository_search", "url": repo.get("html_url"), "title": repo.get("full_name", ""), "summary": norm_text(repo.get("description") or "")[:4000], "tags": repo.get("topics", []) or [], "updated": repo.get("updated_at"), "stars": repo.get("stargazers_count"), "language": repo.get("language")})


def scout_feed(sess: requests.Session, state: State, budget: Budget, direction: dict[str, Any], source_cfg: dict[str, Any]) -> None:
    url = safe_https(source_cfg["url"])
    r = _get(sess, budget, url)
    root = ET.fromstring(r.content)
    if root.tag.endswith("feed"):
        ns = {"a": "http://www.w3.org/2005/Atom"}
        for e in root.findall("a:entry", ns)[: int(source_cfg.get("max_results", 20))]:
            title = norm_text(e.findtext("a:title", default="", namespaces=ns))
            summary = norm_text(e.findtext("a:summary", default="", namespaces=ns) or e.findtext("a:content", default="", namespaces=ns))
            href = ""
            for link in e.findall("a:link", ns):
                if link.attrib.get("rel", "alternate") in {"alternate", ""} and link.attrib.get("href"):
                    href = link.attrib["href"]
                    break
            if href.startswith("http://"):
                href = "https://" + href[len("http://"):]
            if href:
                record_candidate(state, budget, direction, {"source": "feed", "url": href, "title": title, "summary": summary[:4000], "tags": []})
    else:
        for e in root.findall(".//item")[: int(source_cfg.get("max_results", 20))]:
            title = norm_text(e.findtext("title", default=""))
            summary = norm_text(re.sub(r"<[^>]+>", " ", e.findtext("description", default="") or ""))
            link = norm_text(e.findtext("link", default=""))
            if link.startswith("http://"):
                link = "https://" + link[len("http://"):]
            if link:
                record_candidate(state, budget, direction, {"source": "feed", "url": link, "title": title, "summary": summary[:4000], "tags": []})


def scout_wolfram_public(sess: requests.Session, state: State, budget: Budget,
                        direction: dict[str, Any], source_cfg: dict[str, Any]) -> None:
    """Read only official Wolfram public RSS/verified MIT GitHub metadata.

    Never visit wolframalpha.com, use an AppID, follow redirects to other
    origins, copy copyrighted article bodies, or treat candidates as evidence.
    """
    kind = str(source_cfg.get("kind", ""))
    known = {"wolfram_public_feed": (FEED_URL, FEED_MAX_BYTES),
             "wolfram_public_repo": (REPO_URL, REPO_MAX_BYTES)}
    if kind not in known:
        raise ValueError("UNAPPROVED_WOLFRAM_PUBLIC_SOURCE")
    # Public RSS and repository metadata are not a license to hammer the
    # provider during Beetle's 20-minute runs. At most one request/source/day.
    cooldown_key = "wolfram_public_source:" + kind + ":last_attempt"
    previous = state.cursors.get(cooldown_key)
    if isinstance(previous, str):
        try:
            last = dt.datetime.fromisoformat(previous.replace("Z", "+00:00"))
            if last.tzinfo and (dt.datetime.now(dt.timezone.utc) - last).total_seconds() < 86400:
                return
        except ValueError:
            pass
    url, cap = known[kind]
    if not budget.can_request():
        raise RuntimeError("request budget exhausted")
    # Bound network bytes BEFORE materialization, reject redirects to arbitrary
    # domains, and avoid treating an error page as a successful public source.
    state.cursors[cooldown_key] = now()
    with sess.get(url, timeout=20, allow_redirects=False, stream=True,
                  headers={"Accept": "application/rss+xml, application/atom+xml, application/json"}) as r:
        validate_final_url(url, r.url)
        if r.status_code != 200:
            budget.note_request(0)
            raise RuntimeError("WOLFRAM_PUBLIC_SOURCE_UNAVAILABLE")
        pieces = []
        nbytes = 0
        try:
            for piece in r.iter_content(chunk_size=8192):
                nbytes += len(piece)
                if nbytes > cap:
                    raise ValueError("WOLFRAM_PUBLIC_SOURCE_TOO_LARGE")
                pieces.append(piece)
        finally:
            budget.note_request(nbytes)
        body = b"".join(pieces)
    rows = discover(kind, body, max_results=min(3, max(1, int(source_cfg.get("max_results", 3)))))
    for item in rows:
        if not budget.can_add():
            break
        record_candidate(state, budget, direction, item)


def scout_wolfram_mcp_once(sess: requests.Session, state: State, budget: Budget,
                          direction: dict[str, Any], source_cfg: dict[str, Any]) -> None:
    """One credential-free official Wolfram MCP probe per source-bound question.

    Fails closed, and pauses seven days after network/provider errors rather
    than repeatedly polling a free personal-use computation endpoint.
    """
    case_id = str(source_cfg.get("case", ""))
    if case_id not in WOLFRAM_MCP_CASES:
        raise ValueError("WOLFRAM_MCP_CASE_NOT_PREAPPROVED")
    if budget.max_requests - budget.requests < 4:
        return
    title = "Wolfram Cloud MCP quantum Zeno one-shot: " + case_id
    origin_url = "https://www.wolfram.com/ai/mcp/cloud/"
    iid = item_id("wolfram_cloud_mcp_one_shot", origin_url, title)
    if iid in state.seen:
        return  # Already fetched; never keep draining free Wolfram quotas
    cooldown_key = "wolfram_mcp_once:" + case_id + ":" + MCP_CLIENT_REVISION + ":last_attempt"
    previous = state.cursors.get(cooldown_key)
    if isinstance(previous, str):
        try:
            last = dt.datetime.fromisoformat(previous.replace("Z", "+00:00"))
            if last.tzinfo and (dt.datetime.now(dt.timezone.utc) - last).total_seconds() < 604800:
                return
        except ValueError:
            pass
    state.cursors[cooldown_key] = now()
    try:
        result = one_shot(case_id, sess, note_request=budget.note_request)
    except MCPHold as exc:
        state.receipt("WOLFRAM_MCP_ONE_SHOT_HOLD",
                      {"query_id": case_id, "reason": str(exc)[:120],
                       "retry_after_days": 7, "provider_raw_output_persisted": False})
        return
    # The provider result itself is never saved. This is metadata about a
    # successful MCP call, not a physics or prediction proof.
    item = {
        "source": "wolfram_cloud_mcp_one_shot",
        "url": origin_url,
        "title": title,
        "summary": "Official Wolfram Cloud MCP responded to bounded public quantum Zeno math query; no raw result retained",
        "tags": ["Wolfram", "quantum", "quantum Zeno", "measurement", "provenance"],
        "mcp_attestation": result,
        "epistemic_limit": "ONE_TOOL_RESPONSE_NOT_INDEPENDENT_SCIENTIFIC_VERIFICATION",
    }
    if record_candidate(state, budget, direction, item):
        math_checked = result.get("provider_math_answer_verified") is True
        receipt_event = (
            "WOLFRAM_MCP_MATH_VERIFIED" if math_checked
            else "WOLFRAM_MCP_KEYLESS_RECEIVED"
        )
        receipt_hash = state.receipt(receipt_event,
                      {"candidate_id": iid, "query_id": case_id,
                       "provider_content_sha256": result["provider_content_sha256"],
                       "numeric_verification_status": result.get("provider_math_verification_status"),
                       "physical_retrocausality_proven": False})
        # Source-bound small receipt for JANUS Ocean. Never write provider
        # content or the provider's numeric output. Never overwrite a run.
        if case_id in ("zeno_n2_verified_v1", "zeno_n4_unconditional_v3"):
            v3_case = case_id == "zeno_n4_unconditional_v3"
            attestation = {
                "schema": ("janus.beetle.wolfram_ocean_math_attestation.v3"
                           if v3_case else "janus.beetle.wolfram_ocean_math_attestation.v1"),
                "experiment_id": ("JANUS-ZENO-TEMPORAL-002"
                                  if v3_case else "JANUS-ZENO-TEMPORAL-001"),
                "query_id": case_id,
                "research_query": WOLFRAM_MCP_CASES[case_id]["query"],
                "independent_reference": WOLFRAM_MCP_CASES[case_id]["public_reference"],
                "verified_arithmetic_match": math_checked,
                "verification_status": result["provider_math_verification_status"],
                "mcp_provider_response_sha256": result["provider_content_sha256"],
                "beetle_receipt_sha256": receipt_hash,
                "beetle_candidate_id": iid,
                "created_utc": now(),
                "provider_endpoint": "https://agenttools.wolfram.com/mcp",
                "provider_raw_result_retained": False,
                "future_outcomes_transmitted": False,
                "live_external_arithmetic_only": True,
                "physical_retrocausality_proven": False,
                "production_model_promoted": False,
            }
            if v3_case:
                attestation.update({
                    "physical_observable": "N4_FINAL_ZERO_WITH_EARLIER_RESULTS_UNREAD",
                    "competing_observable_not_equal": "N4_ALL_FOUR_ZERO",
                    "zeno_cpu_v3_report_sha256": "fc93a5f12690cb969b68aea55fdf06dbe8c2e13a4b120add5c735890b5c8d8a2",
                    "older_v1_attestation_overwritten": False,
                })
            receipt_path = state.root / "wolfram_math" / (case_id + ".json")
            if receipt_path.exists():
                raise ValueError("WOLFRAM_ATTESTATION_OVERWRITE_REFUSED")
            atomic_json(receipt_path, attestation)


def scout_heritage(sess, state, budget, direction, source_cfg):
    from beetle_heritage_scout import scout
    return scout(sess, state, budget, direction, source_cfg, record_candidate)


SCOUTERS = {"janus_heritage": scout_heritage, "arxiv": scout_arxiv, "zenodo": scout_zenodo, "github": scout_github,
            "feed": scout_feed,
            "wolfram_public_feed": scout_wolfram_public,
            "wolfram_public_repo": scout_wolfram_public,
            "wolfram_mcp_once": scout_wolfram_mcp_once}


def run_scout(config: dict[str, Any], state: State, only_direction: str | None,
              checkpoint=None) -> dict[str, Any]:
    g = config.get("global_budget", {})
    budget = Budget(max_requests=int(g.get("max_requests_per_run", 24)), max_new_items=int(g.get("max_new_candidates_per_run", 40)), max_metadata_bytes=int(g.get("max_metadata_bytes_per_run", 4_000_000)))
    sess = session()
    errors: list[dict[str, str]] = []
    started = now()
    for d in config.get("directions", []):
        if not d.get("enabled", True) or (only_direction and d.get("id") != only_direction):
            continue
        for src in d.get("sources", []):
            if not src.get("enabled", True):
                continue
            fn = SCOUTERS.get(src.get("kind"))
            if not fn:
                errors.append({"direction": d.get("id", "?"), "source": str(src.get("kind")), "error": "unsupported source kind"})
                continue
            if not budget.can_request() or not budget.can_add():
                break
            try:
                fn(sess, state, budget, d, src)
            except ChronoConflict:
                # A proven historical conflict must stop normal projection/routing.
                raise
            except Exception as exc:
                err = {"direction": d.get("id", "?"), "source": str(src.get("kind")), "error": f"{type(exc).__name__}: {exc}"}
                errors.append(err)
                state.receipt("SCOUT_SOURCE_ERROR", err)
        # A completed direction is an independently validated progress cut.
        # Propagate persistence failures; never treat them as source errors.
        if checkpoint is not None:
            checkpoint()
    summary = {"started_at": started, "finished_at": now(), "requests": budget.requests, "metadata_bytes": budget.metadata_bytes, "new_candidates": budget.new_items, "errors": errors}
    state.receipt("SCOUT_RUN_COMPLETE", summary)
    state.save()
    return summary


def run_grazers(config: dict[str, Any], state: State, repo_root: pathlib.Path,
                only_task: str | None, checkpoint=None) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    for task in config.get("grazer_tasks", []):
        if not task.get("enabled", True):
            continue
        tid = task.get("id")
        if only_task and tid != only_task:
            continue
        kind = task.get("kind")
        if kind == "uwa_hdf5_channel":
            src = safe_https(task["url"])
            out_dir = state.root / "grazers" / tid
            cmd = [sys.executable, str(repo_root / "tools" / "ocean_beetle.py"), "uwa-channel", src, "--bite", str(int(task.get("bite", 64))), "--max-bites", str(int(task.get("max_bites_per_run", 1))), "--include-tracking", "--block-size", str(int(task.get("block_size", 1_048_576))), "--max-cache-blocks", str(int(task.get("max_cache_blocks", 8))), "--out-dir", str(out_dir)]
            try:
                p = subprocess.run(cmd, cwd=repo_root, capture_output=True, text=True, timeout=int(task.get("timeout_seconds", 900)))
                payload = {"task_id": tid, "kind": kind, "returncode": p.returncode, "stdout_tail": p.stdout[-5000:], "stderr_tail": p.stderr[-3000:]}
                state.receipt("GRAZER_RUN", payload)
                results.append(payload)
            except Exception as exc:
                payload = {"task_id": tid, "kind": kind, "error": f"{type(exc).__name__}: {exc}"}
                state.receipt("GRAZER_ERROR", payload)
                results.append(payload)
        elif kind == "http_range_text":
            url = safe_https(task["url"])
            cursor_key = f"grazer:{tid}:byte_offset"
            start = int(state.cursors.get(cursor_key, 0))
            bite_bytes = int(task.get("bite_bytes", 262_144))
            end = start + bite_bytes - 1
            try:
                r = requests.get(url, headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}, timeout=DEFAULT_TIMEOUT)
                if r.status_code not in (200, 206):
                    r.raise_for_status()
                if r.status_code == 200 and start > 0:
                    raise RuntimeError("server ignored Range on a resumed task")
                body = r.content
                if r.status_code == 206:
                    content_range = r.headers.get("Content-Range", "")
                    expected_prefix = f"bytes {start}-"
                    if not content_range.startswith(expected_prefix):
                        raise RuntimeError(f"invalid Content-Range for requested offset {start}")
                    actual_range = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+|\*)", content_range)
                    if (not actual_range or int(actual_range.group(1)) != start
                            or int(actual_range.group(2)) + 1 - start != len(body)):
                        raise RuntimeError("HTTP partial range boundaries do not match returned bytes")
                    if len(body) > bite_bytes:
                        raise RuntimeError("HTTP partial response exceeded approved bite size")
                if r.status_code == 200 and len(body) > bite_bytes:
                    raise RuntimeError("server ignored bounded byte request; refusing oversized body")
                actual_end = start + len(body)
                digest = hashlib.sha256(body).hexdigest()
                chunk_dir = state.root / "grazers" / tid / "chunks"
                chunk_dir.mkdir(parents=True, exist_ok=True)
                (chunk_dir / f"{start:012d}-{actual_end:012d}.bin").write_bytes(body)
                state.cursors[cursor_key] = actual_end
                payload = {"task_id": tid, "kind": kind, "range": [start, actual_end], "sha256": digest, "bytes": len(body), "http_status": r.status_code}
                state.receipt("GRAZER_BITE", payload)
                results.append(payload)
            except Exception as exc:
                payload = {"task_id": tid, "kind": kind, "error": f"{type(exc).__name__}: {exc}"}
                state.receipt("GRAZER_ERROR", payload)
                results.append(payload)
        else:
            payload = {"task_id": tid, "kind": str(kind), "error": "unsupported grazer kind"}
            state.receipt("GRAZER_ERROR", payload)
            results.append(payload)
        if checkpoint is not None:
            checkpoint()
    state.save()
    return {"finished_at": now(), "tasks": results}


def main() -> int:
    ap = argparse.ArgumentParser(description="JANUS Universal Beetle")
    ap.add_argument("--config", default="data/beetle/directions.json")
    ap.add_argument("--state-dir", default="beetle-state")
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--direction", default=None)
    ap.add_argument("--grazer-task", default=None)
    ap.add_argument("--mode", choices=["scout", "graze", "both"], default="both")
    ap.add_argument('--durable-state-git-root', default=None,
                    help='optional isolated beetle-state checkout for mid-run pushes')
    ap.add_argument('--checkpoint-baseline', default=None,
                    help='pre-run verified baseline for durable mid-run checkpoint')
    args = ap.parse_args()

    repo_root = pathlib.Path(args.repo_root).resolve()
    config_path = pathlib.Path(args.config)
    if not config_path.is_absolute():
        config_path = repo_root / config_path
    state_dir = pathlib.Path(args.state_dir)
    if not state_dir.is_absolute():
        state_dir = repo_root / state_dir

    config = json.loads(config_path.read_text(encoding="utf-8"))
    if config.get("schema") != "janus.universal_beetle.directions.v1":
        raise SystemExit("Unsupported or missing config schema")
    state = State(state_dir)
    state.receipt("RUN_START", {"mode": args.mode, "direction": args.direction, "grazer_task": args.grazer_task, "config_sha256": hashlib.sha256(config_path.read_bytes()).hexdigest()})

    checkpoint = None
    if args.durable_state_git_root is not None or args.checkpoint_baseline is not None:
        if args.durable_state_git_root is None or args.checkpoint_baseline is None:
            raise ValueError('durable mid-run checkpoint requires Git root and baseline together')

        def checkpoint() -> None:
            state.save()
            result = subprocess.run([
                sys.executable, str(repo_root / 'tools' / 'beetle_partial_checkpoint.py'),
                'live', '--state-dir', str(state.root),
                '--baseline', args.checkpoint_baseline,
                '--git-root', args.durable_state_git_root,
                '--run-id', os.environ.get('GITHUB_RUN_ID', '0'),
            ], cwd=repo_root, check=True, capture_output=True, text=True)
            print(result.stdout.strip(), flush=True)

    out: dict[str, Any] = {"tool": "JANUS UNIVERSAL BEETLE", "version": VERSION, "started_at": now(), "mode": args.mode}
    if args.mode in {"scout", "both"}:
        out["scout"] = run_scout(config, state, args.direction, checkpoint)
    if args.mode in {"graze", "both"}:
        out["graze"] = run_grazers(config, state, repo_root, args.grazer_task, checkpoint)
    out["finished_at"] = now()
    out["receipt_head"] = state.prev_receipt
    atomic_json(state.latest_path, out)
    state.receipt("RUN_COMPLETE", {"finished_at": out["finished_at"], "receipt_head_before_complete": out["receipt_head"]})
    state.save()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
