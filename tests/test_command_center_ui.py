"""Feature-preview UI contract, distinct from the original main-branch simulator."""
from fastapi.testclient import TestClient
from lifesync_ops.config import Config
from lifesync_ops.main import make_app


def test_command_center_only_feature_workspace(tmp_path):
    app = make_app(Config(db_path=str(tmp_path/'new_ui.db')))
    with TestClient(app) as client:
        response = client.get('/')
        assert response.status_code == 200
        page = response.text
        assert 'Incident command' in page
        assert 'Six' not in page or 'specialist' in page.lower() # no fixed demo claim
        assert 'run-cascade' in page
        assert 'agent-grid' in page
        assert 'decision-list' in page
        assert 'plan-diff' in page
        assert 'evidence-content' in page
        assert 'What changed on the floor?' not in page
        assert 'scenario-list' not in page
        assert 'KONDAPUR-01' in page
        assert 'SIMULATION · NO EXTERNAL WRITES' in page
        for path in ('/static/command-center.css','/static/command-center.js','/static/login.html','/static/login.css'):
            asset = client.get(path)
            assert asset.status_code == 200, path
            assert asset.content


def test_new_interface_backend_action_still_changes_store(tmp_path):
    with TestClient(make_app(Config(db_path=str(tmp_path/'effects.db')))) as client:
        response=client.post('/api/agents/intake',json={'kind':'cold_chain','equipment_id':'CHILL-01','temperature_c':12,'source':'demo'})
        assert response.status_code==200
        snapshot=client.get('/api/state').json()
        assert snapshot['operations']['metrics']['held_units']==200
        assert snapshot['operations']['metrics']['orders_need_review']>0


def test_private_preview_login_css_remains_public(tmp_path):
    cfg = Config(db_path=str(tmp_path/'private.db'), public_deployment=True,
                 app_password='a' * 24, session_secret='b' * 40,
                 supervisor_token='c' * 32)
    with TestClient(make_app(cfg)) as client:
        page = client.get('/login')
        assert page.status_code == 200
        assert 'From one report to a coordinated response' in page.text
        assert client.get('/static/login.css').status_code == 200
        assert client.get('/static/command-center.js').status_code == 401
