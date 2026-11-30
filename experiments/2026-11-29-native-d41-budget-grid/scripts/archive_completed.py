"""Archive terminal native runs, verify copies, then remove only redundant completed data."""
import argparse
import gzip
import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from datetime import datetime, timezone
from pathlib import Path


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(1024*1024), b''): h.update(block)
    return h.hexdigest()


def save(path, data):
    tmp = path.with_suffix(path.suffix+'.tmp')
    tmp.write_text(json.dumps(data, indent=2)+'\n'); tmp.replace(path)


def compressed_stream(command, dest):
    """Check command completion and byte-for-byte decompression before accepting a copy."""
    temp = dest.with_suffix(dest.suffix+'.tmp')
    expected = hashlib.sha256()
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
        try:
            with gzip.open(temp, 'wb', compresslevel=1) as output:
                for block in iter(lambda:process.stdout.read(1024*1024), b''):
                    expected.update(block); output.write(block)
            process.stdout.close()
            if process.wait() != 0:
                errors.seek(0); raise RuntimeError('Archive command failed: '+errors.read(1000).decode(errors='replace'))
        except BaseException:
            if process.poll() is None: process.kill(); process.wait()
            raise
    observed=hashlib.sha256()
    with gzip.open(temp,'rb') as f:
        for block in iter(lambda:f.read(1024*1024),b''):observed.update(block)
    if observed.digest()!=expected.digest(): raise RuntimeError('Archive decompression checksum mismatch')
    temp.replace(dest)
    return {'file':str(dest),'sha256':sha(dest),'uncompressed_sha256':expected.hexdigest(),'bytes':dest.stat().st_size}


def inspect(cid):
    p=subprocess.run(['docker','inspect',cid],capture_output=True,text=True)
    if p.returncode:
        if 'No such object' in p.stderr or 'No such container' in p.stderr: return None
        raise RuntimeError('Cannot inspect container '+cid)
    return json.loads(p.stdout)[0]


def ensure_terminal(base, rid):
    marker=json.loads((base/'operator'/(rid+'.launched.json')).read_text())
    out=subprocess.check_output(['systemctl','show',marker['unit'],'--property=ActiveState','--value'],text=True).strip()
    if out in ('active','activating','deactivating','reloading','failed'):raise RuntimeError('Run not successfully terminal: '+rid)
    roots=list((base/'runs'/rid).glob('PvpTournament.*'))
    if len(roots)!=1:raise RuntimeError('Ambiguous run directory')
    root=roots[0];meta=json.loads((root/'metadata.json').read_text())
    rounds=meta['config']['tournament']['rounds']
    if set(map(int,meta.get('round_stats',{}))) != set(range(rounds+1)):raise RuntimeError('Missing final round')
    return root,meta


def finish_cleanup(receipt, receipt_path, root):
    for item in receipt['archives']:
        if sha(Path(item['file']))!=item['sha256']:raise RuntimeError('Saved archive checksum changed')
    for cid in receipt['container_ids']:
        info=inspect(cid)
        if info is None:continue
        if info['State']['Running']:raise RuntimeError('Refuse to remove running container '+cid)
        subprocess.run(['docker','rm',cid],check=True,stdout=subprocess.DEVNULL)
    # All of these files were included in the verified full records archive.
    # Keep metadata, conversations, scores, native round archives and host logs directly readable.
    for name in ('feedback','development-tests'):
        path=root/name
        if path.is_symlink():raise RuntimeError('Unexpected symlink at cleanup target '+str(path))
        if path.exists():shutil.rmtree(path)
    for path in (root/'players').glob('*/changes_r*.json*'):
        if not (path.name.endswith('.json') or path.name.endswith('.json.gz')): continue
        if path.is_file() and not path.is_symlink():path.unlink()
    receipt['cleanup_complete']=True
    receipt['finished_at_utc']=datetime.now(timezone.utc).isoformat()
    save(receipt_path,receipt)


def _archive_locked(base,rid):
    root,meta=ensure_terminal(base,rid)
    dest=base/'archives'/rid;dest.mkdir(parents=True,exist_ok=True)
    receipt_path=dest/'receipt.json'
    if receipt_path.exists():
        receipt=json.loads(receipt_path.read_text())
        if not receipt['cleanup_complete']:finish_cleanup(receipt,receipt_path,root)
        return
    text=(root/'everything.log').read_text(errors='replace')
    ids=list(dict.fromkeys(re.findall(r'Started container minisweagent-[^\s]+ with ID ([0-9a-f]{64})',text)))
    agents={a['branch_name']:a for a in meta['agents']}
    if len(ids)!=len(agents)+1:raise RuntimeError('Expected exactly the native arena and player containers')
    for cid in ids:
        info=inspect(cid)
        if info is None or info['State']['Running']:raise RuntimeError('Container is missing or still running: '+cid)
    records=[];snapshots=[];seen=set();base_count=0
    with tempfile.TemporaryDirectory(prefix=rid+'-archive-',dir=base/'tmp') as scratch:
        for cid in ids:
            git_dir=Path(scratch)/cid
            subprocess.run(['docker','cp',cid+':/workspace/.git',str(git_dir)],check=True,capture_output=True)
            git=['git','--git-dir='+str(git_dir)]
            branch=subprocess.check_output(git+['branch','--show-current'],text=True).strip()
            if branch in agents:
                agent=agents[branch];name=agent['name'];seen.add(agent['player_unique_id'])
                prefix=agent['player_unique_id']+'-round-'
                tags=[t for t in subprocess.check_output(git+['tag','--list'],text=True).splitlines() if t.startswith(prefix)]
                expected=set(range(meta['config']['tournament']['rounds']+1))
                if {int(t.removeprefix(prefix)) for t in tags}!=expected:raise RuntimeError('Missing round Git tags for '+name)
                for tag in sorted(tags,key=lambda t:int(t.removeprefix(prefix))):
                    rnd=int(tag.removeprefix(prefix));out=base/'snapshots'/rid/name/f'round-{rnd:02d}.tar.gz';out.parent.mkdir(parents=True,exist_ok=True)
                    item=compressed_stream(git+['archive','--format=tar',tag],out);records.append(item)
                    commit=subprocess.check_output(git+['rev-parse',tag+'^{commit}'],text=True).strip()
                    trader=subprocess.run(git+['show',tag+':trader.py'],capture_output=True)
                    player_config=next(p for p in meta['config']['players'] if p['name']==name)
                    snapshots.append({'snapshot_id':f'{rid}-{name}-round{rnd:02d}','run_id':rid,'player':name,'round':rnd,
                        'total_rounds':meta['config']['tournament']['rounds'],'step_limit':player_config['config']['agent']['step_limit'],
                        'model':player_config['config']['model']['model_name'],'players':len(agents),'market':meta['config']['game']['market'],
                        'git_tag':tag,'git_commit':commit,'archive':str(out),'archive_sha256':item['sha256'],
                        'trader_sha256':hashlib.sha256(trader.stdout).hexdigest() if trader.returncode==0 else None})
            elif branch==meta['game']['game_id']:
                name='arena';base_count+=1
            else:raise RuntimeError('Container branch does not belong to this native run')
            records.append(compressed_stream(['docker','export',cid],dest/(name+'-filesystem.tar.gz')))
    if len(seen)!=len(agents) or base_count!=1:raise RuntimeError('Container ownership mismatch')
    snapshot_index=base/'snapshots'/rid/'index.json';save(snapshot_index,{'snapshots':snapshots})
    records.append({'file':str(snapshot_index),'sha256':sha(snapshot_index),'bytes':snapshot_index.stat().st_size})
    host=dest/'native-records.tar.gz'
    records.append(compressed_stream(['tar','-cf','-','-C',str(root.parent),root.name],host))
    # Compare original files, symlinks, modes and contents before deleting any originals.
    subprocess.run(['tar','--compare','--gzip','--file',str(host),'-C',str(root.parent)],check=True,capture_output=True)
    receipt={'run_id':rid,'verified':True,'cleanup_complete':False,'container_ids':ids,'archives':records,
        'snapshots':len(snapshots),'created_at_utc':datetime.now(timezone.utc).isoformat(),
        'preserved_directly':['metadata.json','all trajectories','round scores and archives','host logs'],
        'compressed_only':['feedback','development-tests','players/*/changes_r*.json'],
        'native_records_archive':str(host)}
    save(receipt_path,receipt)
    finish_cleanup(receipt,receipt_path,root)
    print(json.dumps({'archived':rid,'snapshots':len(snapshots),'containers_removed':len(ids)}),flush=True)


def archive(base,rid):
    # Serialize final archival with lossless compression of host-only round records.
    with (base/'operator'/(rid+'.maintenance.lock')).open('a') as lock:
        fcntl.flock(lock,fcntl.LOCK_EX)
        return _archive_locked(base,rid)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--base',type=Path,required=True);parser.add_argument('--run-id',required=True)
    args=parser.parse_args();archive(args.base,args.run_id)
