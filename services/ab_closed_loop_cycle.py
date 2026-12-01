"""Scheduled AB accounting cycle; preserves the existing canonical backfill."""
from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def run_step(script, *args, timeout=900):
    try:
        process = subprocess.run([sys.executable, '-B', str(ROOT / script), *args],
                                 cwd=ROOT, capture_output=True, text=True,
                                 encoding='utf-8', errors='replace', timeout=timeout)
        # Store a structured result, never a raw traceback or credentials.
        start = process.stdout.find('{')
        try:
            result = json.loads(process.stdout[start:]) if start >= 0 else None
        except ValueError:
            result = None
        reported_failure = isinstance(result, dict) and (
            result.get('status') in {'FAILED', 'ERROR', 'BLOCKED', 'NO_INPUT', 'NOT_INSTALLED', 'SCHEMA_UPGRADE_REQUIRED'}
            or any(isinstance(result.get(key), (int, float)) and result[key] > 0
                   for key in ('failed', 'blocked'))
        )
        code = process.returncode or (2 if reported_failure or not isinstance(result, dict) else 0)
        return {'script': script, 'exit_code': code, 'process_exit_code': process.returncode,
                'result': result, 'status': 'OK' if code == 0 else 'FAILED'}
    except subprocess.TimeoutExpired:
        return {'script': script, 'exit_code': 124, 'status': 'TIMEOUT'}
    except OSError as exc:
        return {'script': script, 'exit_code': 127, 'status': 'START_FAILED',
                'error_type': type(exc).__name__}


def run_cycle():
    from core.job_health import atomic_json, write_job_health
    from services.ab_closed_loop_review import collect_report, persist_report
    steps = [
        run_step('services/ab_snapshot_preflight.py', '--timeout', '600', timeout=780),
        run_step('services/outcome_backfill_service.py', '--limit', '500'),
        run_step('services/ab_candidate_outcome_service.py', '--backfill', '--limit', '500'),
        run_step('services/ab_execution_receipt_service.py', '--sync-plans',
                 '--inbox', 'data/broker_receipts/inbox', '--broker', 'generic_export',
                 '--account-alias', 'primary', timeout=240),
    ]
    failures = [step['script'] for step in steps if step['exit_code']]
    now = datetime.now().astimezone().isoformat(timespec='seconds')
    cycle = {'completed_at': now, 'steps': steps, 'failed_steps': failures,
             'status': 'FAILED' if failures else 'COMPLETED',
             'strategy_changed': False, 'orders_submitted': 0}
    atomic_json(ROOT / 'data/ab_closed_loop/last_cycle.json', cycle)
    try:
        report = collect_report()
        report['pipeline'] = cycle
        if failures:
            report['assessment']['issues'].append('ACCOUNTING_PIPELINE_FAILED')
            report['assessment']['status'] = 'REQUIRES_ATTENTION'
        report = persist_report(report)
        cycle['business_status'] = report['assessment']['status']
        cycle['issues'] = report['assessment']['issues']
    except Exception as exc:
        cycle['status'] = 'FAILED'
        cycle['review_error_type'] = type(exc).__name__
        failures.append('ab_closed_loop_review')
    atomic_json(ROOT / 'data/ab_closed_loop/last_cycle.json', cycle)
    write_job_health('ab_closed_loop_cycle', cycle)
    return cycle, 1 if failures else 0


if __name__ == '__main__':
    report, code = run_cycle()
    print(json.dumps(report, ensure_ascii=False, indent=2, default=str))
    raise SystemExit(code)
