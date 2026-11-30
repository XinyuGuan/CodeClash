"""Start an explicitly verified native continuation, once per interrupted run."""
import argparse
import datetime
import json
import pathlib
import subprocess
import time

parser=argparse.ArgumentParser();parser.add_argument('--base',type=pathlib.Path,required=True);parser.add_argument('run_ids',nargs='+');args=parser.parse_args()
b=args.base;source=b/'source-resume-20261130';identity=json.loads((b/'analysis/native-resume-source-identity.json').read_text())
credential=pathlib.Path('/opt/marketclash-native/credentials.env');assert credential.stat().st_mode & 0o777==0o600
allowed={r['run_id'] for r in json.loads((b/'analysis/recovery-state-audit.json').read_text()) if r['state']=='failed'}
assert len(set(args.run_ids))==len(args.run_ids) and set(args.run_ids)<=allowed

def props(unit):
 return dict(line.split('=',1) for line in subprocess.check_output(['systemctl','show',unit,'--property=LoadState,ActiveState,SubState,Result,ExecMainStatus','--no-pager'],text=True).splitlines() if '=' in line)

def save(path,data):
 tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(data,indent=2)+'\n');tmp.replace(path)

prepared=[]
for rid in args.run_ids:
 report_path=b/'operator'/(rid+'.recovery.json');report=json.loads(report_path.read_text())
 assert report['status']=='scored' and report['score_only']
 assert props('marketclash-score-recovery-'+rid)['ActiveState'] not in ('active','activating','deactivating')
 marker_path=b/'operator'/(rid+'.launched.json');marker=json.loads(marker_path.read_text())
 assert not marker.get('recoveries'),'Refuse duplicate continuation'
 unit=marker['unit'];old_state=props(unit);assert old_state['ActiveState'] not in ('active','activating','deactivating')
 root=next((b/'runs'/rid).glob('*/metadata.json')).parent
 metadata=json.loads((root/'metadata.json').read_text());assert max(map(int,metadata['round_stats']))==report['start_round']
 prepared.append((rid,report,marker_path,marker,unit,old_state,root))

for rid,report,marker_path,marker,unit,old_state,root in prepared:
 save(b/'analysis'/(rid+'.score-recovery.json'),report)
 (root/'metadata.after-score-recovery.json').write_bytes((root/'metadata.json').read_bytes())
 entry={'started_at_utc':datetime.datetime.now(datetime.timezone.utc).isoformat(),'source_commit':identity['commit'],'source_path':str(source),
        'first_development_round':report['start_round']+1,'completed_edit_replayed':False,'old_unit_state':old_state,'launch_state':'starting'}
 marker['recoveries']=[entry];save(marker_path,marker)
 if old_state['LoadState']=='loaded':
  subprocess.run(['systemctl','reset-failed',unit],check=True)
 for _ in range(50):
  if props(unit)['LoadState']=='not-found':break
  time.sleep(.1)
 else:raise RuntimeError('Old transient unit did not unload: '+unit)
 cmd=['systemd-run','--unit='+unit,'--description=Continue preserved native MarketClash '+rid,
      '--property=WorkingDirectory='+str(source),'--property=EnvironmentFile='+str(credential),'--property=Restart=no',
      '--property=StandardOutput=append:'+str(b/'operator'/(rid+'.log')),'--property=StandardError=append:'+str(b/'operator'/(rid+'.log')),
      '--setenv=PYTHONPATH='+str(source),'--setenv=PYTHONUNBUFFERED=1','--setenv=PYTHONDONTWRITEBYTECODE=1',
      '--setenv=LITELLM_LOCAL_MODEL_COST_MAP=True','--setenv=MSWEA_COST_TRACKING=default','--setenv=MARKETCLASH_RECOVERY_COMMIT='+identity['commit'],
      '--setenv=TMPDIR='+str(b/'tmp'),str(source/'.venv/bin/python'),str(b/'scripts/resume_native.py'),'--base',str(b),'--run-id',rid]
 subprocess.run(cmd,check=True);entry['launch_state']='started';save(marker_path,marker)
 print(json.dumps({'run_id':rid,'first_development_round':entry['first_development_round'],'unit':unit}),flush=True)
