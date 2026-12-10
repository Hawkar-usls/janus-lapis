#!/usr/bin/env python3
"""Read-only SLO watch over Beetle delivery and Genesis durable HOME.

Unlike the producer's informational health report, this process exits nonzero
when an independently observed GitHub checkpoint has stopped progressing.  It
never changes a repository, authorizes research claims, or advances an ACK.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import os
import re
import urllib.parse
import urllib.error
import urllib.request

from beetle_delivery_health import classify_missing_ack, inspect_queue
from beetle_home_highwater import (ISSUE_NUMBER, ancestry_url,
                                   check as check_highwater, parse_issue,
                                   verify_ancestry)


HEALTH_URL = ('https://raw.githubusercontent.com/Hawkar-usls/janus-lapis/'
              'beetle-state/data/beetle-state/latest_delivery_health.json')
HOME_BASE = ('https://raw.githubusercontent.com/Hawkar-usls/Janus_Genesis/'
             'janus/habitat-cloud-state/state/habitat_cloud_home')
STATE_URL = HOME_BASE + '/STATE.json'
CURSOR_URL = HOME_BASE + '/memory/beetle/CURSOR.json'
ACK_URL = ('https://raw.githubusercontent.com/Hawkar-usls/Janus_Genesis/'
           'beetle-memory/data/beetle-inbox/ACK.json')
HOME_COMMIT_URL = ('https://api.github.com/repos/Hawkar-usls/Janus_Genesis/commits'
                   '?sha=janus%2Fhabitat-cloud-state&'
                   'path=state%2Fhabitat_cloud_home%2FSTATE.json&per_page=2')
QUEUE_ROOT = ('https://raw.githubusercontent.com/Hawkar-usls/janus-lapis/'
              'beetle-state/data/beetle-state/mirrors')
HOME_RECEIPT_ROOT = ('https://raw.githubusercontent.com/Hawkar-usls/Janus_Genesis/'
                     'janus/habitat-cloud-state/')
HOME_COMMIT_ROOT = 'https://raw.githubusercontent.com/Hawkar-usls/Janus_Genesis/'
HIGHWATER_URL = f'https://api.github.com/repos/Hawkar-usls/janus-lapis/issues/{ISSUE_NUMBER}'
RECEIPT_PATH = re.compile(
    r'state/habitat_cloud_home/receipts/([0-9]{8})-([1-9][0-9]*)-([1-9][0-9]*)\.json\Z')


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect forbidden", headers, fp)


def telemetry_request(url: str):
    u = urllib.parse.urlsplit(url)
    if u.scheme != 'https' or u.username or u.password or u.port is not None or u.fragment:
        raise ValueError('untrusted telemetry URL')
    headers = {'User-Agent': 'JANUS-Beetle-HOME-SLO/1',
               'Accept': 'application/vnd.github+json'}
    if u.netloc == 'api.github.com':
        if not (u.path == '/repos/Hawkar-usls/Janus_Genesis/commits' or
                re.fullmatch(r'/repos/Hawkar-usls/Janus_Genesis/compare/[0-9a-f]{40}\.\.\.[0-9a-f]{40}', u.path) or
                u.path == f'/repos/Hawkar-usls/janus-lapis/issues/{ISSUE_NUMBER}'):
            raise ValueError('untrusted telemetry API scope')
        token = os.environ.get('GH_TOKEN')
        if token:
            headers['Authorization'] = 'Bearer ' + token
    elif u.netloc != 'raw.githubusercontent.com':
        raise ValueError('untrusted telemetry host')
    return urllib.request.Request(url, headers=headers)


def fetch_json(url: str, max_bytes: int = 500_000):
    request = telemetry_request(url)
    # Do not forward credentials to redirects, and do not silently retry.
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=20) as response:
        raw = response.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError('telemetry payload exceeds limit')
    return json.loads(raw)


def fetch_receipt_bytes(url: str, max_bytes: int = 100_000) -> bytes:
    request = urllib.request.Request(url, headers={
        'User-Agent': 'JANUS-Beetle-HOME-SLO/1',
        'Accept': 'application/octet-stream',
    })
    with urllib.request.urlopen(request, timeout=20) as response:
        raw = response.read(max_bytes + 1)
    if not raw or len(raw) > max_bytes:
        raise ValueError('HOME receipt missing or oversized')
    return raw


def receipt_url(home: dict) -> str:
    """Confine the fetched receipt to the state's expected durable branch path."""
    if not isinstance(home, dict):
        raise ValueError('invalid HOME state for receipt lookup')
    path = home.get('checkpoint_head')
    match = RECEIPT_PATH.fullmatch(path) if isinstance(path, str) else None
    if not match or path != home.get('handoff_head'):
        raise ValueError('untrusted HOME receipt path')
    if type(home.get('sequence')) is not int or int(match.group(1)) != home['sequence']:
        raise ValueError('HOME receipt path sequence disagreement')
    if match.group(2) != home.get('last_run_id'):
        raise ValueError('HOME receipt path run disagreement')
    return HOME_RECEIPT_ROOT + path


def verify_receipt(home: dict, raw: bytes) -> list[str]:
    """Independently prove that the published HOME pointer has coherent bytes.

    A fetched hash or provenance mismatch is positive evidence of an inconsistent
    durable checkpoint (ALERT). Network/read failures cannot prove that (UNKNOWN).
    """
    expected = home.get('last_receipt_sha256')
    if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
        raise ValueError('invalid HOME receipt SHA256 declaration')
    if hashlib.sha256(raw).hexdigest() != expected:
        return ['GENESIS_HOME_RECEIPT_SHA256_MISMATCH']
    try:
        receipt = json.loads(raw)
    except (ValueError, UnicodeError):
        return ['GENESIS_HOME_RECEIPT_INVALID_JSON']
    if not isinstance(receipt, dict):
        return ['GENESIS_HOME_RECEIPT_INVALID_JSON']
    guards = ('pc_dependency_observed', 'remote_desktop_dependency_observed',
              'nas_dependency_observed', 'hidden_session_context_used',
              'source_writeback_observed', 'destructive_action')
    if (type(receipt.get('authority_delta')) is not int or
        receipt['authority_delta'] != 0 or
        any(receipt.get(guard) is not False for guard in guards) or
        receipt.get('execute_status') != 'CHECKPOINT_ONLY' or
        receipt.get('load_status') != 'CONTEXT_STAGED_NOT_MODEL_LOADED'):
        return ['GENESIS_HOME_RECEIPT_AUTHORITY_GUARD']
    fields = {
        'schema': 'JANUS_HABITAT_CLOUD_HOME_RECEIPT_V1',
        'state_id': home.get('state_id'),
        'sequence': home.get('sequence'),
        'run_id': home.get('last_run_id'),
        'event': home.get('last_event'),
        'worker': home.get('last_worker'),
        'source_main_sha': home.get('source_main_sha'),
        'resident_identity': home.get('durable_identity'),
        'beetle_memory': home.get('beetle_memory'),
    }
    event_id = (f'{home.get("last_run_id")}:{receipt.get("run_attempt")}:'
                f'{home.get("last_event")}:{home.get("source_main_sha")}:'
                f'{home.get("sequence")}')
    match = RECEIPT_PATH.fullmatch(home.get('checkpoint_head', ''))
    if (any(receipt.get(field) != value for field, value in fields.items()) or
        type(receipt.get('sequence')) is not int or
        type(receipt.get('run_attempt')) is not int or
        receipt['run_attempt'] < 1 or
        match is None or str(receipt['run_attempt']) != match.group(3) or
        receipt.get('event_id') != event_id or
        receipt.get('dedupe_key') != hashlib.sha256(event_id.encode()).hexdigest() or
        receipt.get('admission_status') != 'ADMITTED_BOUNDED_CLOUD_HOME_TICK' or
        receipt.get('parse_status') != 'PARSED'):
        return ['GENESIS_HOME_RECEIPT_STATE_MISMATCH']
    return []


def predecessor_state_url(home: dict, commits: list) -> str:
    """Pin historical state by a commit SHA, never by a mutable branch name.

    The current HOME read and commit listing come from separate HTTP requests.
    Require matching run provenance to classify a mixed-snapshot race UNKNOWN.
    """
    if not isinstance(commits, list) or len(commits) < 2:
        raise ValueError('HOME predecessor commit history unavailable')
    current, previous = commits[:2]
    if not all(isinstance(item, dict) and isinstance(item.get('sha'), str) and
               re.fullmatch(r'[0-9a-f]{40}', item['sha']) for item in (current, previous)):
        raise ValueError('untrusted HOME commit SHAs')
    match = RECEIPT_PATH.fullmatch(home.get('checkpoint_head', ''))
    if match is None:
        raise ValueError('untrusted HOME checkpoint for history comparison')
    expected_subject = f'JANUS cloud HOME checkpoint {home.get("last_run_id")}/{match.group(3)}'
    message = current.get('commit', {}).get('message')
    if not isinstance(message, str) or message.splitlines()[0] != expected_subject:
        raise ValueError('HOME branch and commit history not yet synchronized')
    if current['sha'] == previous['sha']:
        raise ValueError('duplicate HOME history commit identity')
    return HOME_COMMIT_ROOT + previous['sha'] + '/state/habitat_cloud_home/STATE.json'


def verify_checkpoint_progress(home: dict, predecessor: dict) -> tuple[list[str], dict]:
    """Check append-only HOME sequence and non-regressing Beetle replay cursor."""
    if (not isinstance(predecessor, dict) or
        predecessor.get('schema') != 'JANUS_HABITAT_CLOUD_HOME_STATE_V1' or
        predecessor.get('state_id') != home.get('state_id') or
        predecessor.get('authority_delta') != 0 or
        type(predecessor.get('sequence')) is not int or
        predecessor['sequence'] < 1):
        raise ValueError('untrusted previous HOME checkpoint')
    current_seq, previous_seq = home['sequence'], predecessor['sequence']
    alerts: list[str] = []
    if current_seq < previous_seq:
        alerts.append('GENESIS_HOME_SEQUENCE_ROLLBACK')
    elif current_seq == previous_seq:
        alerts.append('GENESIS_HOME_SEQUENCE_REUSED')
    elif current_seq > previous_seq + 1:
        alerts.append('GENESIS_HOME_SEQUENCE_GAP')
    prev_memory = predecessor.get('beetle_memory')
    if not isinstance(prev_memory, dict):
        raise ValueError('previous HOME memory missing')
    old_cursor = prev_memory.get('cursor_sequence')
    new_cursor = home['beetle_memory']['cursor_sequence']
    if (type(old_cursor) is not int or old_cursor < 1 or
        type(new_cursor) is not int or new_cursor < 1):
        raise ValueError('HOME cursor history malformed')
    if new_cursor < old_cursor:
        alerts.append('GENESIS_HOME_BEETLE_CURSOR_ROLLBACK')
    # GitHub legitimately reuses a run ID for a higher run_attempt on rerun.
    # Reject only a repeated or decreasing (run_id, attempt) identity.
    current_path = home.get('checkpoint_head')
    old_path = predecessor.get('checkpoint_head')
    current_match = (RECEIPT_PATH.fullmatch(current_path)
                     if isinstance(current_path, str) else None)
    previous_match = (RECEIPT_PATH.fullmatch(old_path)
                      if isinstance(old_path, str) else None)
    if current_match is None or previous_match is None or \
            previous_match.group(2) != predecessor.get('last_run_id'):
        raise ValueError('untrusted HOME history receipt paths')
    if (home.get('last_run_id') == predecessor.get('last_run_id') and
        int(current_match.group(3)) <= int(previous_match.group(3))):
        alerts.append('GENESIS_HOME_RUN_ATTEMPT_REUSED')
    return alerts, {'home_previous_checkpoint': previous_seq,
                    'home_previous_cursor_sequence': old_cursor}


def elapsed_minutes(value: str, now: dt.datetime) -> float:
    if not isinstance(value, str):
        raise ValueError('missing timestamp')
    timestamp = dt.datetime.fromisoformat(value.replace('Z', '+00:00'))
    if timestamp.utcoffset() is None or now.utcoffset() is None:
        raise ValueError('timezone missing from timestamp')
    minutes = (now - timestamp).total_seconds() / 60
    if minutes < -10:
        raise ValueError('telemetry timestamp unexpectedly in future')
    return max(0.0, minutes)


def reconcile_stale(health: dict, now: dt.datetime, fetcher=fetch_json) -> dict:
    """Recheck unsafe rows and aged public pending ACKs against sender SHA.

    A receiver may commit an atomic inbox+ACK after the producer published its
    health snapshot. Aged PENDING rows are not live backlog evidence. Never
    infer private ACK visibility or runtime consumption from public GitHub.
    """
    result = copy.deepcopy(health)
    rows = result.get('repositories')
    if not isinstance(rows, dict):
        raise ValueError('missing delivery health rows')
    # Grace period avoids extra GitHub requests during a fresh producer tick.
    # Beyond this point the report is an observation of the past, not of the
    # recipients' current durable ACKs. The source queue is SHA-bound below.
    health_age = elapsed_minutes(health.get('at'), now)
    rechecked = []
    for repo, old in rows.items():
        if not isinstance(old, dict):
            continue
        status = old.get('status')
        recheck = status in ('STALE', 'ACK_CONFLICT') or (
            status == 'PENDING' and old.get('pending', 0) > 0 and health_age >= 5)
        if not recheck:
            continue
        if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
            raise ValueError('invalid recipient identity')
        slug = repo.replace('/', '__')
        queue = fetcher(f'{QUEUE_ROOT}/{slug}/delivery.json', 32_000_000)
        if (not isinstance(queue, dict) or queue.get('target_repository') != repo or
            not isinstance(queue.get('entries'), list) or
            type(old.get('produced')) is not int or
            len(queue['entries']) < old['produced']):
            raise ValueError(f'{repo}: sender queue changed unexpectedly')
        error = None
        try:
            ack = fetcher(f'https://raw.githubusercontent.com/{repo}/'
                          'beetle-memory/data/beetle-inbox/ACK.json', 100_000)
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            ack, error = None, classify_missing_ack(repo)
        if ack is not None and (not isinstance(ack, dict) or
                                ack.get('scientific_authority_delta') != 0):
            live = {'status': 'ACK_CONFLICT', 'produced': len(queue['entries']),
                    'confirmed': 0, 'pending': len(queue['entries']),
                    'reason': 'receiver ACK authority guard invalid'}
        else:
            live = inspect_queue(queue, ack, error, now, stale_minutes=180)
        rows[repo] = live
        rechecked.append(repo)
    if rechecked:
        result['total_pending'] = sum(row['pending'] for row in rows.values())
    result['live_rechecked_recipients'] = rechecked
    return result


def evaluate(health: dict, home: dict, cursor: dict, ack: dict,
             commits: list, now: dt.datetime, *,
             max_heartbeat_minutes: int = 240,
             max_genesis_lag_minutes: int = 180) -> dict:
    """Return a bounded report; time gaps are observations, not proof claims."""
    alerts: list[str] = []
    warnings: list[str] = []
    metrics: dict = {}

    def require(condition: bool, message: str):
        if not condition:
            raise ValueError(message)

    require(health.get('schema') == 'janus.beetle.delivery_health.v1',
            'unexpected Beetle health schema')
    require(health.get('scientific_authority_delta') == 0,
            'Beetle health claims scientific authority')
    rows = health.get('repositories')
    require(isinstance(rows, dict) and rows, 'missing routed repositories')
    metrics['recipient_count'] = len(rows)
    metrics['beetle_health_age_minutes'] = round(elapsed_minutes(health.get('at'), now), 1)
    if metrics['beetle_health_age_minutes'] >= max_heartbeat_minutes:
        alerts.append('BEETLE_HEARTBEAT_STALE')

    total_pending = 0
    for repo, row in sorted(rows.items()):
        require(bool(re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo)),
                'invalid recipient identity')
        require(isinstance(row, dict), f'{repo}: malformed delivery row')
        produced, confirmed, pending = (row.get(k) for k in ('produced', 'confirmed', 'pending'))
        require(all(type(v) is int for v in (produced, confirmed, pending)) and
                0 <= confirmed <= produced and pending == produced - confirmed,
                f'{repo}: inconsistent counts')
        total_pending += pending
        status = row.get('status')
        if status in ('STALE', 'ACK_CONFLICT'):
            alerts.append(f'{repo}: {status}')
        elif status in ('PENDING', 'UP_TO_DATE', 'AWAITING_ACK', 'ACK_UNAVAILABLE'):
            if status in ('AWAITING_ACK', 'ACK_UNAVAILABLE'):
                warnings.append(f'{repo}: {status}')
        else:
            raise ValueError(f'{repo}: unknown delivery state')
    require(health.get('total_pending') == total_pending,
            'Beetle health pending count mismatch')
    metrics['pending_batches'] = total_pending

    require(home.get('schema') == 'JANUS_HABITAT_CLOUD_HOME_STATE_V1' and
            home.get('status') == 'CLOUD_HOME_ACTIVE', 'HOME state not active')
    require(type(home.get('sequence')) is int and home['sequence'] >= 1,
            'HOME checkpoint sequence invalid')
    require(home.get('authority_delta') == 0, 'HOME authority escalation')
    memory = home.get('beetle_memory')
    require(isinstance(memory, dict) and
            memory.get('scientific_authority_delta') == 0 and
            memory.get('command_authority') is False and
            memory.get('external_effect_authority') is False,
            'HOME memory authority guard invalid')
    require(cursor.get('schema') == 'janus.genesis.beetle_context_cursor.v1' and
            cursor.get('unverified_research_only') is True and
            cursor.get('scientific_authority_delta') == 0,
            'HOME cursor is not discovery-only')
    require(type(cursor.get('last_sequence')) is int and cursor['last_sequence'] >= 1,
            'HOME cursor sequence invalid')
    require(memory.get('cursor_sequence') == cursor['last_sequence'] and
            memory.get('context_sha256') == cursor.get('context_sha256'),
            'HOME state and durable cursor disagree')
    require(ack.get('schema') == 'janus.beetle.inbox_ack.v1' and
            ack.get('target_repository') == 'Hawkar-usls/Janus_Genesis' and
            ack.get('status') == 'INBOX_DURABLE_UNVERIFIED__NOT_RUNTIME_CONSUMPTION' and
            ack.get('scientific_authority_delta') == 0 and
            type(ack.get('last_sequence')) is int and ack['last_sequence'] >= 1,
            'Genesis durable ACK is invalid')
    require(isinstance(commits, list) and len(commits) >= 1 and
            isinstance(commits[0], dict) and isinstance(commits[0].get('commit'), dict),
            'missing HOME GitHub commit evidence')
    committed = commits[0]['commit'].get('committer')
    require(isinstance(committed, dict), 'missing HOME commit metadata')
    metrics['home_commit_age_minutes'] = round(elapsed_minutes(committed.get('date'), now), 1)
    metrics['home_checkpoint'] = home['sequence']
    metrics['genesis_ack_sequence'] = ack['last_sequence']
    metrics['home_cursor_sequence'] = cursor['last_sequence']
    if metrics['home_commit_age_minutes'] >= max_heartbeat_minutes:
        alerts.append('GENESIS_HOME_CHECKPOINT_STALE')
    if cursor['last_sequence'] > ack['last_sequence']:
        alerts.append('GENESIS_CURSOR_AHEAD_OF_RECEIVER_ACK')
    elif cursor['last_sequence'] < ack['last_sequence']:
        lag = round(elapsed_minutes(ack.get('acknowledged_at'), now), 1)
        metrics['genesis_unconsumed_ack_age_minutes'] = lag
        if lag >= max_genesis_lag_minutes:
            alerts.append('GENESIS_HOME_ACK_LAG_STALE')
        else:
            warnings.append('GENESIS_ACK_AHEAD_OF_HOME_WITHIN_GRACE')
    require(home.get('checkpoint_head') == home.get('handoff_head') and
            isinstance(home.get('checkpoint_head'), str) and
            home['checkpoint_head'].startswith('state/habitat_cloud_home/receipts/'),
            'HOME checkpoint head is not durable receipt')
    return {'schema': 'janus.beetle_home_watchdog.v1',
            'status': 'ALERT' if alerts else 'WARN' if warnings else 'PASS',
            'alerts': alerts, 'warnings': warnings, 'metrics': metrics,
            'scientific_authority_delta': 0}


def main(now: dt.datetime | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument('--max-heartbeat-minutes', type=int, default=240)
    p.add_argument('--max-genesis-lag-minutes', type=int, default=180)
    args = p.parse_args()
    if min(args.max_heartbeat_minutes, args.max_genesis_lag_minutes) < 1:
        p.error('SLO thresholds must be positive')
    sources = [HEALTH_URL, STATE_URL, CURSOR_URL, ACK_URL, HOME_COMMIT_URL]
    try:
        values = [fetch_json(url) for url in sources]
        values[0] = reconcile_stale(values[0], now or dt.datetime.now(dt.timezone.utc))
        result = evaluate(*values, now or dt.datetime.now(dt.timezone.utc),
                          max_heartbeat_minutes=args.max_heartbeat_minutes,
                          max_genesis_lag_minutes=args.max_genesis_lag_minutes)
        # A recent state commit is not evidence that its advertised receipt is
        # present and byte-for-byte consistent. Read the pinned path directly.
        receipt = fetch_receipt_bytes(receipt_url(values[1]))
        receipt_alerts = verify_receipt(values[1], receipt)
        predecessor = fetch_json(predecessor_state_url(values[1], values[4]))
        progress_alerts, progress_metrics = verify_checkpoint_progress(values[1], predecessor)
        result['alerts'].extend(receipt_alerts + progress_alerts)
        if receipt_alerts or progress_alerts:
            result['status'] = 'ALERT'
        result['metrics']['home_receipt_integrity'] = (
            'FAIL' if receipt_alerts else 'PASS')
        result['metrics']['home_sequence_integrity'] = (
            'FAIL' if progress_alerts else 'PASS')
        result['metrics'].update(progress_metrics)
        highwater_issue = fetch_json(HIGHWATER_URL)
        highwater, _, _ = parse_issue(highwater_issue)
        highwater_alerts, highwater_metrics = check_highwater(
            values[1], highwater, values[4][0]['sha'])
        if highwater_metrics['home_highwater_status'] == 'ADVANCE_PENDING':
            comparison = fetch_json(ancestry_url(highwater, values[4][0]['sha']))
            highwater_alerts += verify_ancestry(comparison, highwater, values[4][0]['sha'])
        highwater_metrics['home_highwater_history'] = (
            'FAIL' if highwater_alerts else 'PASS')
        result['alerts'].extend(highwater_alerts)
        if highwater_alerts:
            result['status'] = 'ALERT'
        result['metrics'].update(highwater_metrics)
        result['metrics']['live_rechecked_recipients'] = len(
            values[0]['live_rechecked_recipients'])
    except (OSError, ValueError, TypeError, KeyError, json.JSONDecodeError) as exc:
        # A transport error cannot establish a delivery failure; flag separately.
        print(json.dumps({'schema': 'janus.beetle_home_watchdog.v1', 'status': 'UNKNOWN',
                          'reason': type(exc).__name__,
                          'http_status': exc.code if isinstance(exc, urllib.error.HTTPError) else None,
                          'scientific_authority_delta': 0}))
        print(f'::error::JANUS Beetle/HOME telemetry UNKNOWN: {type(exc).__name__}')
        return 2
    print(json.dumps(result, sort_keys=True))
    metrics = result['metrics']
    print('### JANUS Beetle → Genesis durable HOME watch')
    print(f"- Status: **{result['status']}**")
    print(f"- Routes: {metrics['recipient_count']}; pending packets: {metrics['pending_batches']}")
    print(f"- Beetle heartbeat: {metrics['beetle_health_age_minutes']} min ago")
    print(f"- HOME checkpoint #{metrics['home_checkpoint']} / Beetle cursor "
          f"{metrics['home_cursor_sequence']} / receiver ACK {metrics['genesis_ack_sequence']}")
    print(f"- HOME Git commit: {metrics['home_commit_age_minutes']} min ago")
    for warning in result['warnings']:
        print(f'::warning::{warning}')
    for alert in result['alerts']:
        print(f'::error::{alert}')
    return 1 if result['alerts'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
