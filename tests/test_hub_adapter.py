import copy,json
from pathlib import Path
import httpx,pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
import backend.hub_adapter as hub_adapter
from backend.hub_adapter import HubClient,ReplayLedger,router,validate_message
ROOT=Path(__file__).resolve().parents[1]
TRACE=json.loads((ROOT/'mock_integrations/phase1_expected_trace.json').read_text())
def test_replay():
    ledger=ReplayLedger()
    for m in TRACE: assert ledger.accept(m)=='accepted'
    assert len(ledger.messages)==13 and len(ledger.tasks)==3
    assert all(x[1]=='completed' for x in ledger.tasks.values())
    assert ledger.accept(TRACE[0])=='duplicate'
    bad=copy.deepcopy(TRACE[0]); bad['payload']['patient_count']=3
    with pytest.raises(ValueError,match='Conflicting'): ledger.accept(bad)
def test_wrong_direction():
    m=copy.deepcopy(TRACE[0]); m['source_agent_id']='healthcare.intake-assessment'
    with pytest.raises(ValueError,match='Wrong source'): validate_message(m)
def test_missing_ack():
    ledger=ReplayLedger(); ledger.accept(TRACE[2])
    with pytest.raises(ValueError,match='without accepted'): ledger.accept(TRACE[4])
def test_bad_payload():
    m=copy.deepcopy(TRACE[0]); del m['payload']['patient_count']
    with pytest.raises(ValueError,match='Payload'): validate_message(m)
def test_http_client():
    def handler(req):
        assert req.headers['X-API-Key']=='fake-test-key'
        if req.method=='GET': return httpx.Response(200,json={'items':[TRACE[0]],'next_cursor':'opaque'})
        m=json.loads(req.content)
        if req.url.path=='/v1/agents': return httpx.Response(200,json={'agent_id':m['agent_id'],'registered':True})
        assert req.url.path=='/v1/events'; return httpx.Response(202,json={'message_id':m['message_id'],'accepted':True})
    c=HubClient('https://hub.invalid','fake-test-key',{'R11'},transport=httpx.MockTransport(handler))
    try:
        assert c.register('healthcare.intake-assessment','H1','assessment')['registered']
        assert c.send(TRACE[1])['accepted']
        assert c.poll()['next_cursor']=='opaque'
        with pytest.raises(ValueError): c.send(TRACE[0])
        with pytest.raises(ValueError): c.send(TRACE[2])
    finally: c.close()
def test_routes():
    app=FastAPI(); app.include_router(router); c=TestClient(app)
    assert c.get('/hub/status').json()['hub_connected'] is False
    assert c.post('/hub/replay').json()['messages']==13
    assert c.post('/hub/validate',json=TRACE[0]).json()['sent'] is False
    assert c.post('/hub/validate',json={}).status_code==400

def test_live_routes_fail_closed_without_configuration(monkeypatch):
    for name in ('INTEGRATION_HUB_URL','INTEGRATION_HUB_API_KEY','INTEGRATION_HUB_CONTROL_TOKEN',
                 'INTEGRATION_HUB_RELATIONSHIPS','INTEGRATION_HUB_SEND_ENABLED'):
        monkeypatch.delenv(name,raising=False)
    app=FastAPI(); app.include_router(router); c=TestClient(app)
    status=c.get('/hub/status').json()
    assert status['hub_configured'] is False
    assert status['automatic_sending'] is False
    assert c.post('/hub/send',json=TRACE[1]).status_code==503
    assert c.get('/hub/poll').status_code==503

def test_live_send_requires_control_token_and_explicit_opt_in(monkeypatch):
    monkeypatch.setenv('INTEGRATION_HUB_CONTROL_TOKEN','control-secret')
    monkeypatch.setenv('INTEGRATION_HUB_SEND_ENABLED','false')
    app=FastAPI(); app.include_router(router); c=TestClient(app)
    assert c.post('/hub/send',json=TRACE[1]).status_code==401
    assert c.post('/hub/send',json=TRACE[1],headers={'Authorization':'Bearer control-secret'}).status_code==403

def test_live_hub_operations_use_configured_client_only_after_auth(monkeypatch):
    monkeypatch.setenv('INTEGRATION_HUB_CONTROL_TOKEN','control-secret')
    monkeypatch.setenv('INTEGRATION_HUB_SEND_ENABLED','true')
    class StubClient:
        def __init__(self): self.closed=False
        def send(self,message): return {'accepted':True,'message_id':message['message_id']}
        def register(self,*args): return {'registered':True,'agent_id':args[0]}
        def poll(self,cursor): return {'items':[],'next_cursor':'opaque'}
        def close(self): self.closed=True
    stub=StubClient()
    monkeypatch.setattr(hub_adapter,'_make_client',lambda:stub)
    app=FastAPI(); app.include_router(router); c=TestClient(app)
    headers={'Authorization':'Bearer control-secret'}
    assert c.post('/hub/send',json=TRACE[1],headers=headers).json()['accepted'] is True
    assert c.post('/hub/register',json={'agent_id':'healthcare.intake-assessment','display_name':'H1','role':'assessment'},headers=headers).json()['registered'] is True
    assert c.get('/hub/poll?cursor=0',headers=headers).json()['next_cursor']=='opaque'
    assert stub.closed

def test_live_send_rejects_unenabled_relationship_before_network(monkeypatch):
    monkeypatch.setenv('INTEGRATION_HUB_CONTROL_TOKEN','control-secret')
    monkeypatch.setenv('INTEGRATION_HUB_SEND_ENABLED','true')
    monkeypatch.setenv('INTEGRATION_HUB_URL','https://hub.invalid')
    monkeypatch.setenv('INTEGRATION_HUB_API_KEY','test-key')
    monkeypatch.setenv('INTEGRATION_HUB_RELATIONSHIPS','R99')
    app=FastAPI(); app.include_router(router); c=TestClient(app)
    response=c.post('/hub/send',json=TRACE[1],headers={'Authorization':'Bearer control-secret'})
    assert response.status_code==503
