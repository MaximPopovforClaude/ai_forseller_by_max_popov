"""Recognize a stopped daily worker without retrying its task date.

Only fixed journal fields for the ordinary task service are used. The manager's
receipt must match the exact invocation of a parallel run on a past boot.
Legacy sequential records still require the last start in the invocation.
Missing journal permissions, rotated entries or ambiguous rows fail closed.
"""
import json
import re
import subprocess
from datetime import date
from pathlib import Path

UNIT = 'ai-stometric-aitasks.service'
BOOT_ID = Path('/proc/sys/kernel/random/boot_id')
START_PATTERN = r'^\[[0-9.]+ [0-9:]+\] [0-9]+ разбор:'
FIELDS = '_SYSTEMD_INVOCATION_ID,USER_INVOCATION_ID,USER_UNIT,_COMM,EXIT_CODE,EXIT_STATUS,UNIT_RESULT'


def _journal(*args, last=2):
    result = subprocess.run(
        ['journalctl', '--user', '-u', UNIT, '--no-pager', '-q', '-n', str(last),
         '-o', 'json', '--output-fields=' + FIELDS, *args],
        capture_output=True, timeout=3, text=True)
    if result.returncode == 1 and '--grep' in args and not result.stdout.strip() and not result.stderr.strip():
        return []                                                     
    result.check_returncode()
    return [json.loads(line) for line in result.stdout.splitlines()]


def verified_service_stop(shop, run):
    started = run.get('started_at')
    if not started or not started.tzinfo:
        return False
                                                                         
                                                                              
    stamp = int(started.timestamp())
    pattern = rf'^\[[0-9.]+ [0-9:]+\] {int(shop)} разбор: [^#]+$'
    try:
        bounds = ('--since', f'@{stamp - 1800}', '--until', f'@{stamp + 1800}', '--grep')
        start_with_id = rf'^\[[0-9.]+ [0-9:]+\] {int(shop)} разбор: .* #{int(run["id"])}'
        starts = _journal(*bounds, start_with_id + r' \[parallel\]$')
        parallel = bool(starts)
        if not parallel:
            starts = _journal(*bounds, start_with_id + '$')
        if not starts:
            starts = _journal('--since', f'@{stamp - 3}', '--until', f'@{stamp + 3}', '--grep', pattern)
        if len(starts) != 1:
            return False
        first = starts[0]
        invocation = first.get('_SYSTEMD_INVOCATION_ID', '')
        boot = first.get('_BOOT_ID', '')
        if not all(re.fullmatch(r'[0-9a-f]{32}', s) for s in (invocation, boot)):
            return False
        current = BOOT_ID.read_text().strip().replace('-', '')
        if not re.fullmatch(r'[0-9a-f]{32}', current) or current == boot:
            return False
        same_boot = '_BOOT_ID=' + boot
        if not parallel:
            latest = _journal(same_boot, '_SYSTEMD_INVOCATION_ID=' + invocation, '--grep', START_PATTERN, last=1)
            if len(latest) != 1 or latest[0]['__CURSOR'] != first['__CURSOR']:
                return False
        manager = (same_boot, '_COMM=systemd', 'USER_UNIT=' + UNIT, 'USER_INVOCATION_ID=' + invocation)
        deaths = _journal(*manager, 'EXIT_CODE=killed', 'EXIT_STATUS=15')
        results = _journal(*manager, 'UNIT_RESULT=signal')
        return (len(deaths) == len(results) == 1
                and int(first['__MONOTONIC_TIMESTAMP']) <= int(deaths[0]['__MONOTONIC_TIMESTAMP'])
                <= int(results[0]['__MONOTONIC_TIMESTAMP']))
    except (OSError, subprocess.SubprocessError, KeyError, ValueError, TypeError):
        return False


def independent_day(c, shop, run, day):
    if not run or not isinstance(run.get('day'), date) or run['day'] >= day:
        return False
    if run['status'] == 'error' and run.get('finished_at') and run.get('error') in (
            'uncertain model execution: AnalysisError', 'uncertain model execution: время анализа истекло'):
                                                                              
                                                                               
        receipt = c.execute("""SELECT EXISTS (
            SELECT 1 FROM platform_agent_runs r
            WHERE r.account_id=%s AND r.source='home' AND r.role='home'
              AND r.source_ref=%s AND r.period_from=%s AND r.period_to=%s
              AND r.state='uncertain' AND r.failure='AnalysisError'
              AND r.finished_at IS NOT NULL AND r.result='{}'::jsonb
              AND EXISTS (SELECT 1 FROM platform_agent_calls a WHERE a.run_id=r.id AND a.outcome='uncertain')
              AND NOT EXISTS (SELECT 1 FROM platform_agent_calls a WHERE a.run_id=r.id
                              AND (a.finished_at IS NULL OR a.outcome IS NULL))
              AND NOT EXISTS (SELECT 1 FROM ai_tasks t WHERE t.account_id=r.account_id AND t.run_id=%s)
        ) AS ended""", (shop, f"ai_task_runs:{run['id']}", run['day'], run['day'], run['id'])).fetchone()
        return bool(receipt and receipt['ended'] is True)
    if ('finished_at' not in run or run['finished_at'] is not None
            or (run['status'], run.get('error')) not in (('error', 'прервано'), ('running', None))):
        return False
    if not verified_service_stop(shop, run):
        return False
    row = c.execute('SELECT EXISTS (SELECT 1 FROM ai_tasks WHERE account_id=%s AND run_id=%s) AS saved',
                    (shop, run['id'])).fetchone()
    return bool(row and row['saved'] is False)


def close_stopped(c, run):
    """Caller owns the shop queue lock and has verified the past process."""
    if run['status'] == 'running':
        c.execute("UPDATE ai_task_runs SET status='error', error='прервано' WHERE id=%s AND status='running'", (run['id'],))
