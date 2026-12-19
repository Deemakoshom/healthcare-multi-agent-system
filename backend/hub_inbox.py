"""Durable receiver for simulated Healthcare-directed Hub events."""
from __future__ import annotations

import hashlib
import json

from sqlalchemy import text

from backend.hub_adapter import CATALOG, validate_message


# Only contracts whose sender is another sector and recipient is a Healthcare
# agent are accepted here. A broader allowlist needs joint integration review.
INBOUND_EVENTS = {
    key
    for key, contract in CATALOG.items()
    if contract['kind'] == 'event'
    and contract['target_agent_id'].startswith('healthcare.')
    and not contract['source_agent_id'].startswith('healthcare.')
}


def receive_inbound_message(message: dict) -> dict:
    """Validate and persist one envelope, supporting safe exact replays.

    The Hub's documented webhook contract gets HTTP 200 only after the durable
    database transaction commits. The message remains ``received`` until a
    separately reviewed consumer processes it.
    """
    key = validate_message(message)
    if message.get('message_type') != 'event' or key not in INBOUND_EVENTS:
        raise ValueError('Only catalogued inbound Healthcare events are accepted')
    if message.get('target_module') != 'healthcare':
        raise ValueError('Message recipient must be healthcare')

    canonical = json.dumps(message, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    digest = hashlib.sha256(canonical.encode('utf-8')).hexdigest()
    from backend.database import engine

    with engine.begin() as connection:
        inserted = connection.execute(text("""
            INSERT INTO public.hub_inbox_messages (
                message_id, correlation_id, relationship_id, contract_key,
                source_module, source_agent_id, target_module, event_type,
                payload_hash, envelope, simulated
            ) VALUES (
                CAST(:message_id AS UUID), CAST(:correlation_id AS UUID), :relationship_id,
                :contract_key, :source_module, :source_agent_id, :target_module,
                :event_type, :payload_hash, CAST(:envelope AS JSONB), TRUE
            )
            ON CONFLICT (message_id) DO NOTHING
            RETURNING message_id
        """), {
            'message_id': message['message_id'],
            'correlation_id': message['correlation_id'],
            'relationship_id': message['relationship_id'],
            'contract_key': key,
            'source_module': message['source_module'],
            'source_agent_id': message['source_agent_id'],
            'target_module': message['target_module'],
            'event_type': message['event_type'],
            'payload_hash': digest,
            'envelope': canonical,
        }).scalar_one_or_none()

        if inserted is None:
            prior_hash = connection.execute(text("""
                SELECT payload_hash
                FROM public.hub_inbox_messages
                WHERE message_id = CAST(:message_id AS UUID)
            """), {'message_id': message['message_id']}).scalar_one_or_none()
            if prior_hash != digest:
                raise LookupError('Conflicting content for an existing message_id')
            duplicate = True
        else:
            duplicate = False

    return {
        'message_id': message['message_id'],
        'received': True,
        'duplicate': duplicate,
        'status': 'received',
        'simulated': True,
        'processed': False,
    }
