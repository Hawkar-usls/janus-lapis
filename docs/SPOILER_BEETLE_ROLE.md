# JANUS SPOILER — durable background research collector

`Universal Beetle` is the implementation of the **SPOILER_BACKGROUND_COLLECTOR**
role.  It does not autonomously change JANUS executable code, scientific
verdicts, proof gates, model weights, NAS devices, or permissions.

The currently deployed route already exists:

1. Demiurge publishes research attention/priorities; it does not grant truth.
2. Beetle Scout searches public metadata, filters, deduplicates and emits
   `DISCOVERY_CANDIDATE__NOT_VERIFIED__NO_PROOF_AUTHORITY`.
3. Approved Grazer reads bounded portions of large scientific data with
   source-bound receipts/checkpoints.
4. Context projector generates FORWARD / REVERSE / COUNTEREVIDENCE / CONTROL
   discovery contexts, not independent confirmations.
5. Router generates addressed, bounded `mirrors/<owner__repo>/latest.json`
   packets on `beetle-state`.
6. Each repository's existing `JANUS Beetle Memory Receiver` may ingest its
   addressed packet into its separate `beetle-memory` branch. The batch stays
   unverified and never automatically mutates the repository's `main` branch.

## End-to-end delivery (v1)

The producer runs about every 20 minutes but receivers typically wake hourly.
Reading only `latest.json` could silently skip two intermediate batches.  The
router now publishes a durable per-repository `mirrors/<owner__repo>/delivery.json`
alongside immutable `batches/<batch_id>.json`. Every distinct selection gets a
contiguous sequence number and SHA-256 checksum in the manifest. `latest.json`
remains for older consumers during migration, but is **not** a reliable inbox.

The receiver loads the ordered queue and stages up to 96 missing batches per
run into its separate `beetle-memory/data/beetle-inbox/batches/` directory.
It validates destination, SHA-256, claim ceiling and unverified status before
writing. The `ACK.json` advances in the **same git commit** as the new batches,
so an interrupted runner cannot acknowledge data that it never pushed. An ACK
also binds to the exact last sequence, batch ID and checksum. Repeated runs
and transient failed downloads cannot advance that sequence incorrectly.

On the producer, `latest_delivery_health.json` checks the publicly visible
target `beetle-memory` branch, compares each ACK with the immutable outbox, and
reports lag, missing ACKs, corruption/conflicts and age of the oldest queued
batch. After 180 minutes, unconfirmed batches raise an Actions warning. It
never pretends that an inbox receipt means scientific proof or that a live
Genesis/Habitat process used the data; the ACK attests **inbox durability only**.

The queue is append-only. Old acknowledged batches remain as immutable
provenance records and cannot vanish due to queue compaction. GitHub blob size
guards apply to the queue and health files too; overflow fails closed rather
than truncating a backlog. The v1 queue begins at cutover, not at an invented
sequence for historical pre-v1 snapshots.

The normal router uses the enabled base directions' current destinations for
rotated-out lanes, not destinations stored in old context rows. Selected
lanes can further restrict those destinations; ad-hoc lanes retain the
current allowlist recorded by the immediately generated effective config and
are routable only while selected and explicitly marked ad hoc. Missing or
malformed base configuration fails closed; an unknown stale effective lane is
not enough to authorize routing. Its durable
`route_cursor.json` scans bounded windows of the append-only context ledger,
revisiting a window until its currently eligible unsent contexts have been
selected. A fixed end-of-cycle boundary ensures continuous appends cannot
prevent a revisit for later target changes. The scheduler also reserves an
emitted mirror lane for its least-recently selected base direction, without
breaking the four-lens invariant. Selection prioritizes unsent
contexts within the per-repository cap; a window with no new selections
creates no packet. Mixed windows queue only newly selected contexts; already
queued items do not inflate receiver ACK debt. Queue writes precede `route_seen`
and cursor writes, so a crash after queueing replays the same immutable
content-addressed fragment before marking it selected. The ACK backpressure
gate still controls packet creation.
CROFT contexts must also contain a domain-specific relevance anchor. This is
only a noise filter, not a historical-evidence or authenticity check.

### Candidate learning material (review required)

In [producer run 48653963769](https://github.com/Hawkar-usls/janus-lapis/actions/runs/48653963769)
the ACK gate held routing after projection. In
[run 48654409032](https://github.com/Hawkar-usls/janus-lapis/actions/runs/48654409032)
the gate allowed routing, but DEMIURGE sequence 111, batch
`a558c947258ceef1d3ff`, had 48 items and no CROFT contexts. The actual
DEMIURGE inbox ACK and runtime processing context observed during this review
both ended at sequence 110 (`bcd63a74706f9809439d`); they do not establish
receipt or runtime processing of sequence 111. The regression fixtures model
hold, rotation, bounded recovery, revocation and replay; they are synthetic,
not historical evidence. This bug/fix/test delta is a **candidate** for the
original AUTODIDACT's independent evidence review, not a training admission,
weight change, proof, or claim of post-fix live delivery. The machine-readable
candidate record at
`reports/2026-12-10/BEETLE_PENDING_ROUTING_AUTODIDACT_CANDIDATE.json` follows
the existing per-head
evidence/audit convention and links the required engineering-trajectory
evidence; it is not a new learner or an automatic ingestion interface. It
remains on HOLD until the separate blind teacher-off and generalization gates
in [DEMIURGE #1117](https://github.com/Hawkar-usls/Janus-Demiurge/issues/1117)
are independently met.

## Durability and recovery

The formerly monolithic `candidates.jsonl`, `contexts.jsonl`, and
`receipts.jsonl` are migrated into `*.parts/part-NNNNNN.jsonl` using the
byte-for-byte verified `tools/beetle_shard_store.py` mechanism.

- Every part is at most **16,000,000 bytes**, much smaller than GitHub's
  100 MiB hard file limit.
- `migration.json` contains the original SHA-256, exact byte and record counts,
  and per-part SHA-256 receipts. Legacy content is preserved in the earlier
  Git commit, and the working-tree copy is removed **only after validation**.
- Initial historical shards remain immutable; subsequent discoveries append
  to new shards, even when the last historical shard has spare space.
- `index.json` tracks current part sizes, counts and hashes; `latest_storage_health.json`
  summarizes the sealed run.
- Before any push, the worker fails if any state file reaches **80,000,000
  bytes**. This guard also covers non-JSONL data that does not yet have a
  compatible shard adapter; it never silently drops or truncates them.
- GitHub Actions runners may disappear after any cycle; the next one starts
  from the most recent *pushed* `beetle-state`. An interrupted/unpushed run
  must not be represented as durable progress.
- The origin-to-shards conversion never uses force-push or history rewriting.

## Verification

```bash
python -m unittest discover -s tests -p 'test_beetle_shard_store.py' -v
python -m unittest discover -s tests -p 'test_beetle_delivery.py' -v
python -m unittest discover -s tests -p 'test_beetle_pending_routing.py' -v
python tools/beetle_shard_store.py migrate --state-dir /path/to/state
python tools/beetle_shard_store.py seal --state-dir /path/to/state
```

The workflow self-tests storage, migration, idempotency, corruption rejection,
and compatibility with the Genesis receiver's exact batch schema before
running discovery. It then seals state prior to the state-branch commit.

No JANUS component should parse `contexts.jsonl` after the migration. Use
`beetle_shard_store.iter_lines(state, "contexts")` or read ordered `*.parts`.

**SPOILER FINDS AND ROUTES. JANUS VERIFIES. DISCOVERY IS NEVER A PROOF.**
