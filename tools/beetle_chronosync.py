"""Causal ChronoSync for the bounded heritage lane, on original Beetle ledgers.

Order is logical append order, not UTC. Existing CANDIDATE_ADDED receipts are
the evidence of an acquisition. Batch seals are appended, never rewritten.
This is not receiver delivery or a scientific admission.
"""
from __future__ import annotations

import hashlib
import json

from beetle_shard_store import iter_lines

EVENT = "HERITAGE_CHRONOSYNC_R31B"
GENESIS = None


class ChronoConflict(ValueError):
    pass


def sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                    separators=(",", ":")).encode()).hexdigest()


def cid(item):
    return hashlib.sha256(("{source}\n{url}\n{title}".format(**item)).encode(
        "utf-8", "replace")).hexdigest()[:24]


def _inspect(state, items):
    """Reconcile pinned catalogue, durable candidates, seen and receipt chain."""
    expected = {cid(item): item for item in items}
    if len(expected) != len(items):
        raise ChronoConflict("CHRONOSYNC_SOURCE_ID_COLLISION")
    entries = []
    seen_ids = set()
    prev = GENESIS
    for line in iter_lines(state.root, "candidates"):
        row = json.loads(line)
        key = row.get("candidate_id")
        if row.get("source") != "janus_heritage_catalog" and key not in expected:
            continue
        if key not in expected or key in seen_ids:
            raise ChronoConflict("CHRONOSYNC_UNKNOWN_OR_DUPLICATE_CANDIDATE")
        item = expected[key]
        if any(row.get(k) != v for k, v in item.items()):
            raise ChronoConflict("CHRONOSYNC_CONTENT_CONFLICT")
        if (row.get("schema") != "janus.universal_beetle.candidate.v1" or
                row.get("epistemic_status") != "DISCOVERY_CANDIDATE__NOT_VERIFIED__NO_PROOF_AUTHORITY"):
            raise ChronoConflict("CHRONOSYNC_AUTHORITY_CONFLICT")
        seen = state.seen.get(key, {})
        if any(seen.get(k) != row.get(k) for k in ("source", "url", "direction_id", "score")) or seen.get("first_seen_at") != row.get("discovered_at"):
            raise ChronoConflict("CHRONOSYNC_SEEN_CONFLICT")
        body = {"sequence": len(entries) + 1, "candidate_id": key,
                "idea_id": item["heritage_idea_id"], "priority": item["heritage_priority"],
                "candidate_sha256": sha(row), "previous_entry_sha256": prev}
        entry = dict(body, entry_sha256=sha(body))
        # New candidates carry an append-order hint. Legacy rows are not modified.
        hint = row.get("chronosync_sequence")
        if hint is not None and (type(hint) is not int or hint != entry["sequence"]):
            raise ChronoConflict("CHRONOSYNC_SEQUENCE_CONFLICT")
        entries.append(entry)
        seen_ids.add(key)
        prev = entry["entry_sha256"]
    if [e["candidate_id"] for e in entries] != list(expected)[:len(entries)]:
        raise ChronoConflict("CHRONOSYNC_PRIORITY_ORDER")
    if set(expected).intersection(state.seen) != seen_ids:
        raise ChronoConflict("CHRONOSYNC_SEEN_WITHOUT_CANDIDATE")

    # Verify the original receipt chain in a streaming pass; keep only the
    # bounded heritage evidence. No second mutable cursor or authority store.
    observed = []
    seals = []
    previous_receipt = None
    previous_seal = None
    sealed = 0
    for line in iter_lines(state.root, "receipts"):
        row = json.loads(line)
        digest = row.get("receipt_sha256")
        if (row.get("schema") != "janus.universal_beetle.receipt.v1" or
                row.get("prev_receipt_sha256") != previous_receipt or
                digest != sha({k: v for k, v in row.items() if k != "receipt_sha256"})):
            raise ChronoConflict("CHRONOSYNC_RECEIPT_CHAIN")
        previous_receipt = digest
        p = row.get("payload", {})
        if row.get("event") == "CANDIDATE_ADDED" and p.get("candidate_id") in expected:
            observed.append(p["candidate_id"])
            if len(observed) > len(entries) or observed[-1] != entries[len(observed)-1]["candidate_id"]:
                raise ChronoConflict("CHRONOSYNC_ACQUISITION_ORDER")
            if p.get("url") != expected[observed[-1]]["url"]:
                raise ChronoConflict("CHRONOSYNC_ACQUISITION_SOURCE")
        if row.get("event") == EVENT:
            end = p.get("end_sequence")
            if type(end) is not int or not sealed < end <= len(observed):
                raise ChronoConflict("CHRONOSYNC_BATCH_RANGE")
            want = payload(entries, sealed, end, len(seals)+1, previous_seal,
                           items[0]["heritage_catalog_sha256"])
            if p != want:
                raise ChronoConflict("CHRONOSYNC_BATCH_CONFLICT")
            seals.append(digest)
            previous_seal = digest
            sealed = end
    if previous_receipt != state.prev_receipt:
        raise ChronoConflict("CHRONOSYNC_RECEIPT_HEAD")
    if observed != [e["candidate_id"] for e in entries]:
        raise ChronoConflict("CHRONOSYNC_MISSING_ACQUISITION_RECEIPT")
    return entries, sealed, len(seals), previous_seal


def inspect(state, items):
    try:
        return _inspect(state, items)
    except ChronoConflict:
        raise
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ChronoConflict("CHRONOSYNC_MALFORMED_LEDGER") from exc


def payload(entries, start, end, batch, previous_seal, catalogue_sha):
    return {"schema": "janus.beetle.chronosync.batch.v1",
            "catalogue_sha256": catalogue_sha, "batch_sequence": batch,
            "start_sequence": start+1, "end_sequence": end,
            "previous_batch_receipt_sha256": previous_seal,
            "previous_entry_sha256": entries[start-1]["entry_sha256"] if start else None,
            "head_entry_sha256": entries[end-1]["entry_sha256"],
            "entries": entries[start:end], "historical_only": True,
            "delivery_verified": False, "proof_authority_delta": 0}


def seal(state, items):
    entries, sealed, batches, previous_seal = inspect(state, items)
    if len(entries) == sealed:
        return {"status": "NO_CHANGE", "sequence": sealed, "batches": batches}
    body = payload(entries, sealed, len(entries), batches+1, previous_seal,
                   items[0]["heritage_catalog_sha256"])
    digest = state.receipt(EVENT, body)
    return {"status": "SEALED", "sequence": len(entries), "batches": batches+1,
            "receipt_sha256": digest, "head_entry_sha256": body["head_entry_sha256"]}
