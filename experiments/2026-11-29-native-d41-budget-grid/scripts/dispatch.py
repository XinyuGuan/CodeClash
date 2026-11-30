"""Dispatch explicitly selected independent native CLI runs; never manage agent rounds."""
import argparse
import fcntl
import hashlib
import json
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path

BASE = Path('/data/marketclash-native/2026-11-29-d41-budget-grid')
SOURCE = Path('/data/marketclash-native/2026-11-29-d41-budget-grid/source-reliability-20261130')
SOURCE_COMMIT = '1a6a597'
BUSY = {'active', 'activating', 'deactivating', 'reloading'}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(data, indent=2) + '\n')
    temporary.replace(path)


def select(queue, states, active_count):
    """Pure scheduling decision, tested without Docker, systemd or model calls."""
    waiting = [r for r in queue['wait_for'] if states[r] != 'completed']
    if any(states[r] == 'failed' for r in queue['wait_for']):
        return 'held_failed_current_batch', []
    if waiting:
        return 'waiting_for_current_batch', []
    if any(states[r] == 'failed' for r in queue['run_ids']):
        return 'held_failed_run', []
    pending = [r for r in queue['run_ids'] if states[r] == 'pending']
    if not pending:
        return ('running' if any(states[r] == 'running' for r in queue['run_ids']) else 'completed'), []
    return 'running', pending[:max(0, queue['max_parallel'] - active_count)]


def unit_state(unit):
    output = subprocess.check_output(['systemctl', 'show', unit,
        '--property=ActiveState,SubState,ExecMainStatus,Result', '--no-pager'], text=True)
    return dict(line.split('=', 1) for line in output.splitlines() if '=' in line)


def run_state(base, entry):
    rid = entry['run_id']
    marker = base / 'operator' / (rid + '.launched.json')
    unit = unit_state('marketclash-native-' + rid)
    if unit.get('ActiveState') in BUSY:
        return 'running'
    if not marker.exists():
        return 'failed' if (base / 'runs' / rid).exists() else 'pending'
    roots = list((base / 'runs' / rid).glob('PvpTournament.*'))
    if len(roots) != 1:
        return 'failed'
    try:
        metadata = json.loads((roots[0] / 'metadata.json').read_text())
    except (OSError, ValueError):
        return 'failed'
    expected = set(range(entry['rounds'] + 1))
    if set(map(int, metadata.get('round_stats', {}))) != expected:
        return 'failed'
    if unit.get('ActiveState') == 'failed' or unit.get('ExecMainStatus', '0') != '0':
        return 'failed'
    return 'completed'


def active_count():
    output = subprocess.check_output(['systemctl', 'list-units', '--type=service',
        '--state=active,activating,deactivating,reloading', '--plain', '--no-legend',
        'marketclash-native-d41-s5-*.service'], text=True)
    return len([line for line in output.splitlines() if '.service' in line])


def launch(base, entry):
    rid = entry['run_id']
    marker = base / 'operator' / (rid + '.launched.json')
    config = base / 'configs' / (rid + '.yaml')
    output = base / 'runs' / rid
    if marker.exists() or output.exists():
        raise RuntimeError('Refuse duplicate launch: ' + rid)
    if hashlib.sha256(config.read_bytes()).hexdigest() != entry['config_sha256']:
        raise RuntimeError('Config hash mismatch: ' + rid)
    credential = Path('/opt/marketclash-native/credentials.env')
    if credential.stat().st_mode & 0o777 != 0o600:
        raise RuntimeError('Credential file must have mode 0600')
    unit = 'marketclash-native-' + rid
    output.mkdir(parents=True)
    # Record intent BEFORE systemd-run: a process crash cannot silently duplicate a run.
    record = {'run_id': rid, 'unit': unit, 'launch_state': 'starting',
        'launched_at_utc': datetime.now(timezone.utc).isoformat(),
        'config_sha256': entry['config_sha256'], 'output_root': str(output), 'auto_restart': False,
        'source_path': str(SOURCE), 'source_commit': SOURCE_COMMIT}
    save(marker, record)
    command = ['systemd-run', '--unit=' + unit, '--description=Native CodeClash grid ' + rid,
        '--property=WorkingDirectory=' + str(SOURCE), '--property=EnvironmentFile=' + str(credential),
        '--property=Restart=no', '--property=StandardOutput=append:' + str(base/'operator'/(rid+'.log')),
        '--property=StandardError=append:' + str(base/'operator'/(rid+'.log')),
        '--setenv=PYTHONUNBUFFERED=1', '--setenv=PYTHONDONTWRITEBYTECODE=1',
        '--setenv=PYTHONPATH=' + str(SOURCE),
        '--setenv=LITELLM_LOCAL_MODEL_COST_MAP=True', '--setenv=MSWEA_COST_TRACKING=default',
        '--setenv=TMPDIR=' + str(base/'tmp'), str(SOURCE/'.venv/bin/codeclash'), 'run',
        str(config), '--output-dir', str(output), '--keep-containers']
    subprocess.run(command, check=True)
    record['launch_state'] = 'started'
    save(marker, record)


def tick(base, queue):
    entries = {r['run_id']: r for r in json.loads((base/'manifest.json').read_text())['runs']}
    states = {rid: run_state(base, entries[rid]) for rid in queue['wait_for'] + queue['run_ids']}
    active = active_count()
    phase, candidates = select(queue, states, active)
    if (base/'operator/queue-paused').exists():
        phase, candidates = 'paused', []
    status = {'observed_at_utc': datetime.now(timezone.utc).isoformat(), 'phase': phase,
        'max_parallel': queue['max_parallel'], 'active_runs': active, 'states': states,
        'pending_in_order': [r for r in queue['run_ids'] if states[r] == 'pending'], 'started_now': []}
    save(base/'operator/queue-status.json', status)
    if phase in ('waiting_for_current_batch', 'held_failed_current_batch', 'paused'):
        return status
    if not queue.get('maintenance_authorized', False):
        status['phase'] = 'waiting_for_storage_authorization'
        save(base/'operator/queue-status.json', status)
        return status
    # Process only terminal runs. Immutable exports never restore or change training workspaces.
    for rid, state in states.items():
        receipt = base/'archives'/rid/'receipt.json'
        archived = receipt.exists() and json.loads(receipt.read_text()).get('cleanup_complete', False)
        if state == 'completed' and not archived:
            status['phase'] = 'archiving_completed'; status['archiving_run'] = rid
            save(base/'operator/queue-status.json', status)
            subprocess.run(['python3', str(base/'scripts/archive_completed.py'), '--base', str(base), '--run-id', rid], check=True)
    if candidates:
        status['phase'] = 'preparing_storage'; save(base/'operator/queue-status.json', status)
        subprocess.run(['python3', str(base/'scripts/prepare_storage.py'), '--base', str(base)], check=True)
        import shutil
        if shutil.disk_usage('/data').free < 20 * 2**30 or shutil.disk_usage('/').free < 5 * 2**30:
            status['phase'] = 'held_low_disk'; save(base/'operator/queue-status.json', status)
            return status
        for rid in candidates:
            if (base/'operator/queue-paused').exists() or active_count() >= queue['max_parallel']:
                break
            launch(base, entries[rid]); status['started_now'].append(rid); states[rid] = 'running'
    status.pop('archiving_run', None)
    status['phase'] = phase
    status['active_runs'] = active_count()
    status['pending_in_order'] = [r for r in queue['run_ids'] if states[r] == 'pending']
    save(base/'operator/queue-status.json', status)
    return status


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--base', type=Path, default=BASE)
    parser.add_argument('--once', action='store_true')
    args = parser.parse_args()
    base = args.base
    queue = json.loads((base/'queue.json').read_text())
    expected=[f'd41-s5-r25-t{t:02d}-rep{r:02d}' for t in (40,35,30,25,20) for r in range(1,9)]
    if queue['run_ids'] != expected or queue['max_parallel'] != 12:
        raise RuntimeError('Queue is not the authorized forty-run / twelve-parallel batch')
    (base/'operator').mkdir(exist_ok=True)
    with (base/'operator/dispatch.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while True:
            try:
                queue = json.loads((base/'queue.json').read_text())
                if queue['run_ids'] != expected or queue['max_parallel'] != 12:
                    raise RuntimeError('Queue contents changed outside the authorized batch')
                status = tick(base, queue)
                print(json.dumps({k: status.get(k) for k in ('observed_at_utc','phase','active_runs','started_now')}), flush=True)
                if status['phase'] == 'completed' or args.once:
                    return
            except Exception as exc:
                save(base/'operator/queue-status.json', {'observed_at_utc':datetime.now(timezone.utc).isoformat(),
                     'phase':'held_operator_error','error':str(exc)})
                print('Queue held: ' + str(exc), flush=True)
                if args.once:
                    raise
            time.sleep(30)


if __name__ == '__main__':
    main()
