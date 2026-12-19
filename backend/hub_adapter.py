"""Task 1 Hub foundation. Synthetic only; no automatic sends or dispatch."""
import json
import os
import secrets
from pathlib import Path
from datetime import datetime
from uuid import UUID
import httpx
from jsonschema import Draft202012Validator, FormatChecker
from fastapi import APIRouter, Header, HTTPException

ROOT = Path(__file__).resolve().parents[1]
CATALOG = {x['key']: x for x in json.loads((ROOT / 'contracts/hub_catalog_v3.json').read_text(encoding='utf-8'))}
REASONS = {'INVALID_INPUT','NO_ROUTE','STALE_DATA','SERVICE_UNAVAILABLE','CONFLICT','APPROVAL_REQUIRED','REJECTED','TIMEOUT','INSUFFICIENT_CAPACITY'}
router = APIRouter(prefix='/hub', tags=['Hub foundation'])
webhook_router = APIRouter(tags=['Hub webhook'])


def require(condition, message):
    if not condition:
        raise ValueError(message)


def uuid4(value):
    try:
        return isinstance(value, str) and UUID(value).version == 4
    except (ValueError, TypeError, AttributeError):
        return False


def aware(value):
    try:
        return isinstance(value, str) and datetime.fromisoformat(value.replace('Z','+00:00')).utcoffset() is not None
    except (ValueError, TypeError):
        return False


def validate_message(m):
    """Check sector-pair event/task envelopes and catalog payloads, not runtime freshness."""
    required = {'schema_version','message_id','correlation_id','message_type','source_module','source_agent_id','target_module','relationship_id','timestamp','simulated','scenario_id','payload'}
    allowed = required | {'event_type','task_id','status','incident_id','location','priority'}
    require(isinstance(m, dict) and required <= m.keys() <= allowed, 'Missing or unknown envelope fields')
    require(m['schema_version']=='3.0' and m['simulated'] is True, 'Only simulated protocol v3.0')
    require(uuid4(m['message_id']) and uuid4(m['correlation_id']), 'Invalid message/correlation UUID4')
    require(aware(m['timestamp']), 'Timestamp must include timezone')
    require(isinstance(m['scenario_id'],str) and m['scenario_id'].startswith('SCN-'), 'Invalid demo scenario')
    require(isinstance(m['payload'],dict), 'Payload must be an object')
    kind=m['message_type']; p=m['payload']
    require(kind in ('event','task_request','task_ack','task_status'), 'Unsupported message type in this starter')
    key=m.get('event_type') if kind=='event' else p.get('task_type')
    require(isinstance(key,str) and key in CATALOG, 'Unknown contract')
    c=CATALOG[key]
    require(m['relationship_id']==c['rid'], 'Wrong relationship')
    require(c['kind']==('event' if kind=='event' else 'task'), 'Wrong contract kind')
    a,b=c['source_agent_id'],c['target_agent_id']
    if kind in ('task_ack','task_status'): a,b=b,a
    require(m['source_agent_id']==a and m['source_module']==a.split('.')[0] and m['target_module']==b.split('.')[0], 'Wrong source or target')
    if 'priority' in m: require(m['priority'] in ('P1','P2','P3','P4'), 'Invalid priority')
    if 'location' in m:
        loc=m['location']; require(isinstance(loc,dict) and set(loc)=={'lat','lon'} and all(type(loc[x]) in (int,float) for x in loc) and -90<=loc['lat']<=90 and -180<=loc['lon']<=180,'Invalid location')
    if key=='emergency.incident.verified': require('incident_id' in m and 'location' in m,'Incident/location required')
    if kind=='event':
        require('task_id' not in m and 'status' not in m,'Event cannot contain task fields'); suffix='event'
    else:
        require('event_type' not in m and uuid4(m.get('task_id')),'Task ID required; omit event_type')
        if kind=='task_request':
            require('status' not in m,'Request cannot contain status'); suffix='request'
        else:
            status=m.get('status'); require(status in (('accepted','rejected') if kind=='task_ack' else ('in_progress','waiting','completed','failed','cancelled')), 'Invalid task status')
            suffix='completed' if status=='completed' else None
            if status in ('rejected','failed','cancelled'): require(isinstance(p.get('reason_code'),str) and p['reason_code'] in REASONS,'Failure reason required')
    if suffix:
        schema=json.loads((ROOT/'contracts/hub_payloads'/f'{key}.{suffix}.schema.json').read_text(encoding='utf-8'))
        errors=list(Draft202012Validator(schema,format_checker=FormatChecker()).iter_errors(p))
        require(not errors,'Payload validation failed: '+(errors[0].message if errors else ''))
    return key


class ReplayLedger:
    """In-memory replay only. Not a durable delivery queue."""
    def __init__(self): self.messages={}; self.tasks={}
    def accept(self,m):
        key=validate_message(m); mid=m['message_id']; kind=m['message_type']
        serialized=json.dumps(m,sort_keys=True,separators=(',',':'))
        if mid in self.messages:
            require(self.messages[mid]==serialized,'Conflicting message ID'); return 'duplicate'
        if kind!='event':
            tid=m['task_id']; identity=(key,m['correlation_id'],m.get('incident_id'),m['relationship_id'])
            if kind=='task_request':
                require(tid not in self.tasks,'Task ID already used'); self.tasks[tid]=(identity,'requested')
            else:
                require(tid in self.tasks,'Response without request'); prev,state=self.tasks[tid]; require(prev==identity,'Task identity mismatch')
                if kind=='task_ack': require(state=='requested','Unexpected ACK')
                else: require(state in ('accepted','in_progress','waiting'),'Task status without accepted ACK or after terminal state')
                self.tasks[tid]=(identity,m['status'])
        self.messages[mid]=serialized
        return 'accepted'


class HubClient:
    """Explicit transport methods. Caller owns durable dedup, retries and cursor commits."""
    def __init__(self,base_url,api_key,enabled_relationships,transport=None):
        u=httpx.URL(base_url)
        require(u.scheme=='https' or (u.scheme=='http' and u.host in ('localhost','127.0.0.1','::1')), 'HTTPS required except local tests')
        require(bool(api_key),'Hub API key required')
        self.enabled=set(enabled_relationships)
        self.http=httpx.Client(base_url=base_url.rstrip('/')+'/',headers={'X-API-Key':api_key},timeout=10,transport=transport)
    def close(self): self.http.close()
    def register(self,agent_id,display_name,role):
        require(agent_id in {a for c in CATALOG.values() for a in (c['source_agent_id'],c['target_agent_id']) if a.startswith('healthcare.')} | {'healthcare.hospital-recommendation'},'Unknown Healthcare agent')
        r=self.http.post('v1/agents',json={'agent_id':agent_id,'module_id':'healthcare','display_name':display_name,'role':role}); r.raise_for_status(); require(r.status_code==200,'Unexpected registration status'); return r.json()
    def send(self,message):
        validate_message(message); require(message['source_module']=='healthcare','Cannot send as another sector'); require(message['relationship_id'] in self.enabled,'Relationship not enabled')
        r=self.http.post('v1/events',json=message); r.raise_for_status(); require(r.status_code==202,'Expected HTTP 202'); result=r.json(); require(result.get('message_id')==message['message_id'] and result.get('accepted') is True,'Unexpected acceptance response'); return result
    def poll(self,cursor='0'):
        r=self.http.get('v1/events',params={'since':cursor}); r.raise_for_status(); require(r.status_code==200,'Unexpected poll status'); result=r.json(); require(isinstance(result.get('items'),list) and isinstance(result.get('next_cursor'),str),'Invalid poll response')
        for m in result['items']:
            validate_message(m); require(m['target_module']=='healthcare' and m['relationship_id'] in self.enabled,'Unexpected recipient or relationship')
        return result # caller persists next_cursor only after durable processing


@router.get('/status')
def status():
    base_url = os.getenv('INTEGRATION_HUB_URL', '').strip()
    api_key = os.getenv('INTEGRATION_HUB_API_KEY', '').strip()
    control_token = os.getenv('INTEGRATION_HUB_CONTROL_TOKEN', '').strip()
    send_enabled = os.getenv('INTEGRATION_HUB_SEND_ENABLED', 'false').strip().lower() == 'true'
    relationships = sorted(filter(None, (x.strip() for x in os.getenv('INTEGRATION_HUB_RELATIONSHIPS', '').split(','))))
    inbound_token = os.getenv('INTEGRATION_HUB_INBOUND_TOKEN', '').strip()
    process_token = os.getenv('INTEGRATION_HUB_PROCESS_TOKEN', '').strip()
    configured = bool(base_url and api_key and control_token and relationships)
    return {
        'mode': 'configured' if configured else 'mock',
        'simulated': not configured or not send_enabled,
        'hub_configured': configured,
        'hub_connected': False,  # no network probe is performed by this endpoint
        'connection_state': 'not_probed',
        'contracts': len(CATALOG),
        'enabled_relationships': relationships,
        'live_sending_enabled': send_enabled,
        'automatic_sending': False,
        'inbound_webhook_enabled': len(inbound_token) >= 32,
        'inbound_webhook_path': '/v1/webhook',
        'inbound_processing': 'manual_operator_action',
        'automatic_inbound_processing': False,
        'inbox_processing_enabled': len(process_token) >= 32,
        'inbox_processing_path': '/hub/inbox/{message_id}/process',
    }


def _require_control(authorization):
    expected = os.getenv('INTEGRATION_HUB_CONTROL_TOKEN', '').strip()
    if not expected:
        raise HTTPException(503, detail='Hub control token is not configured')
    supplied = authorization or ''
    if not secrets.compare_digest(supplied, f'Bearer {expected}'):
        raise HTTPException(401, detail='Invalid Hub control token')


def _require_live_send():
    if os.getenv('INTEGRATION_HUB_SEND_ENABLED', 'false').strip().lower() != 'true':
        raise HTTPException(403, detail='Live Hub operations are disabled')


def _make_client():
    base_url = os.getenv('INTEGRATION_HUB_URL', '').strip()
    api_key = os.getenv('INTEGRATION_HUB_API_KEY', '').strip()
    relationships = set(filter(None, (x.strip() for x in os.getenv('INTEGRATION_HUB_RELATIONSHIPS', '').split(','))))
    if not base_url or not api_key or not relationships:
        raise HTTPException(503, detail='Hub URL, API key and enabled relationships are required')
    healthcare_relationships = {
        contract['rid'] for contract in CATALOG.values()
        if contract['source_agent_id'].startswith('healthcare.')
        or contract['target_agent_id'].startswith('healthcare.')
    }
    if not relationships <= healthcare_relationships:
        raise HTTPException(503, detail='Enabled relationships include a non-Healthcare R-ID')
    try:
        return HubClient(base_url, api_key, relationships)
    except (ValueError, TypeError, httpx.InvalidURL) as exc:
        raise HTTPException(503, detail=f'Invalid Hub configuration: {exc}') from exc


@webhook_router.post('/v1/webhook')
def receive_hub_webhook(message: dict, x_hub_delivery_key: str | None = Header(default=None)):
    """Durably accept an authenticated, synthetic v3 Hub event for Healthcare.

    Acceptance only records the envelope. It does not run an agent, reserve a
    resource, or trigger dispatch.
    """
    expected = os.getenv('INTEGRATION_HUB_INBOUND_TOKEN', '').strip()
    if len(expected) < 32:
        raise HTTPException(503, detail='Hub inbound delivery key is not configured')
    if not x_hub_delivery_key or not secrets.compare_digest(x_hub_delivery_key, expected):
        raise HTTPException(401, detail='Invalid Hub inbound delivery key')
    try:
        from backend.hub_inbox import receive_inbound_message
        return receive_inbound_message(message)
    except ValueError as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except Exception as exc:
        # Keep database/driver details out of the public response.
        from sqlalchemy.exc import SQLAlchemyError
        if isinstance(exc, SQLAlchemyError):
            raise HTTPException(503, detail='Hub inbox database is unavailable') from exc
        raise


@router.post('/register')
def register_agent(data: dict, authorization: str | None = Header(default=None)):
    _require_control(authorization)
    _require_live_send()
    if not isinstance(data, dict) or not all(
        isinstance(data.get(key), str) and data[key].strip()
        for key in ('agent_id', 'display_name', 'role')
    ):
        raise HTTPException(400, detail='agent_id, display_name and role are required')
    client = _make_client()
    try:
        return client.register(data.get('agent_id'), data.get('display_name'), data.get('role'))
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, detail='Hub registration request failed') from exc
    finally:
        client.close()


@router.post('/send')
def send_message(message: dict, authorization: str | None = Header(default=None)):
    _require_control(authorization)
    _require_live_send()
    client = _make_client()
    try:
        return client.send(message)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, detail='Hub send request failed') from exc
    finally:
        client.close()


@router.post('/inbox/{message_id}/process')
def process_inbox_message(message_id: str, authorization: str | None = Header(default=None)):
    """Explicitly run a stored synthetic emergency event through local H1-H5."""
    expected = os.getenv('INTEGRATION_HUB_PROCESS_TOKEN', '').strip()
    if len(expected) < 32:
        raise HTTPException(503, detail='Inbox processing token is not configured')
    if not authorization or not secrets.compare_digest(authorization, f'Bearer {expected}'):
        raise HTTPException(401, detail='Invalid inbox processing token')
    try:
        from backend.hub_processor import process_emergency_message
        return process_emergency_message(message_id)
    except LookupError as exc:
        raise HTTPException(404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except Exception as exc:
        from sqlalchemy.exc import SQLAlchemyError
        if isinstance(exc, SQLAlchemyError):
            raise HTTPException(503, detail='Inbox processing database is unavailable') from exc
        raise


@router.post('/inbox/{message_id}/approve')
def approve_inbox_preparation(message_id: str, authorization: str | None = Header(default=None)):
    """Record a human approval for a pending synthetic H5 preparation only."""
    expected = os.getenv('INTEGRATION_HUB_PROCESS_TOKEN', '').strip()
    if len(expected) < 32:
        raise HTTPException(503, detail='Inbox processing token is not configured')
    if not authorization or not secrets.compare_digest(authorization, f'Bearer {expected}'):
        raise HTTPException(401, detail='Invalid inbox processing token')
    try:
        from backend.hub_processor import approve_emergency_preparation
        return approve_emergency_preparation(message_id)
    except LookupError as exc:
        raise HTTPException(409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, detail=str(exc)) from exc
    except Exception as exc:
        from sqlalchemy.exc import SQLAlchemyError
        if isinstance(exc, SQLAlchemyError):
            raise HTTPException(503, detail='Hub inbox database is unavailable') from exc
        raise


@router.get('/poll')
def poll_messages(cursor: str = '0', authorization: str | None = Header(default=None)):
    _require_control(authorization)
    client = _make_client()
    try:
        return client.poll(cursor)
    except (ValueError, KeyError, TypeError) as exc:
        raise HTTPException(400, detail=str(exc)) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(502, detail='Hub poll request failed') from exc
    finally:
        client.close()


@router.post('/validate')
def validate(message:dict):
    try: return {'valid':True,'contract':validate_message(message),'simulated':True,'sent':False}
    except ValueError as e: raise HTTPException(400,detail=str(e)) from e


@router.post('/replay')
def replay():
    ledger=ReplayLedger(); trace=json.loads((ROOT/'mock_integrations/phase1_expected_trace.json').read_text(encoding='utf-8'))
    try:
        for m in trace: ledger.accept(m)
    except ValueError as e: raise HTTPException(422,detail=str(e)) from e
    return {'mode':'fixture_replay','simulated':True,'sent_to_hub':False,'messages':len(ledger.messages),'tasks':[{ 'task_id':k,'contract':v[0][0],'fixture_status':v[1]} for k,v in ledger.tasks.items()]}
