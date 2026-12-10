"""CHRONOS SCAVENGER R3.1: pinned public JANUS heritage discovery only.

Historical donor ideas are hypotheses, not proof, training examples, executable
instructions or authority. Never fetch the donor PC or load donor models.
"""
from __future__ import annotations

import hashlib
import json
import re

COMMIT = "f35b56b0a560b1336b897966f73204e94ff32d20"
BLOB = "6268361bd1320c6e706456aca3b6aa07bfd82ea8"
PATH = "data/JANUS-HERITAGE-BEETLE-TEMPORAL-MEMORY-CATALOG-2026-12-10-v1.0.json"
URL = f"https://raw.githubusercontent.com/Hawkar-usls/janus-meta-registry/{COMMIT}/{PATH}"
SOURCE_URL = f"https://github.com/Hawkar-usls/janus-meta-registry/blob/{COMMIT}/{PATH}"
MAX_BYTES = 128_000
MAX_NEW = 8
LANE = "heritage_temporal_archaeology"


def read_catalog(sess, budget):
    if not budget.can_request():
        raise ValueError("HERITAGE_REQUEST_BUDGET")
    remaining = min(MAX_BYTES, budget.max_metadata_bytes - budget.metadata_bytes)
    if remaining <= 0:
        raise ValueError("HERITAGE_BYTE_BUDGET")
    budget.note_request()
    raw = bytearray()
    with sess.get(URL, timeout=(10, 30), stream=True, allow_redirects=False,
                  headers={"Accept": "application/json", "Accept-Encoding": "identity"}) as response:
        if response.status_code != 200:
            raise ValueError("HERITAGE_HTTP_STATUS")
        if response.headers.get("Content-Encoding", "identity").lower() != "identity":
            raise ValueError("HERITAGE_ENCODING")
        while len(raw) < remaining:
            chunk = response.raw.read(min(4096, remaining - len(raw)))
            if not chunk:
                break
            budget.metadata_bytes += len(chunk)
            raw.extend(chunk)
        if len(raw) == remaining:
            raise ValueError("HERITAGE_BYTE_LIMIT")
    raw = bytes(raw)
    git_blob = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
    if git_blob != BLOB:
        raise ValueError("HERITAGE_BLOB_MISMATCH")
    doc = json.loads(raw)
    if doc.get("schema") != "janus.heritage.idea_catalog.v1":
        raise ValueError("HERITAGE_SCHEMA")
    authority = doc.get("authority", {})
    if any(authority.get(k) is not False for k in
           ("command", "runtime", "science", "knowledge_write", "production_model_change")) or authority.get("gs_delta") != 0:
        raise ValueError("HERITAGE_AUTHORITY")
    ideas = doc.get("ideas")
    if not isinstance(ideas, list) or len(ideas) != 30:
        raise ValueError("HERITAGE_IDEA_COUNT")
    ids = set()
    for row in ideas:
        if not isinstance(row, dict):
            raise ValueError("HERITAGE_ROW")
        iid = row.get("id")
        if not isinstance(iid, str) or not re.fullmatch(r"I[0-9]{2}", iid) or iid in ids:
            raise ValueError("HERITAGE_ID")
        ids.add(iid)
        if row.get("priority") not in ("P0", "P1", "P2") or row.get("status") != "PROPOSED_NOT_IMPLEMENTED":
            raise ValueError("HERITAGE_STATUS")
        for k in ("title", "proposal", "exam"):
            if not isinstance(row.get(k), str) or not 1 <= len(row[k]) <= 2000:
                raise ValueError("HERITAGE_TEXT")
        if not isinstance(row.get("sources"), list) or not row["sources"] or not all(
                isinstance(v, str) and re.fullmatch(r"[A-Z][0-9]{2}", v) for v in row["sources"]):
            raise ValueError("HERITAGE_SOURCE_IDS")
    line_numbers = {}
    for n, line in enumerate(raw.decode("utf-8").splitlines(), 1):
        m = re.fullmatch(r'\s*"id": "(I[0-9]{2})",\s*', line)
        if m:
            if m.group(1) in line_numbers:
                raise ValueError("HERITAGE_LINE_DUPLICATE")
            line_numbers[m.group(1)] = n
    if set(line_numbers) != ids:
        raise ValueError("HERITAGE_LINE_BINDING")
    return sorted(ideas, key=lambda row: (row["priority"], row["id"])), hashlib.sha256(raw).hexdigest(), line_numbers


def catalogue_item(row, digest, line_numbers):
    iid = row["id"]
    # Stable URL and title across mirror lenses and repeated observations.
    # Only curated public idea fields; never donor paths, weights or raw content.
    item = {
        "source": "janus_heritage_catalog",
        "url": SOURCE_URL + "#L" + str(line_numbers[iid]),
        "title": "JANUS heritage " + iid + ": " + row["title"],
        "summary": "Historical proposal only. " + row["proposal"] + " Proposed exam: " + row["exam"],
        "tags": ["heritage", "temporal memory", "provenance", "discovery", "historical proposal"],
        "heritage_idea_id": iid,
        "heritage_source_ids": row["sources"],
        "heritage_catalog_commit": COMMIT,
        "heritage_catalog_blob": BLOB,
        "heritage_catalog_sha256": digest,
        "heritage_status": "PROPOSED_NOT_IMPLEMENTED",
        "heritage_priority": row["priority"],
        "historical_only": True,
    }
    return item


def scout(sess, state, budget, direction, source_cfg, record_candidate):
    # One attempt per scout cycle, even if several mirror lenses select us.
    if getattr(budget, "_heritage_attempted", False):
        return
    if direction.get("base_direction_id", direction.get("id", "").split("::", 1)[0]) != LANE:
        raise ValueError("HERITAGE_WRONG_LANE")
    budget._heritage_attempted = True
    ideas, digest, line_numbers = read_catalog(sess, budget)
    from beetle_chronosync import inspect, seal, cid
    items = [catalogue_item(row, digest, line_numbers) for row in ideas]
    entries, _, _, _ = inspect(state, items)
    sequence = len(entries)
    added = 0
    for item in items:
        if added >= MAX_NEW or not budget.can_add():
            break
        if cid(item) in state.seen:
            continue
        candidate = dict(item, chronosync_sequence=sequence+1)
        if record_candidate(state, budget, direction, candidate):
            added += 1
            sequence += 1
    sync = seal(state, items)
    state.receipt("HERITAGE_SCOUT_R31", {
        "catalog_commit": COMMIT, "catalog_blob": BLOB, "catalog_sha256": digest,
        "ideas_validated": len(ideas), "new_candidates": added, "chronosync": sync,
        "historical_only": True, "proof_authority_delta": 0,
        "runtime_authority_delta": 0, "paid_calls": 0,
    })
