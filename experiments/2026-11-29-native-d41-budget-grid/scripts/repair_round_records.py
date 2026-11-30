"""Repair missing host records only; never run an agent or alter a Git commit."""
import gc
import hashlib
import json
import resource
import subprocess
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from minisweagent.environments.docker import DockerEnvironmentConfig
from codeclash.agents.change_record import write_round_changes

BASE = Path('/data/marketclash-native/2026-11-29-d41-budget-grid')
AUDIT = BASE/'analysis/recovery-files-audit.json'
REPORT = BASE/'analysis/round-record-repair.json'

def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''): h.update(chunk)
    return h.hexdigest()

def save(report):
    temp = REPORT.with_suffix('.tmp')
    temp.write_text(json.dumps(report,indent=2)+'\n')
    temp.replace(REPORT)

def main():
    report = {'started_at_utc':datetime.now(timezone.utc).isoformat(), 'source_commit':'881b34c',
              'model_calls':0,'agent_workspaces_modified':False,'records':[]}
    save(report)
    # Largest observed failure first, then process the rest serially to bound host memory.
    items=json.loads(AUDIT.read_text())['agents']
    items.sort(key=lambda r:(not(r['run_id']=='d41-s5-r25-t35-rep01' and r['player']=='delta'),r['run_id'],r['player']))
    for row in items:
        rid,name,n,cid=row['run_id'],row['player'],row['round'],row['container']
        result={'run_id':rid,'player':name,'round':n}
        report['records'].append(result)
        root=next((BASE/'runs'/rid).glob('*/metadata.json')).parent
        path=root/'players'/name/f'changes_r{n}.json'
        started=time.monotonic()
        if path.exists():
            try:
                data=json.loads(path.read_text())
                assert data['round']==n and all(k in data for k in ('full_diff','incremental_diff','modified_files'))
                result.update(status='existing_valid',bytes=path.stat().st_size)
                del data;gc.collect();save(report);print(json.dumps(result),flush=True);continue
            except (ValueError,AssertionError,KeyError):
                result['invalid_original_sha256']=digest(path)
                backup=path.with_name(path.name+'.before-record-repair')
                if backup.exists():raise RuntimeError('Refuse overwriting prior recovery backup')
                path.rename(backup)
        state=json.loads(subprocess.check_output(['docker','inspect',cid]))[0]['State']
        if not state['Running']:
            result['status']='held_container_stopped';save(report);print(json.dumps(result),flush=True);continue
        traj=root/'players'/name/f'{name}_r{n}.traj.json'
        trajectory=json.loads(traj.read_text())
        config=DockerEnvironmentConfig(**trajectory['info']['config']['environment'])
        assert config.timeout==30
        environment=SimpleNamespace(container_id=cid,config=config)
        metadata=json.loads((root/'metadata.json').read_text())
        player=next(p for p in metadata['agents'] if p['name']==name)
        tags=player['round_tags']
        head=subprocess.check_output(['docker','exec','-w',config.cwd,cid,'git','rev-parse','HEAD'],text=True).strip()
        assert head==row['commit'],'HEAD changed since read-only audit'
        current=subprocess.check_output(['docker','exec',cid,'cat','/workspace/trader.py'])
        assert hashlib.sha256(current).hexdigest()==row['trader_sha256'],'Code changed since audit'
        write_round_changes(environment,round=n,initial_tag=tags['0'],previous_tag=tags[str(n-1)],current_tag=tags[str(n)],destination=path)
        writer_peak=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024
        data=json.loads(path.read_text())
        assert data['round']==n and set(data)=={'round','full_diff','incremental_diff','modified_files','timestamp'}
        if 'trader.py' in data['modified_files']:
            assert data['modified_files']['trader.py']==current.decode(errors='replace')
        assert subprocess.check_output(['docker','exec','-w',config.cwd,cid,'git','rev-parse','HEAD'],text=True).strip()==head
        result.update(status='repaired',bytes=path.stat().st_size,sha256=digest(path),seconds=round(time.monotonic()-started,2),process_peak_mib_before_decode=round(writer_peak,2))
        del data;gc.collect();save(report);print(json.dumps(result),flush=True)
    report['finished_at_utc']=datetime.now(timezone.utc).isoformat();save(report)

if __name__=='__main__':main()
