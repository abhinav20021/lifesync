"""Staging auth regression tests: external dashboard is not accidentally public."""
import pytest
from fastapi.testclient import TestClient
from lifesync_ops.config import Config
from lifesync_ops.main import make_app

APP_PASS = 'high-entropy-password-12345'
SESSION_SECRET = 'x' * 64
SUPERVISOR = 'different-supervisor-token-super-long'


def setup(tmp_path):
    return Config(db_path=str(tmp_path/'ops.db'), supervisor_token=SUPERVISOR,
                  public_deployment=True, app_password=APP_PASS,
                  session_secret=SESSION_SECRET, external=False)


def test_public_mode_fails_closed_without_auth(tmp_path):
    with pytest.raises(RuntimeError, match='APP_ACCESS_PASSWORD'):
        make_app(Config(db_path=str(tmp_path/'ops.db'), public_deployment=True))


def test_login_required_for_sensitive_endpoints(tmp_path):
    with TestClient(make_app(setup(tmp_path))) as client:
        assert client.get('/healthz').status_code == 200
        assert client.get('/', follow_redirects=False).status_code == 303
        assert client.get('/api/state').status_code == 401
        assert client.post('/api/events', json={'kind':'cold_chain','equipment_id':'CHILL-01'}).status_code == 401
        assert client.get('/static/pcm-worklet.js').status_code == 401
        assert client.post('/login', data={'password':'wrong'}, follow_redirects=False).status_code == 403
        response = client.post('/login', data={'password':APP_PASS}, follow_redirects=False)
        assert response.status_code == 303
        assert 'httponly' in response.headers['set-cookie'].lower()
        assert 'secure' in response.headers['set-cookie'].lower()
        # TestClient default scheme is HTTP; secure cookies intentionally don't transmit over HTTP.
        client.cookies.set('lifesync_ops_session', response.cookies['lifesync_ops_session'])
        auth_client = TestClient(make_app(setup(tmp_path)), base_url='https://testserver')
        with auth_client:
            auth_client.cookies.set('lifesync_ops_session', response.cookies['lifesync_ops_session'])
            assert auth_client.get('/api/state').status_code == 200
            assert auth_client.get('/').status_code == 200
            assert auth_client.post('/api/events', json={'kind':'cold_chain','equipment_id':'CHILL-01','source':'demo'}).status_code == 200


def test_websocket_auth_denied_without_session(tmp_path):
    with TestClient(make_app(setup(tmp_path))) as client:
        from starlette.websockets import WebSocketDisconnect
        with pytest.raises(WebSocketDisconnect):
            with client.websocket_connect('/ws/live'):
                pass
