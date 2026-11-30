import copy
import json
import requests
import pytest
from tenacity import Retrying, stop_after_attempt, wait_none, retry_if_not_exception_type
from minisweagent.models import openrouter_model as upstream
from codeclash.agents import mini_openrouter_model as guard
from codeclash.agents.minisweagent import get_model

def completion(cost=0.1):
    return {'id':'gen-test','model':'deepseek/test','choices':[{'finish_reason':'tool_calls','message':{
        'role':'assistant','content':'unchanged','tool_calls':[{'id':'call-1','type':'function','function':{
            'name':'bash','arguments':json.dumps({'command':'echo COMPLETE_TASK_AND_SUBMIT_FINAL_OUTPUT'})}}]}}],
        'usage':{'cost':cost,'prompt_tokens':10,'completion_tokens':20}}

class Reply:
    def __init__(self,body,status=200):self.body=body;self.status_code=status;self.text=json.dumps(body)
    def json(self):return copy.deepcopy(self.body)
    def raise_for_status(self):
        if self.status_code>=400:raise requests.HTTPError(str(self.status_code))

@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def blocked(*a,**kw):raise AssertionError('Unexpected network')
    monkeypatch.setattr(requests,'post',blocked);monkeypatch.setattr(requests,'get',blocked)
    monkeypatch.setenv('OPENROUTER_API_KEY','offline-test-key')
    def fast(**kw):return Retrying(reraise=True,stop=stop_after_attempt(3),wait=wait_none(),
        retry=retry_if_not_exception_type(tuple(kw['abort_exceptions'])))
    monkeypatch.setattr(upstream,'retry',fast);monkeypatch.setattr(guard,'retry',fast)

def make():return get_model(config={'model_class':'openrouter','model_name':'deepseek/test','cost_tracking':'default'})

@pytest.mark.parametrize('bad',[
    {'error':{'code':503,'message':'overloaded'}},
    {'choices':[{'error':{'code':503,'message':'provider failed'},'message':{}}]},
    {'choices':[{'finish_reason':'error','message':{}}]},
    {'choices':[]}, {'choices':[None]}, [],
])
def test_http200_error_retried_before_cost(monkeypatch,bad):
    replies=iter([bad,completion()]);posts=[]
    def post(*a,**kw):posts.append(kw);return Reply(next(replies))
    monkeypatch.setattr(requests,'post',post)
    result=make().query([])
    assert len(posts)==2 and result['content']=='unchanged'
    assert result['extra']['cost']==0.1

def test_body_authentication_error_is_not_retried(monkeypatch):
    posts=[]
    def post(*a,**kw):posts.append(kw);return Reply({'error':{'code':401,'message':'bad key'}})
    monkeypatch.setattr(requests,'post',post)
    with pytest.raises(upstream.OpenRouterAuthenticationError):make().query([])
    assert len(posts)==1

def test_missing_cost_retrieves_same_generation_without_regeneration(monkeypatch,tmp_path):
    body=completion();body.pop('usage');posts=[];gets=[]
    def post(*a,**kw):posts.append(kw);return Reply(body)
    def get(url,**kw):
        gets.append((url,kw));return Reply({'data':{'id':'gen-test',**({'total_cost':0.27} if len(gets)>1 else {})}})
    monkeypatch.setattr(requests,'post',post);monkeypatch.setattr(requests,'get',get)
    model=make();model.provider_events_path=tmp_path/'provider.jsonl';result=model.query([])
    assert len(posts)==1 and len(gets)==2
    assert all(url=='https://openrouter.ai/api/v1/generation' and kw['params']=={'id':'gen-test'} for url,kw in gets)
    assert result['extra']['cost']==0.27 and result['content']=='unchanged'
    assert json.loads((tmp_path/'provider.unbilled-response.json').read_text())==body
    assert [json.loads(x)['event'] for x in model.provider_events_path.read_text().splitlines()]==['billing_lookup_started','billing_lookup_recovered']

def test_unavailable_billing_keeps_response_and_does_not_regenerate(monkeypatch,tmp_path):
    body=completion(0);posts=[];gets=[]
    def post(*a,**kw):posts.append(kw);return Reply(body)
    def get(*a,**kw):gets.append(kw);return Reply({'data':{'id':'gen-test','total_cost':0}})
    monkeypatch.setattr(requests,'post',post);monkeypatch.setattr(requests,'get',get)
    model=make();model.provider_events_path=tmp_path/'events.jsonl'
    with pytest.raises(upstream.OpenRouterAPIError):model.query([])
    assert len(posts)==1 and len(gets)==3
    assert json.loads((tmp_path/'events.unbilled-response.json').read_text())==body

def test_missing_id_is_not_silently_zero_cost(monkeypatch):
    body=completion();body.pop('id');body.pop('usage')
    monkeypatch.setattr(requests,'post',lambda *a,**kw:Reply(body))
    with pytest.raises(upstream.OpenRouterAPIError,match='refusing to invent'):make().query([])

def test_normal_response_and_other_models_unchanged(monkeypatch):
    body=completion();monkeypatch.setattr(requests,'post',lambda *a,**kw:Reply(body))
    result=make().query([])
    assert result['extra']['response']==body
    other=object();assert guard.protect_openrouter(other) is other

def test_wrong_generation_cannot_supply_cost(monkeypatch):
    monkeypatch.setattr(requests,'post',lambda *a,**kw:Reply(completion(0)))
    monkeypatch.setattr(requests,'get',lambda *a,**kw:Reply({'data':{'id':'other','total_cost':1}}))
    with pytest.raises(upstream.OpenRouterAPIError):make().query([])
