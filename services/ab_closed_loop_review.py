"""AB evidence review. Never changes strategies, holdings, or sends messages."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import uuid
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
ZONE = ZoneInfo('Asia/Shanghai')
DECISIONS = ('ACKNOWLEDGED', 'NEEDS_DATA', 'REVIEWED', 'REJECTED')


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False)


def strategy_integrity(root=ROOT):
    baseline = json.loads((root / 'config/ab_closed_loop_strategy_baseline.json').read_text(encoding='utf-8'))
    checks = {}
    for name, expected in baseline['files'].items():
        path = root / name
        actual = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
        checks[name] = {'expected': expected, 'actual': actual, 'unchanged': actual == expected}
    return {'unchanged': all(item['unchanged'] for item in checks.values()), 'files': checks}


def classify_evidence(observations, execution, receipts, positions, integrity, errors):
    """Keep recorded plans, mature observations and verified receipts separate."""
    counts = observations.get('independent_samples', {})
    candidates = int(counts.get('prospective_candidate_dates') or 0)
    mature = int(counts.get('mature_forward_7d_samples') or 0)
    closed = int(execution.get('closed_verified') or 0)
    verified_no_fill = int(execution.get('no_fill_verified') or 0)
    issues = list(errors)
    if not observations.get('installed'):
        issues.append('CANDIDATE_LEDGER_NOT_INSTALLED')
    if observations.get('blocked_reasons'):
        issues.append('MARKET_OBSERVATIONS_BLOCKED')
    if not integrity.get('unchanged'):
        issues.append('STRATEGY_FILES_CHANGED_REQUIRES_REVIEW')
    if int(receipts.get('total_receipt_files') or 0) == 0 or receipts.get('status') == 'AWAITING_BROKER_EXPORT':
        issues.append('AWAITING_BROKER_EXPORT')
    accounts = positions.get('accounts', [])
    comparison_verified = bool(accounts) and all(
        not account.get('timing_issues') and
        all(account.get(source, {}).get('status') == 'MATCHED_FIELDS'
            for source in ('current_positions', 'holdings'))
        for account in accounts
    )
    if positions.get('status') not in ('MATCHED', 'RECONCILED', 'OK') and not comparison_verified:
        issues.append('ACCOUNT_RECONCILIATION_UNVERIFIED')
    if mature < 30:
        issues.append('MATURE_FORWARD_OBSERVATIONS_BELOW_30')
    if closed + verified_no_fill < 30:
        issues.append('VERIFIED_EXECUTION_OUTCOMES_BELOW_30')
    if int(receipts.get('fee_incomplete') or 0):
        issues.append('BROKER_FEES_INCOMPLETE')
    if int(receipts.get('receipt_conflicts') or 0):
        issues.append('BROKER_RECEIPT_CONFLICTS')
    if any(int(receipts.get(key) or 0) for key in ('unmatched', 'ambiguous', 'review_required_samples')):
        issues.append('BROKER_RECEIPTS_REQUIRE_RECONCILIATION')
    return {
        'status': 'REQUIRES_ATTENTION' if issues else 'READY_FOR_HUMAN_REVIEW',
        'issues': sorted(set(issues)),
        'prospective_candidates': candidates,
        'mature_forward_observations': mature,
        'verified_closed_prospective_trades': closed,
        'verified_prospective_no_fill': verified_no_fill,
        'minimum_sample_target': 30,
        'human_review_status': 'PENDING_HUMAN',
        'closed_loop_verified': False,
        'profitability_validated': False,
        'strategy_change_authorized': False,
    }


def collect_report():
    from core.l2_pg import connection
    from core.ab_outcome_store import status_report
    from services.ab_execution_receipt_service import progress, receipt_status
    from services.ab_account_reconciliation import reconcile_positions
    errors = []
    observations = status_report()
    with connection() as conn:
        with conn.cursor() as cur:
            cur.execute('BEGIN READ ONLY')
            cur.execute("SET LOCAL statement_timeout = '15s'")
        try:
            execution = progress(conn)
            receipts = receipt_status(conn)
            positions = reconcile_positions(conn)
            with conn.cursor() as cur:
                cur.execute('''SELECT p.plan_key,p.code,p.signal_date,count(DISTINCT c.observation_id)
                    FROM ab_execution_plans p
                    LEFT JOIN ab_outcome_batches b ON b.signal_date=p.signal_date
                    LEFT JOIN ab_outcome_candidates c ON c.batch_id=b.batch_id AND c.code=p.code
                    GROUP BY p.plan_key,p.code,p.signal_date ORDER BY p.plan_key''')
                links = [{'plan_key': key, 'code': code, 'signal_date': day,
                          'candidate_versions': count,
                          'link_status': 'UNIQUE_DATE_CODE' if count == 1 else 'REQUIRES_REVIEW'}
                         for key, code, day, count in cur.fetchall()]
                cur.execute('''SELECT review_id,snapshot_id,reviewer,decision,note,created_at
                    FROM ab_loop_human_reviews ORDER BY created_at DESC,review_id DESC LIMIT 20''')
                reviews = [dict(zip(('review_id', 'snapshot_id', 'reviewer', 'decision', 'note', 'created_at'), row))
                           for row in cur.fetchall()]
        finally:
            with conn.cursor() as cur:
                cur.execute('ROLLBACK')
    integrity = strategy_integrity()
    if any(link['link_status'] == 'REQUIRES_REVIEW' for link in links):
        errors.append('CANDIDATE_PLAN_LINK_UNVERIFIED')
    return {
        'schema_version': 1,
        'generated_at': datetime.now(ZONE).isoformat(timespec='seconds'),
        'mode': 'SHADOW_ACCOUNTING_ONLY',
        'assessment': classify_evidence(observations, execution, receipts, positions, integrity, errors),
        'candidate_observations': observations,
        'execution_progress': execution,
        'broker_receipts': receipts,
        'position_reconciliation': positions,
        'candidate_plan_links': links,
        'recent_human_reviews': reviews,
        'strategy_integrity': integrity,
        'interpretation': {
            'observations': 'Market price observations include untraded candidates; they are not account returns.',
            'actual_returns': 'Require uniquely matched broker buy/sell receipts with complete fees.',
            'sample_target': '30 is a review floor, not proof of profitability or independent statistical observations.',
            'review': 'Human acknowledgements are appended separately; no strategy change is executed.',
        },
    }


def install_schema():
    from core.l2_pg import connection
    with connection() as conn, conn.cursor() as cur:
        cur.execute((ROOT / 'sql/create_ab_loop_review_pg.sql').read_text(encoding='utf-8'))


def period_keys(now):
    year, week, _ = now.isocalendar()
    return [('daily', now.date().isoformat()), ('week_to_date', f'{year}-W{week:02d}')]


def snapshot_id(period_type, period_key, report):
    # Wall clock alone must not create a duplicate review snapshot.
    # Reviews refer to an existing immutable snapshot, never recursively to themselves.
    evidence = {k: v for k, v in report.items()
                if k not in {'generated_at', 'recent_human_reviews', 'review_snapshots'}}
    return 'abr_' + hashlib.sha256(canonical([period_type, period_key, evidence]).encode()).hexdigest()


def persist_report(report):
    from core.job_health import atomic_json, write_job_health
    from core.l2_pg import connection
    now = datetime.now(ZONE)
    snapshots = []
    with connection() as conn, conn.cursor() as cur:
        for kind, key in period_keys(now):
            identity = snapshot_id(kind, key, report)
            cur.execute('INSERT INTO ab_loop_review_snapshots(snapshot_id,period_type,period_key,evidence) VALUES(%s,%s,%s,%s::jsonb) ON CONFLICT(snapshot_id) DO NOTHING',
                        (identity, kind, key, canonical(report)))
            snapshots.append({'snapshot_id': identity, 'period_type': kind, 'period_key': key})
    report = {**report, 'review_snapshots': snapshots}
    target = ROOT / 'data/ab_closed_loop/latest.json'
    atomic_json(target, report)
    atomic_json(ROOT / f'data/ab_closed_loop/daily/{now.date().isoformat()}.json', report)
    write_job_health('ab_closed_loop_review', {
        'status': report['assessment']['status'], 'completed_at': report['generated_at'],
        'output_count': report['assessment']['mature_forward_observations'],
        'artifact': str(target), 'issues': report['assessment']['issues'],
    })
    return report


def record_human_review(snapshot, reviewer, decision, note):
    if decision not in DECISIONS or not reviewer.strip() or not note.strip():
        raise ValueError('explicit reviewer, permitted decision and nonempty note are required')
    from core.l2_pg import connection
    identity = str(uuid.uuid4())
    with connection() as conn, conn.cursor() as cur:
        cur.execute('INSERT INTO ab_loop_human_reviews(review_id,snapshot_id,reviewer,decision,note) VALUES(%s,%s,%s,%s,%s)',
                    (identity, snapshot, reviewer.strip(), decision, note.strip()))
    return {'review_id': identity, 'snapshot_id': snapshot, 'decision': decision, 'strategy_changed': False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--install-schema', action='store_true')
    parser.add_argument('--generate', action='store_true')
    parser.add_argument('--status', action='store_true')
    parser.add_argument('--record-review', metavar='SNAPSHOT_ID')
    parser.add_argument('--reviewer')
    parser.add_argument('--decision', choices=DECISIONS)
    parser.add_argument('--note')
    args = parser.parse_args()
    if args.record_review:
        if not all((args.reviewer, args.decision, args.note)):
            parser.error('record-review requires reviewer, decision and note')
        result = record_human_review(args.record_review, args.reviewer, args.decision, args.note)
    else:
        if args.install_schema:
            install_schema()
        result = collect_report()
        if args.generate:
            result = persist_report(result)
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
