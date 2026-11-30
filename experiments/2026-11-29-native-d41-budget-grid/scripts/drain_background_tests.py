"""Finish already submitted background tests before reattaching native training."""
import argparse
import json
import subprocess
import time
from pathlib import Path
from types import SimpleNamespace
from codeclash.arenas.marketclash.marketclash import MarketClashArena
from codeclash.arenas.marketclash.public.service import TestService
from codeclash.arenas.marketclash.public.workspace import execution_config,rules_for

parser=argparse.ArgumentParser();parser.add_argument('--base',type=Path,required=True);args=parser.parse_args();base=args.base
rows=json.loads((base/'analysis/recovery-files-audit.json').read_text())['agents']
services=[];containers=[];report={'model_calls':0,'runs':[]};dest=base/'analysis/background-tests-drain.json'
try:
 for rid in ('d41-s5-r25-t35-rep01','d41-s5-r25-t35-rep03'):
  root=next((base/'runs'/rid).glob('*/metadata.json')).parent
  m=json.loads((root/'metadata.json').read_text());arena=object.__new__(MarketClashArena);arena.config=m['config']
  members=[r for r in rows if r['run_id']==rid]
  first=json.loads(subprocess.check_output(['docker','inspect',members[0]['container']]))[0]
  service=TestService(execution_config(arena),rules_for(arena),root/'development-tests',first['Config']['Image'])
  services.append(service);item={'run_id':rid,'pending_before':[]};report['runs'].append(item)
  for row in members:
   cid=row['container'];info=json.loads(subprocess.check_output(['docker','inspect',cid]))[0]
   mount=next(x for x in info['Mounts'] if x['Destination']=='/market-service');exchange=Path(mount['Source'])
   pending=[p.name for p in exchange.glob('test-*') if (p/'request.json').exists() and not (p/'response.json').exists()]
   item['pending_before'].extend({'player':row['player'],'job':p} for p in pending)
   containers.append(cid);service.register(exchange,SimpleNamespace(container_id=cid),row['player'])
 dest.write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)
 while True:
  active={}
  for cid in containers:
   lines=subprocess.check_output(['docker','top',cid,'-eo','pid,comm'],text=True).splitlines()[1:]
   if [line.split()[1] for line in lines]!=['sleep']:active[cid]=lines
  report['active_containers']=active;report['observed_at']=time.time();dest.write_text(json.dumps(report,indent=2))
  if not active:break
  time.sleep(2)
 report['completed']=True;dest.write_text(json.dumps(report,indent=2));print('All pre-existing background client processes finished.',flush=True)
finally:
 for service in services:service.close()
