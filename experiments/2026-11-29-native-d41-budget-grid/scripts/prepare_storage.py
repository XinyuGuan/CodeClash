"""One-time containerd data relocation, only between completed and unstarted batches."""
import argparse
import hashlib
import json
import re
import subprocess
import tomllib
from datetime import datetime,timezone
from pathlib import Path

TARGET=Path('/data/marketclash-native/containerd')
CONFIG=Path('/etc/containerd/config.toml')
DROPIN=Path('/etc/systemd/system/containerd.service.d/90-marketclash-data.conf')
IMAGE='sha256:8c0e7e0714c0929589b7195fe76fc92ef2f88997d96091bd2b6e714ed350f103'


def run(args,**kwargs):
    return subprocess.run(args,check=True,**kwargs)


def output(args):
    return subprocess.check_output(args,text=True).strip()


def save(path,data):
    tmp=path.with_suffix(path.suffix+'.tmp');tmp.write_text(json.dumps(data,indent=2)+'\n');tmp.replace(path)


def change_root(dump,target):
    data=tomllib.loads(dump)
    old=data['root']
    changed,n=re.subn(r'^root\s*=.*$', 'root = '+json.dumps(str(target)),dump,count=1,flags=re.MULTILINE)
    if n!=1:raise RuntimeError('Expected exactly one top-level containerd root')
    expected=dict(data);expected['root']=str(target)
    if tomllib.loads(changed)!=expected:raise RuntimeError('Unexpected containerd configuration change')
    return old,changed


def non_stopped_tasks(listing):
    """ctr lists stopped tasks too; only non-stopped tasks prevent idle migration."""
    lines = [line.split() for line in listing.splitlines() if line.strip()]
    if not lines or lines[0] != ['TASK', 'PID', 'STATUS']:
        raise RuntimeError('Unexpected containerd task listing')
    tasks = []
    for columns in lines[1:]:
        if len(columns) != 3 or not columns[1].isdigit():
            raise RuntimeError('Unexpected containerd task row')
        if columns[2] != 'STOPPED':
            tasks.append(columns[0])
    return tasks


def prepare(base):
    record=base/'operator/storage-ready.json'
    dump=output(['containerd','config','dump'])
    current=tomllib.loads(dump)['root']
    if record.exists():
        if current!=str(TARGET):raise RuntimeError('Recorded storage migration no longer matches configuration')
        return
    if current!= '/var/lib/containerd':raise RuntimeError('Unexpected existing containerd root; no changes made')
    if output(['docker','ps','-q']):raise RuntimeError('Storage migration waits for every running container to finish')
    active=output(['systemctl','list-units','--type=service','--state=active,activating,deactivating,reloading','--no-legend','--plain','marketclash-native-d41-s5-*.service'])
    if active:raise RuntimeError('Native training services are still active')
    for namespace in output(['ctr','namespaces','list','-q']).splitlines():
        if non_stopped_tasks(output(['ctr','-n',namespace,'tasks','list'])):raise RuntimeError('containerd has non-stopped tasks')
    if not Path('/data').is_mount():raise RuntimeError('/data is not mounted')
    before_containers=set(output(['docker','ps','-aq','--no-trunc']).splitlines())
    before_images=set(output(['docker','image','ls','-aq','--no-trunc']).splitlines())
    original=CONFIG.read_bytes() if CONFIG.exists() else None
    if DROPIN.exists():raise RuntimeError('Unexpected existing storage drop-in')
    old,changed=change_root(dump,TARGET)
    (base/'operator/storage-effective-before.toml').write_text(dump+'\n')
    (base/'operator/storage-effective-after.toml').write_text(changed+'\n')
    if original is not None:(base/'operator/storage-original-config.toml').write_bytes(original)
    TARGET.parent.mkdir(parents=True,exist_ok=True)
    TARGET.mkdir(mode=0o700,exist_ok=True)
    stopped=False
    try:
        run(['systemctl','stop','docker.socket','docker.service']);stopped=True
        run(['systemctl','stop','containerd.service'])
        run(['rsync','-aHAX','--numeric-ids',old+'/',str(TARGET)+'/'])
        comparison=output(['rsync','-aHAXnc','--numeric-ids','--delete','--itemize-changes',old+'/',str(TARGET)+'/'])
        if comparison:raise RuntimeError('Storage copy verification differed; original storage retained')
        CONFIG.parent.mkdir(parents=True,exist_ok=True)
        temporary=CONFIG.with_suffix('.toml.marketclash-tmp');temporary.write_text(changed+'\n');temporary.chmod(0o644);temporary.replace(CONFIG)
        DROPIN.parent.mkdir(parents=True,exist_ok=True)
        DROPIN.write_text('[Unit]\nRequiresMountsFor='+str(TARGET)+'\n')
        run(['systemctl','daemon-reload'])
        run(['systemctl','start','containerd.service']);run(['systemctl','start','docker.socket','docker.service'])
        if set(output(['docker','ps','-aq','--no-trunc']).splitlines())!=before_containers:raise RuntimeError('Container inventory changed after storage move')
        if set(output(['docker','image','ls','-aq','--no-trunc']).splitlines())!=before_images:raise RuntimeError('Image inventory changed after storage move')
        run(['docker','run','--rm','--pull=never','--network=none','--user=65534:65534',IMAGE,
             'python3','-c','import os,json; assert os.getuid()==65534; assert os.access("/workspace",os.R_OK|os.X_OK); print("Unprivileged runtime OK")'],timeout=60)
        save(record,{'status':'ready','finished_at_utc':datetime.now(timezone.utc).isoformat(),
             'old_root':old,'new_root':str(TARGET),'old_root_retained':True,
             'copy_check':'rsync content checksum, owners, permissions, ACLs, xattrs and hardlinks',
             'containers_preserved':len(before_containers),'images_preserved':len(before_images),
             'unprivileged_runtime_check':'passed','configuration_sha256':hashlib.sha256(CONFIG.read_bytes()).hexdigest()})
    except BaseException:
        if stopped:
            subprocess.run(['systemctl','stop','docker.socket','docker.service','containerd.service'],check=False)
            if original is None:CONFIG.unlink(missing_ok=True)
            else:CONFIG.write_bytes(original)
            DROPIN.unlink(missing_ok=True)
            subprocess.run(['systemctl','daemon-reload'],check=False)
            subprocess.run(['systemctl','start','containerd.service'],check=False)
            subprocess.run(['systemctl','start','docker.socket','docker.service'],check=False)
        raise


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--base',type=Path,required=True)
    prepare(parser.parse_args().base)
