"""Maintain verified copies on the previously authorized four-core archive host."""
import argparse,fcntl,hashlib,json,shutil,subprocess,time
from datetime import datetime,timezone
from pathlib import Path

HOST='159.223.134.84'
DEST=Path('/opt/marketclash-generalization/archives-r2-primary')
SSH='ssh -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=15 -o UserKnownHostsFile=/opt/marketclash-generalization/archive_known_hosts -i /opt/marketclash-generalization/archive_ed25519'

def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):h.update(block)
    return h.hexdigest()

def save(p,d):
    tmp=p.with_suffix(p.suffix+'.tmp');tmp.write_text(json.dumps(d,indent=2)+'\n');tmp.replace(p)

def offload(base,rid):
    with (base/'operator'/(rid+'.maintenance.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        path=base/'archives'/rid/'receipt.json'
        if not path.exists():return
        r=json.loads(path.read_text())
        if not (r.get('verified') and r.get('cleanup_complete')):return
        state=subprocess.check_output(['systemctl','show','marketclash-native-'+rid,'--property=ActiveState','--value'],text=True).strip()
        if state!='inactive':return
        for item in r['archives']:
            p=Path(item['file'])
            if p.parent!=path.parent or not p.name.endswith('.tar.gz') or item.get('local_removed'):continue
            if p.is_symlink() or not p.is_file() or sha(p)!=item['sha256']:raise RuntimeError('Archive identity or checksum changed: '+str(p))
            name='native-20261129-'+rid+'-'+p.name
            command=['rsync','-t','--checksum','--itemize-changes','-e',SSH,str(p),'root@'+HOST+':./'+name]
            subprocess.run(command,check=True,capture_output=True)
            checked=subprocess.run(command[:1]+['--dry-run']+command[1:],check=True,capture_output=True,text=True)
            if checked.stdout.strip():raise RuntimeError('Remote checksum verification differs; original retained')
            item.update(remote_host=HOST,remote_file=str(DEST/name),remote_verified_at_utc=datetime.now(timezone.utc).isoformat(),local_removed=False)
            save(path,r);p.unlink();item['local_removed']=True;save(path,r)
            print(json.dumps({'run_id':rid,'offloaded':p.name,'free_gib':round(shutil.disk_usage(base).free/2**30,2)}),flush=True)

def main():
    p=argparse.ArgumentParser();p.add_argument('--base',type=Path,required=True);p.add_argument('--once',action='store_true');a=p.parse_args()
    with (a.base/'operator/offload.lock').open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        while True:
            errors=[]
            for rid in json.loads((a.base/'queue.json').read_text())['run_ids']:
                try:offload(a.base,rid)
                except BlockingIOError:continue
                except Exception as e:errors.append({'run_id':rid,'error':str(e)})
            save(a.base/'operator/offload-status.json',{'observed_at_utc':datetime.now(timezone.utc).isoformat(),'free_gib':round(shutil.disk_usage(a.base).free/2**30,2),'errors':errors})
            if a.once:return
            time.sleep(60)

if __name__=='__main__':main()
