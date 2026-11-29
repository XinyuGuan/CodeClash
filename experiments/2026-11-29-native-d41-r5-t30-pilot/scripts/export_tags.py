"""Export immutable native Git tags; never change developer files or training state."""
from pathlib import Path
import hashlib,json,subprocess,tarfile
from datetime import datetime,timezone
base=Path('/data/marketclash-native/2026-11-29-d41-r5-t30')
audit=json.loads((base/'operator/startup-audit.json').read_text())
rows=[]
for run in audit['runs']:
    rid=run['run_id'];root=next((base/'runs'/rid).glob('PvpTournament.*'))
    meta=json.loads((root/'metadata.json').read_text())
    agents_by_branch={a['branch_name']:a for a in meta['agents']}
    for container in run['containers'][1:]:
        cid=container['id']
        branch=subprocess.check_output(['docker','exec',cid,'git','branch','--show-current'],text=True).strip()
        agent=agents_by_branch[branch];name=agent['name']
        tags=subprocess.check_output(['docker','exec',cid,'git','tag','--list'],text=True).splitlines()
        prefix=agent['player_unique_id']+'-round-'
        for tag in tags:
            if not tag.startswith(prefix):continue
            round_num=int(tag.removeprefix(prefix))
            dest=base/'snapshots'/rid/name/f'round-{round_num:02d}.tar'
            dest.parent.mkdir(parents=True,exist_ok=True)
            if not dest.exists():
                tmp=dest.with_suffix('.tmp')
                with tmp.open('wb') as f:
                    subprocess.run(['docker','exec',cid,'git','archive','--format=tar',tag],stdout=f,stderr=subprocess.PIPE,check=True)
                with tarfile.open(tmp) as tar:tar.getmembers()
                tmp.rename(dest)
            with tarfile.open(dest) as tar:
                try:
                    trader=tar.extractfile('trader.py').read()
                except KeyError:
                    trader=None
            commit=subprocess.check_output(['docker','exec',cid,'git','rev-parse',tag+'^{commit}'],text=True).strip()
            rows.append({'snapshot_id':f'{rid}-{name}-round{round_num:02d}',
              'run_id':rid,'player':name,'round':round_num,'total_rounds':5,'step_limit':30,
              'model':'deepseek/deepseek-v4.1-flash','players':4,'market':'multi-s5-v2',
              'git_tag':tag,'git_commit':commit,'archive':str(dest),
              'archive_sha256':hashlib.sha256(dest.read_bytes()).hexdigest(),
              'trader_sha256':hashlib.sha256(trader).hexdigest() if trader is not None else None})
output={'observed_at_utc':datetime.now(timezone.utc).isoformat(),'snapshots':rows}
(base/'operator/code-snapshots.json').write_text(json.dumps(output,indent=2)+'\n')
print(json.dumps({'snapshots':len(rows),'rounds':sorted({r['round'] for r in rows})}))
