"""Keep six slow native runs alive without restarting or pausing their containers.

The only stopped process is PID 1's idle `sleep 10h`, never a model, trader, test,
or controller. A pidfd prevents PID reuse. The tournament still owns final cleanup.
"""
import hashlib,json,os,re,signal,subprocess,time
from datetime import datetime,timezone
from pathlib import Path

B=Path('/data/marketclash-native/2026-11-29-d41-budget-grid')
IDS=['d41-s5-r25-t40-rep02','d41-s5-r25-t40-rep03','d41-s5-r25-t40-rep06',
     'd41-s5-r25-t35-rep01','d41-s5-r25-t35-rep03','d41-s5-r25-t35-rep04']
report={'at_utc':datetime.now(timezone.utc).isoformat(),'containers':[]}
for rid in IDS:
    state=subprocess.check_output(['systemctl','show','marketclash-native-'+rid,'--property=ActiveState','--value'],text=True).strip()
    if state!='active':raise RuntimeError('Run is not active: '+rid)
    root=next((B/'runs'/rid).glob('*/metadata.json')).parent
    with (root/'everything.log').open('rb') as stream:prefix=stream.read(2*1024*1024).decode(errors='replace')
    ids=set(re.findall(r'Started container minisweagent-[^\s]+ with ID ([0-9a-f]{64})',prefix))
    if len(ids)!=5:raise RuntimeError('Cannot prove five native container identities: '+rid)
    for cid in sorted(ids):
        i=json.loads(subprocess.check_output(['docker','inspect',cid]))[0]
        if not i['State']['Running'] or i['State']['Paused'] or i['Config']['Cmd']!=['sleep','10h']:
            raise RuntimeError('Unexpected container state or init command')
        pid=i['State']['Pid'];fd=os.pidfd_open(pid)
        try:
            if (Path('/proc')/str(pid)/'cmdline').read_bytes()!=b'sleep\x0010h\x00':raise RuntimeError('Init is not the idle sleep')
            if cid not in (Path('/proc')/str(pid)/'cgroup').read_text():raise RuntimeError('Host PID does not belong to the container')
            signal.pidfd_send_signal(fd,signal.SIGSTOP)
        finally:os.close(fd)
        # Verify the container is not frozen and new agent-like commands still execute.
        check=subprocess.check_output(['docker','exec',cid,'python','-c','print("container commands continue")'],text=True).strip()
        current=json.loads(subprocess.check_output(['docker','inspect',cid]))[0]
        if check!='container commands continue' or current['State']['Paused'] or current['State']['Pid']!=pid:
            raise RuntimeError('Container continuity check failed')
        report['containers'].append({'run_id':rid,'container':cid,'unchanged_init_pid':pid,'only_idle_init_timer_stopped':True,'container_paused':False,'commands_continue':True})
        (B/'analysis/native-keepalive-protection.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps({'protected_containers':len(report['containers']),'run_ids':IDS,'container_restarts':0,'container_pauses':0}),flush=True)
