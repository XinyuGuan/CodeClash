"""Real Docker/native MiniSWE recovery check with deterministic model outputs and zero HTTP."""
import copy
import hashlib
import importlib.util
import json
import os
import subprocess
import tempfile
from pathlib import Path

import requests
import yaml
from minisweagent.models.test_models import make_output
from codeclash import REPO_DIR
from codeclash.tournaments.pvp import PvpTournament

base=Path('/data/marketclash-native/2026-11-29-d41-budget-grid')
spec=importlib.util.spec_from_file_location('resume_native',base/'scripts/resume_native.py')
recovery=importlib.util.module_from_spec(spec);spec.loader.exec_module(recovery)
def no_http(*args,**kwargs):raise AssertionError('Offline recovery validation must not call HTTP/model APIs')
requests.sessions.Session.request=no_http

template=yaml.safe_load((REPO_DIR/'configs/mini/default.yaml').read_text())
players=[]
for name in ('p0','p1'):
    action=f'''python - <<'INNER'
from pathlib import Path
import subprocess
p=Path('resume-round.txt')
r=int(p.read_text())+1 if p.exists() else 1
assert r in (1,2), 'Repeated developer round'
if r==2:
    assert Path('/logs/edits/{name}_r1.traj.json').exists()
    assert Path('/outside-workspace-note').read_text()=='kept'
    assert Path('/logs/rounds/1').is_dir()
Path('trader.py').write_text('def on_step(obs): return []\\n')
Path('/outside-workspace-note').write_text('kept')
p.write_text(str(r))
subprocess.run(['market-test','trader.py','--sims','1','--output',f'local-test-{{r}}'],check=True)
INNER'''
    outputs=[make_output('Check persisted history, files and local testing.',[{'command':action}],cost=0),
             make_output('Submit.',[{'command':'echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT'}],cost=0)]
    players.append({'agent':'mini','name':name,'push':False,'no_internet':True,
                    'config':{'agent':{**template,'step_limit':4,'cost_limit':1},
                              'model':{'model_name':'offline-resume-check','model_class':'deterministic','outputs':outputs,'cost_per_call':0}}})
config={'tournament':{'rounds':2,'transparent':False},
        'game':{'name':'MarketClash','information_mode':'market','market':'multi-s5-v2','sims_per_round':2,'n_steps':30,'seed':'offline-resume-verification','decision_timeout':0.5},
        'players':players,'prompts':{'game_description':'{{arena_description}}\nRound {{round}} of {{rounds}}.'}}
root=Path(tempfile.mkdtemp(prefix='native-resume-check-',dir=base/'tmp'))
old=None;restored=None;ids=[]
try:
    old=PvpTournament(copy.deepcopy(config),output_dir=root,keep_containers=True)
    envs=[old.game.environment,*[a.environment for a in old.agents]]
    ids=[e.container_id for e in envs]
    for e in envs:e.cleanup=lambda:None
    old.run_competition_phase(0)
    old.run_edit_phase(1)
    old.game._public_service.close()
    old.cleanup_handlers()
    metadata=json.loads((root/'metadata.json').read_text())
    first_stats={p['name']:copy.deepcopy(p['agent_stats']['1']) for p in metadata['agents']}
    histories={a.name:hashlib.sha256((root/'players'/a.name/f'{a.name}_r1.traj.json').read_bytes()).hexdigest() for a in old.agents}
    bindings={'arena':{'container':old.game.environment.container_id,'config':old.game.environment.config.model_dump()},'players':{}}
    for a in old.agents:
        info=json.loads(subprocess.check_output(['docker','inspect',a.environment.container_id]))[0]
        exchange=next(x['Source'] for x in info['Mounts'] if x['Destination']=='/market-service')
        bindings['players'][a.name]={'container':a.environment.container_id,'config':a.environment.config.model_dump(),'exchange':exchange}
    restored,start,ready=recovery.restore_tournament(metadata,root,bindings)
    assert (start,ready)==(1,True)
    assert restored.game._rounds_executed==1
    scored=[];native_score=restored.run_competition_phase
    def score(r):scored.append(r);return native_score(r)
    restored.run_competition_phase=score
    restored.run(start_round=start,first_edit_done=ready)
    assert scored==[1,2]
    assert restored.config==metadata['config']
    for a in restored.agents:
        assert a.environment.container_id==bindings['players'][a.name]['container']
        assert a._metadata['agent_stats'][1]==first_stats[a.name]
        assert a._metadata['agent_stats'][2]['api_calls']==2
        assert a._metadata['agent_stats'][2]['exit_status']=='Submitted'
        assert hashlib.sha256((root/'players'/a.name/f'{a.name}_r1.traj.json').read_bytes()).hexdigest()==histories[a.name]
        result=a.environment.execute('cat resume-round.txt')
        assert result['output'].strip()=='2',result
        assert set(a._metadata['round_tags'])=={0,1,2}
    report={'passed':True,'http_model_calls':0,'native_mini_players':2,'scored_after_recovery':scored,
            'first_round_reedited':False,'same_containers':True,'history_and_outside_workspace_files_preserved':True,
            'local_market_test_after_recovery':True,'configuration_unchanged':True,'round_tags':[0,1,2],
            'fixture_root':str(root)}
    (base/'analysis/native-resume-docker-validation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report),flush=True)
finally:
    for t in (old,restored):
        if t is not None and hasattr(t.game,'_public_service'):t.game._public_service.close()
    for cid in ids:subprocess.run(['docker','rm','-f',cid],stdout=subprocess.DEVNULL,check=False)
