"""Verify the actual module health endpoint with a local test engine."""
from datetime import datetime
import importlib.util
from pathlib import Path
import sys
from types import ModuleType

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError


@pytest.fixture
def health_module(monkeypatch):
    engine = create_engine('sqlite:///:memory:')
    database = ModuleType('backend.database')
    database.engine = engine
    monkeypatch.setitem(sys.modules, 'backend.database', database)
    path = Path(__file__).resolve().parents[1] / 'backend/main.py'
    spec = importlib.util.spec_from_file_location('_health_contract_test_main', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        yield module
    finally:
        engine.dispose()


def test_health_success_contract(health_module):
    response = TestClient(health_module.app).get('/health')
    assert response.status_code == 200
    body = response.json()
    assert body['status'] == 'ok' and body['version'] == '3.0'
    assert datetime.fromisoformat(body['time']).utcoffset() is not None
    assert body['api'] == 'running' and body['database'] == 'connected'


def test_health_unavailable_contract(health_module, monkeypatch):
    def fail():
        raise OperationalError('SELECT 1', {}, RuntimeError('simulated failure'))
    monkeypatch.setattr(health_module.engine, 'connect', fail)
    response = TestClient(health_module.app).get('/health')
    assert response.status_code == 503
    assert response.json() == {'error': {'code': 'SERVICE_UNAVAILABLE',
                                         'message': 'Database connection failed',
                                         'details': {}}}
