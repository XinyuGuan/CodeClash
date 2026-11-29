from pathlib import Path
import json,subprocess,shutil
from datetime import datetime,timezone
base=Path('/data/marketclash-native/2026-11-29-d41-r5-t30')
def read(path):
    try:return json.loads(path.read_text())
    except (OSError,ValueError):return {}
def unit_info(name):
    out=subprocess.check_output(['systemctl','show',name,'--property=ActiveState,SubState,MainPID,ExecMainStatus,ExecMainStartTimestamp,CPUUsageNSec,MemoryCurrent','--no-pager'],text=True)
    return dict(line.split('=',1) for line in out.splitlines() if '=' in line)
result={'observed_at_utc':datetime.now(timezone.utc).isoformat(),'runs':[],
 'storage':{p:{'free_gib':round(shutil.disk_usage(p).free/2**30,2),'used_gib':round(shutil.disk_usage(p).used/2**30,2)} for p in ['/','/data']}}
for rep in ('01','02'):
    rid='d41-s5-r05-t30-rep'+rep
    roots=list((base/'runs'/rid).glob('PvpTournament.*'))
    entry={'run_id':rid,'unit':unit_info('marketclash-native-'+rid),'path':str(roots[0]) if roots else None}
    if roots:
        run=roots[0];meta=read(run/'metadata.json');rounds=meta.get('round_stats',{})
        entry['scored_rounds']=[int(r) for r in rounds]
        entry['scores']={r:info.get('scores') for r,info in rounds.items()}
        entry['scoring_in_progress']=[{'native_execution_directory':p.name,'round':len(rounds),'days_saved':len(list((p/'days').glob('day_*.json')))} for p in (run/'market-executions').glob('round-*')]
        entry['agents']={};entry['recorded_cost_usd']=0;entry['api_calls']=0
        for p in (run/'players').iterdir():
            traces=[]
            for tr in sorted(p.glob('*.traj.json')):
                data=read(tr)
                if not data: continue
                info=data['info'];stats=info['model_stats'];messages=data['messages']
                raw=[m.get('extra',{}).get('response',{}).get('usage',{}) for m in messages]
                traces.append({'round':int(tr.stem.split('_r')[-1].split('.')[0]),'api_calls':stats['api_calls'],
                  'recorded_cost_usd':stats['instance_cost'],'exit_status':info.get('exit_status',''),
                  'assistant_responses':sum(m.get('role')=='assistant' for m in messages),
                  'input_tokens':sum(u.get('prompt_tokens',0) or 0 for u in raw),
                  'output_tokens':sum(u.get('completion_tokens',0) or 0 for u in raw),
                  'updated_at_utc':datetime.fromtimestamp(tr.stat().st_mtime,timezone.utc).isoformat()})
                entry['recorded_cost_usd']+=stats['instance_cost'];entry['api_calls']+=stats['api_calls']
            entry['agents'][p.name]=traces
        entry['recorded_cost_usd']=round(entry['recorded_cost_usd'],6)
        entry['service_error_logs']=[str(p) for p in (run/'development-tests').glob('service-errors.log')]
    result['runs'].append(entry)
print(json.dumps(result,indent=2))
