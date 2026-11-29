from pathlib import Path
import json,subprocess,shutil,time
from datetime import datetime,timezone
base=Path('/data/marketclash-native/2026-11-29-d41-budget-grid')
def read(p):
 try:return json.loads(p.read_text())
 except (OSError,ValueError):return {}
rows=[]
for marker in sorted((base/'operator').glob('*.launched.json')):
 launch=read(marker);rid=launch['run_id'];unit=launch['unit']
 info=subprocess.check_output(['systemctl','show',unit,'--property=ActiveState,SubState,ExecMainStatus,MainPID','--no-pager'],text=True)
 row={**launch,'unit_state':dict(l.split('=',1) for l in info.splitlines() if '=' in l)}
 roots=list((base/'runs'/rid).glob('PvpTournament.*'))
 if roots:
  root=roots[0];meta=read(root/'metadata.json')
  row['scored_rounds']=sorted(map(int,meta.get('round_stats',{})))
  row['players']=[];row['calls']=0;row['cost_usd']=0
  for player in sorted((root/'players').glob('*')):
   histories=[]
   for p in sorted(player.glob('*.traj.json')):
    d=read(p);i=d.get('info',{});stats=i.get('model_stats',{})
    histories.append({'file':p.name,'calls':stats.get('api_calls',0),'exit_status':i.get('exit_status'),'cost_usd':stats.get('instance_cost',0),'mtime':p.stat().st_mtime})
   row['players'].append({'player':player.name,'phases':histories})
   row['calls']+=sum(h['calls'] for h in histories)
   row['cost_usd']+=sum(h['cost_usd'] for h in histories)
  row['runtime_errors']=0;row['runtime_timeouts']=0
  for stats in meta.get('round_stats',{}).values():
   for raw in stats.get('details',[]):
    if isinstance(raw,str):
     try:detail=json.loads(raw)
     except (TypeError,ValueError):continue
     row['runtime_errors']+=detail.get('errors',0) or 0;row['runtime_timeouts']+=detail.get('timeouts',0) or 0
  row['service_error_logs']=[str(p) for p in (root/'development-tests').rglob('service-errors.log')]
  row['initial_days_saved']=sum(len(list(p.glob('days/day_*.json'))) for p in (root/'market-executions').glob('*'))
  row['log_error_lines']=[]
  for p in (root/'everything.log',base/'operator'/f'{rid}.log'):
   if not p.exists():continue
   for l in p.read_text(errors='replace').splitlines():
    if ('ERROR' in l or 'CRITICAL' in l) and ('MarketClash' in l or 'PvpTournament' in l or 'Traceback' in l):row['log_error_lines'].append(l[:300])
 rows.append(row)
out={'observed_at_utc':datetime.now(timezone.utc).isoformat(),'runs':rows,'active':sum(r['unit_state'].get('ActiveState')=='active' for r in rows),'api_calls':sum(r.get('calls',0) for r in rows),'storage':{str(p):{'free_gib':round(shutil.disk_usage(p).free/2**30,2)} for p in (Path('/'),Path('/data'))}}
(base/'operator/status.json').write_text(json.dumps(out,indent=2)+'\n')
print(json.dumps({'observed_at_utc':out['observed_at_utc'],'active':out['active'],'calls':out['api_calls'],'storage':out['storage'],'runs':[{'run_id':r['run_id'],'state':r['unit_state'],'scored_rounds':r.get('scored_rounds'),'initial_days_saved':r.get('initial_days_saved'),'calls':r.get('calls'),'errors':r.get('runtime_errors'),'timeouts':r.get('runtime_timeouts'),'service_errors':r.get('service_error_logs'),'log_errors':r.get('log_error_lines')} for r in rows]},indent=2))
