from types import SimpleNamespace
from lifesync_ops.voice_outcome import build_voice_outcome

def test_voice_followup_uses_real_committed_store_state():
    event=SimpleNamespace(kind='cold_chain',equipment_id='CHILL-01')
    applied={'event_id':'E1','run_id':'R1','plan_version':3,'auto_executed':['a1','a2'],
       'state':{'operations':{'metrics':{'held_units':200,'orders_need_review':9},
                             'recent_effects':[{'action_id':'a1','changes':['Digital hold requested']}]},
                'proposals':[{'status':'proposed','kind':'call','title':'Contact technician'}]}}
    out=build_voice_outcome(event,applied)
    assert '200 units' in out['headline']
    assert '9 orders' in out['headline']
    assert 'Contact technician' in out['pending']
    assert out['auto_executed']==2
    assert out['synthetic'] is True

def test_voice_does_not_claim_auto_actions_when_none_confirmed():
    e=SimpleNamespace(kind='staff_absence',equipment_id=None)
    out=build_voice_outcome(e,{'event_id':'E','run_id':'R','auto_executed':[],
      'state':{'operations':{'metrics':{}},'proposals':[]}})
    assert 'No internal actions confirmed' in out['headline']
