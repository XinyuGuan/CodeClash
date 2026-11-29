import json,re,subprocess
from pathlib import Path
from datetime import datetime,timezone
base=Path('/data/marketclash-native/2026-11-29-d41-r5-t30')
result={'observed_at_utc':datetime.now(timezone.utc).isoformat(),'runs':[]}
for rep in ('01','02'):
    rid='d41-s5-r05-t30-rep'+rep
    root=next((base/'runs'/rid).glob('PvpTournament.*'))
    meta=json.loads((root/'metadata.json').read_text())
    log=(root/'everything.log').read_text(errors='replace')
    players=[]
    for detail in meta['round_stats']['0']['details']:
        try:d=json.loads(detail)
        except (TypeError,ValueError):continue
        players.append({k:d.get(k) for k in ['player','mean_pnl','decisions','errors','timeouts','days_disabled','orders']})
    ids=list(dict.fromkeys(re.findall(r'Started container minisweagent-[^\s]+ with ID ([0-9a-f]{64})',log)))
    containers=[]
    for cid in ids:
        info=json.loads(subprocess.check_output(['docker','inspect',cid],text=True))[0]
        env_names=[v.split('=',1)[0] for v in info['Config']['Env']]
        containers.append({'id':cid,'running':info['State']['Running'],
          'credential_env_present':any('API_KEY' in n or n=='GITHUB_TOKEN' for n in env_names),
          'docker_socket_mounted':any(m['Destination']=='/var/run/docker.sock' for m in info['Mounts']),
          'mount_destinations':[m['Destination'] for m in info['Mounts']]})
    result['runs'].append({'run_id':rid,'initial_players':players,'containers':containers,
       'internet_disabled_events':log.count('Internet disabled for container'),
       'internet_disable_failure':'FAILED to disable internet' in log,
       'initial_valid_submissions':{p:s['valid_submit'] for p,s in meta['round_stats']['0']['player_stats'].items()},
       'development_test_count':len(list((root/'development-tests').glob('*/*/execution.json')))})
(base/'operator/startup-audit.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2))
