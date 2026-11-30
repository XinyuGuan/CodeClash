import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from codeclash.arenas.marketclash.public.service import TestService
from codeclash.tournaments.pvp import PvpTournament


def tournament(scored=()):
    t=object.__new__(PvpTournament)
    t.config={'tournament':{'rounds':3}}
    t._metadata={'round_stats':{i:{'winner':'alpha'} for i in scored}}
    t.early_stop=None
    events=[]
    t.run_edit_phase=lambda r: events.append(('edit',r))
    def score(r):
        events.append(('score',r));t._metadata['round_stats'][r]={'winner':'alpha'}
    t.run_competition_phase=score
    t._compress_round_folder=lambda r:events.append(('compress',r))
    t.end=lambda:events.append(('end',))
    return t,events


def test_default_keeps_native_order():
    t,events=tournament();t.run()
    assert events==[('score',0),('edit',1),('score',1),('edit',2),('score',2),('edit',3),('score',3),('compress',3),('end',)]


def test_ready_submission_is_scored_once_without_more_model_calls():
    t,events=tournament((0,1));t.run(start_round=2,first_edit_done=True)
    assert events==[('score',2),('edit',3),('score',3),('compress',3),('end',)]


def test_continuation_before_edit():
    t,events=tournament((0,1));t.run(start_round=2)
    assert events==[('edit',2),('score',2),('edit',3),('score',3),('compress',3),('end',)]


@pytest.mark.parametrize('scored,start,ready',[((),0,True),((0,),2,True),((0,1,2),2,True),((0,2),3,True),((),4,False)])
def test_inconsistent_checkpoint_rejected(scored,start,ready):
    t,events=tournament(scored)
    with pytest.raises(ValueError):t.run(start_round=start,first_edit_done=ready)
    assert events==[]


def test_failure_still_ends_without_next_edit():
    t,events=tournament((0,1));t.run_competition_phase=Mock(side_effect=RuntimeError('fixture'))
    with pytest.raises(RuntimeError):t.run(start_round=2,first_edit_done=True)
    assert events==[('end',)]


def test_restarted_service_preserves_old_response_and_executes_new_request(tmp_path):
    exchange=tmp_path/'exchange';exchange.mkdir()
    old=exchange/'test-1-1';old.mkdir();(old/'request.json').write_text('{}');(old/'response.json').write_text('{"old":true}')
    new=exchange/'test-2-2';new.mkdir();(new/'request.json').write_text('{}')
    service=TestService({'timeout':1},{},tmp_path/'logs','unused')
    calls=[]
    def handle(request,env,player,name):calls.append(name);return {'new':True}
    service._handle=handle
    try:
        service.register(exchange,SimpleNamespace(),'alpha')
        deadline=time.monotonic()+3
        while not (new/'response.json').exists() and time.monotonic()<deadline:time.sleep(.02)
    finally:service.close()
    assert calls==['test-2-2']
    assert (old/'response.json').read_text()=='{"old":true}'
    assert json.loads((new/'response.json').read_text())=={'new':True}


@pytest.fixture
def recovery():
    import importlib.util
    from pathlib import Path
    path=Path(__file__).resolve().parents[1]/'experiments/2026-11-29-native-d41-budget-grid/scripts/resume_native.py'
    spec=importlib.util.spec_from_file_location('resume_native_unit',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def checkpoint():
    return {'config':{'tournament':{'rounds':3}},'round_stats':{'0':{},'1':{}},
            'agents':[{'name':n,'round_tags':{'0':'zero','1':'one','2':'two'},
                       'agent_stats':{'1':{'exit_status':'Submitted'},'2':{'exit_status':'LimitsExceeded'}}} for n in ('a','b')]}


def test_resume_point_distinguishes_scored_from_submitted(recovery):
    data=checkpoint()
    assert recovery.resume_point(data)==(2,True)
    data['round_stats']['2']={}
    assert recovery.resume_point(data)==(3,False)


@pytest.mark.parametrize('broken',['usage','tags','status','players','complete'])
def test_resume_point_rejects_partial_agent_state(recovery,broken):
    data=checkpoint();a=data['agents'][0]
    if broken=='usage':del a['agent_stats']['2']
    if broken=='tags':del a['round_tags']['1']
    if broken=='status':a['agent_stats']['2']['exit_status']='ContextWindowExceeded'
    if broken=='players':a['round_tags']['3']='three';a['agent_stats']['3']={'exit_status':'Submitted'}
    if broken=='complete':data['round_stats'].update({'2':{},'3':{}})
    with pytest.raises(ValueError):recovery.resume_point(data)


def test_market_counter_counts_only_executed_games(recovery):
    data={'round_stats':{str(i):{'player_stats':{str(j):{'valid_submit':v} for j,v in enumerate(values)}}
                         for i,values in enumerate([(True,True),(True,False),(False,False),(True,True)])}}
    assert recovery.execution_count(data)==2
