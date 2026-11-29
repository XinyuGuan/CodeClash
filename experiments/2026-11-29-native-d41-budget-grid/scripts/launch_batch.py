import argparse,hashlib,json,subprocess
from pathlib import Path
from datetime import datetime,timezone
base=Path('/data/marketclash-native/2026-11-29-d41-budget-grid')
source=Path('/data/marketclash-native/2026-11-29-d41-r5-t30/source')
parser=argparse.ArgumentParser();parser.add_argument('--count',type=int,default=12);args=parser.parse_args()
manifest=json.loads((base/'manifest.json').read_text())
if manifest.get('automatic_queue_enabled'):
 raise SystemExit('Use the authorized dispatcher queue; generic grid-order launch is disabled.')
for name in ('runs','operator','tmp'): (base/name).mkdir(exist_ok=True)
cred=Path('/opt/marketclash-native/credentials.env');assert cred.stat().st_mode&0o777==0o600
active_units=subprocess.check_output(['systemctl','list-units','--type=service','--state=running','--no-legend','--plain','marketclash-native-d41-s5-*.service'],text=True).splitlines()
slots=max(0,12-len(active_units))
args.count=min(args.count,slots)
started=[]
for entry in manifest['runs']:
 rid=entry['run_id']
 if entry['status']=='completed' or (base/'operator'/f'{rid}.launched.json').exists():continue
 if len(started)>=args.count:break
 config=base/'configs'/f'{rid}.yaml'
 assert hashlib.sha256(config.read_bytes()).hexdigest()==entry['config_sha256']
 output=base/'runs'/rid
 if output.exists():raise RuntimeError(f'Refuse duplicate or partial run: {rid}')
 unit='marketclash-native-'+rid
 props=subprocess.check_output(['systemctl','show',unit,'--property=ActiveState','--value'],text=True).strip()
 if props=='active':raise RuntimeError(f'Already active: {rid}')
 output.mkdir()
 cmd=['systemd-run','--unit='+unit,'--description=Native CodeClash grid '+rid,'--property=WorkingDirectory='+str(source),'--property=EnvironmentFile='+str(cred),'--property=Restart=no','--property=StandardOutput=append:'+str(base/'operator'/f'{rid}.log'),'--property=StandardError=append:'+str(base/'operator'/f'{rid}.log'),'--setenv=PYTHONUNBUFFERED=1','--setenv=PYTHONDONTWRITEBYTECODE=1','--setenv=LITELLM_LOCAL_MODEL_COST_MAP=True','--setenv=MSWEA_COST_TRACKING=default','--setenv=TMPDIR='+str(base/'tmp'),str(source/'.venv/bin/codeclash'),'run',str(config),'--output-dir',str(output),'--keep-containers']
 subprocess.run(cmd,check=True)
 record={'run_id':rid,'unit':unit,'launched_at_utc':datetime.now(timezone.utc).isoformat(),'config_sha256':entry['config_sha256'],'output_root':str(output),'auto_restart':False}
 (base/'operator'/f'{rid}.launched.json').write_text(json.dumps(record,indent=2)+'\n')
 started.append(record)
print(json.dumps({'started':len(started),'runs':started},indent=2))
