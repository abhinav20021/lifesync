"""Receiving event exercises cross-domain coordination without external calls."""
from fastapi.testclient import TestClient
from lifesync_ops.config import Config
from lifesync_ops.main import make_app
from lifesync_ops.engine import EventInput
from lifesync_ops.voice import tools

SUPERVISOR="test-supervisor-token-with-strong-length"

def app_client(tmp_path):
    return TestClient(make_app(Config(
        db_path=str(tmp_path/"receiving.db"),
        supervisor_token=SUPERVISOR,
        gemini_key="",
        external=False,
    )))

def report(client, **overrides):
    payload={
        "kind":"receiving_shortage", "sku":"MILK-1L",
        "supplier_id":"DAIRY-07", "expected_quantity":100,
        "received_quantity":70, "source":"demo"
    } | overrides
    return client.post("/api/agents/intake",json=payload)

def test_receiving_one_event_updates_four_store_primitives(tmp_path):
    with app_client(tmp_path) as client:
        response=report(client)
        assert response.status_code==200,response.text
        result=response.json()
        state=client.get("/api/state").json()
        ledger=state["operations"]
        assert len(ledger["receiving"])==1
        entry=ledger["receiving"][0]
        assert entry["shortfall"]==30
        assert entry["expected"]==100 and entry["counted"]==70
        assert entry["status"]=="reported_pending_recount"
        assert ledger["metrics"]["receiving_short_units"]==30
        assert ledger["inventory"]["MILK-1L"]["on_hand"]==140  # unverified receipt is not accepted stock
        assert any(t["category"]=="receiving" for t in ledger["tasks"])
        assert any(t["category"]=="orders" for t in ledger["tasks"])
        assert any(t["category"]=="replenishment" for t in ledger["tasks"])
        assert any(o["sku"]=="MILK-1L" and o["attention"] for o in ledger["orders"])
        assert any(n["delivery"]=="internal_draft_only" for n in ledger["notifications"])
        assert len(result["auto_executed"])==4
        pending=[a for a in state["proposals"] if a["kind"]=="receipt_supervisor_ack"]
        assert len(pending)==1 and pending[0]["status"]=="proposed"
        assert client.post("/api/actions/"+pending[0]["id"]+"/approve",json={}).status_code==403

def test_receiving_approval_updates_receipt_not_product_stock(tmp_path):
    with app_client(tmp_path) as client:
        assert report(client).status_code==200
        before=client.get("/api/state").json()
        approval=next(a for a in before["proposals"] if a["kind"]=="receipt_supervisor_ack")
        response=client.post("/api/actions/"+approval["id"]+"/approve",json={},
            headers={"X-Supervisor-Token":SUPERVISOR})
        assert response.status_code==200,response.text
        after=client.get("/api/state").json()
        assert after["operations"]["receiving"][0]["status"]=="supervisor_acknowledged_pending_verification"
        assert after["operations"]["inventory"]["MILK-1L"]["on_hand"]==140
        assert not any(a["status"]=="proposed" and a["kind"]=="receipt_supervisor_ack" for a in after["proposals"])
        assert client.post("/api/actions/"+approval["id"]+"/approve",json={},
            headers={"X-Supervisor-Token":SUPERVISOR}).status_code==409

def test_coordination_trace_is_grounded_in_written_effects(tmp_path):
    with app_client(tmp_path) as client:
        result=report(client).json()
        run_id=result["run_id"]
        trace=client.get("/api/agents/trace",params={"run_id":run_id,"limit":250}).json()["events"]
        cascade=[e for e in trace if e["agent"]=="Coordination"]
        assert cascade[0]["phase"]=="overview"
        applied=[e for e in cascade if e["phase"]=="applied"]
        assert len(applied)==4
        assert all(e["payload"]["changes"] for e in applied)
        expected_depts={"Receiving","Inventory","Fulfilment","Replenishment","Supervisor"}
        assert expected_depts.issubset({e["payload"]["department"] for e in cascade if e["phase"]=="queued"})
        assert len([e for e in cascade if e["phase"]=="approval_required"])==1
        effects=result["state"]["operations"]["recent_effects"]
        for row in applied:
            assert any(effect["action_id"]==row["payload"]["action_id"] for effect in effects)

def test_shortfall_rejected_without_valid_count_or_supplier(tmp_path):
    with app_client(tmp_path) as client:
        for bad in (
            {"expected_quantity":100,"received_quantity":100},
            {"expected_quantity":100,"received_quantity":101},
            {"expected_quantity":100,"received_quantity":-1},
            {"supplier_id":"HALLUCINATED-SUPPLIER"},
            {"sku":"UNKNOWN-SKU"},
            {"expected_quantity":None},
        ):
            assert report(client,**bad).status_code==422,bad
        assert not client.get("/api/state").json()["active_events"]

def test_followup_changes_the_same_shared_plan(tmp_path):
    with app_client(tmp_path) as client:
        first=report(client).json()
        demand=client.post("/api/agents/intake",json={
            "kind":"demand_spike","affected_orders":40,"source":"demo"}).json()
        assert "combined:receiving+demand" in demand["diff"]["added"]
        absent=client.post("/api/agents/intake",json={
            "kind":"staff_absence","role":"picker","source":"demo"}).json()
        assert "combined:receiving+staff" in absent["diff"]["added"]
        assert "COMPOUND STORE EVENT" in absent["state"]["risk_summary"]
        assert absent["state"]["operations"]["receiving"][0]["shortfall"]==30

def test_gemini_voice_tool_supports_receiving_counts():
    declaration=tools()[0]["function_declarations"][0]["parameters"]
    assert "receiving_shortage" in declaration["properties"]["kind"]["enum"]
    assert "expected_quantity" in declaration["properties"]
    assert "received_quantity" in declaration["properties"]

def test_report_surface_uses_trace_not_hardcoded_success(tmp_path):
    with app_client(tmp_path) as client:
        html=client.get("/").text
        js=client.get("/static/command-center.js").text
        assert 'id="coordination-panel"' in html
        assert 'id="coordination-steps"' in html
        assert 'data-evidence="receiving"' in html
        assert "function renderCoordination(" in js
        assert "evt.agent==='Coordination'" in js
        assert "function loadRunTrace(" in js
        assert 'Receiving' in js


def test_coordination_steps_open_correct_department_records(tmp_path):
    with app_client(tmp_path) as client:
        js=client.get("/static/command-center.js").text
        css=client.get("/static/command-center.css").text
        assert "data-coordination-inspect" in js
        assert "Receiving:'receiving'" in js
        assert "Fulfilment:'orders'" in js
        assert "Replenishment:'work'" in js
        assert "btn.dataset.coordinationInspect==='Supervisor'" in js
        assert "#view-report #coordination-panel" in css


def test_receiving_specialists_use_receipt_context_not_unrelated_chiller_alarm(tmp_path):
    with app_client(tmp_path) as client:
        result=report(client).json()
        findings={f["agent"]:f for f in result["findings"]}
        assert "reported inbound units" in findings["Cold Chain & Inventory"]["summary"]
        assert "supplier follow-up" in findings["Supplier & Replenishment"]["summary"]
        assert not any("unheld CHILL-01 units" in f["summary"] for f in result["findings"])


def test_voice_transport_is_continuous_and_keeps_pre_connection_speech(tmp_path):
    with app_client(tmp_path) as client:
        js=client.get("/static/command-center.js").text
        html=client.get("/").text
        assert "voicePreroll.push(e.data)" in js
        assert "for(const packet of voicePreroll)" in js
        assert "ws.send(e.data);voiceTransmitted++" in js
        assert "recentlyActive||lastVoiceLevel" not in js
        assert "voicePreroll.length>30" in js
        assert '<details class="panel voice-health-panel" id="voice-health-panel">' in html
        assert '<details class="panel voice-health-panel id="voice-health-panel">' not in html


def test_cross_team_progress_is_one_by_one_with_department_icons(tmp_path):
    with app_client(tmp_path) as client:
        js=client.get("/static/command-center.js").text
        html=client.get("/").text
        css=client.get("/static/command-center.css").text
        assert "function presentNextCoordinationEvent()" in js
        assert "coordinationPendingEvents.shift()" in js
        assert "setTimeout(presentNextCoordinationEvent,220)" in js
        assert "coordinationShownEvents.push(next)" in js
        assert "const entries=coordinationShownEvents" in js
        assert "StorePulse is checking next actions" in js
        assert "departmentIcon(step.department)" in js
        assert "Receiving:" in js and "Inventory:" in js and "Fulfilment:" in js and "Replenishment:" in js
        assert "function showCoordinationChecking(" in js
        assert "data-status=" in js and "data-coordination-inspect=" in js
        assert ".coord-step-index svg" in css
        assert 'id="coordination-panel"' in html
        assert 'aria-live="polite"' in html
