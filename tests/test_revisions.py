# tests/test_revisions.py
# Unit & smoke tests for HECF security hardening, RAPL wrap-around,
# Dashboard Auth/RBAC/MFA, PREEMPTIVE_SCALEUP arbitration, async MicroFreezer,
# and Stage C analysis/stress tools.

import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from framework.dashboard_auth import DashboardAuthManager, generate_totp, verify_totp
from framework.energy import compute_rapl_delta_uj, compute_energy_per_request_mj
from framework.hardware_sensor import PowerSensor
from framework.main import decide_full_hecf_action
from framework.security.micro_freezer import MicroFreezer
from scripts.analyze_24runs import (
    compute_rapl_delta_uj as analyze_rapl_delta,
    compute_e_req_mj,
    cohens_d_paired,
    holm_adjust,
    generate_rcbd_notebook,
)
from scripts.test_accept_queue_freeze import run_accept_queue_stress


# =====================================================================
# 1. CIS Docker Compose Security Hardening Verification
# =====================================================================

def test_docker_compose_no_privileged_and_localhost_dashboard():
    compose_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "docker-compose.yml")
    with open(compose_path, "r", encoding="utf-8") as f:
        text = f.read()
    assert "privileged: true" not in text, "CIS Docker v1.8.0: --privileged must be removed"
    assert "no-new-privileges:true" in text
    assert "cap_drop:" in text and "ALL" in text
    assert "DAC_OVERRIDE" in text and "SYS_RESOURCE" in text
    assert "/sys/fs/cgroup:/sys/fs/cgroup:rw" in text
    assert "/sys/class/powercap:/sys/class/powercap:ro" in text
    assert "127.0.0.1}:8092:8092" in text


# =====================================================================
# 2. Dashboard Auth, RBAC (viewer vs admin), TOTP MFA & Audit Logs
# =====================================================================

def test_totp_generation_and_verification():
    secret = "JBSWY3DPEHPK3PXP"
    now = 1700000000.0
    code = generate_totp(secret, for_time=now)
    assert len(code) == 6 and code.isdigit()
    assert verify_totp(secret, code, for_time=now) is True
    assert verify_totp(secret, "000000" if code != "000000" else "999999", for_time=now) is False


def test_dashboard_auth_rbac_mfa_and_audit(tmp_path, monkeypatch):
    import dashboard

    audit_file = tmp_path / "audit.log"
    targets_file = tmp_path / "targets.json"
    status_file = tmp_path / "framework_status.json"
    targets_file.write_text("[]", encoding="utf-8")
    status_file.write_text('{"active": true}', encoding="utf-8")

    monkeypatch.setattr(dashboard, "TARGETS_PATH", str(targets_file))
    monkeypatch.setattr(dashboard, "STATUS_PATH", str(status_file))
    monkeypatch.setattr(dashboard, "auth_manager", DashboardAuthManager(audit_log_path=str(audit_file)))

    client = dashboard.app.test_client()

    # 1. Read-only telemetry endpoint is accessible by default
    r_ro = client.get("/api/status")
    assert r_ro.status_code == 200

    # 2. Unauthenticated mutation rejected with 401
    r_unauth = client.post("/api/targets", json={"action": "add", "container": "bench-json"})
    assert r_unauth.status_code == 401

    # 3. Viewer role rejected with 403 on mutation
    r_vlogin = client.post("/api/auth/login", json={"username": "viewer", "password": "hecf-viewer-change-me"})
    assert r_vlogin.status_code == 200
    v_token = r_vlogin.get_json()["token"]
    r_vmut = client.post(
        "/api/targets",
        json={"action": "add", "container": "bench-json"},
        headers={"Authorization": f"Bearer {v_token}"},
    )
    assert r_vmut.status_code == 403

    # 4. Admin without MFA rejected with 403 on mutation
    r_alogin = client.post("/api/auth/login", json={"username": "admin", "password": "hecf-admin-change-me"})
    assert r_alogin.status_code == 200
    a_token_no_mfa = r_alogin.get_json()["token"]
    assert r_alogin.get_json()["mfa_required"] is True
    r_nomfa = client.post(
        "/api/targets",
        json={"action": "add", "container": "bench-json"},
        headers={"Authorization": f"Bearer {a_token_no_mfa}"},
    )
    assert r_nomfa.status_code == 403

    # 5. Admin verifies TOTP MFA -> mutation succeeds and writes audit log
    totp = generate_totp("JBSWY3DPEHPK3PXP")
    r_mfa = client.post(
        "/api/auth/mfa/verify",
        json={"totp_code": totp},
        headers={"Authorization": f"Bearer {a_token_no_mfa}"},
    )
    assert r_mfa.status_code == 200
    a_token_mfa = r_mfa.get_json()["token"]

    r_ok = client.post(
        "/api/targets",
        json={"action": "add", "container": "bench-json"},
        headers={"Authorization": f"Bearer {a_token_mfa}"},
    )
    assert r_ok.status_code == 200
    assert "bench-json" in r_ok.get_json()["managed"]

    # 6. Admin can update mode via /api/mode and read audit trail
    r_mode = client.post(
        "/api/mode",
        json={"mode": "full_hecf"},
        headers={"Authorization": f"Bearer {a_token_mfa}"},
    )
    assert r_mode.status_code == 200

    r_audit = client.get("/api/audit-logs", headers={"Authorization": f"Bearer {a_token_mfa}"})
    assert r_audit.status_code == 200
    logs = r_audit.get_json()["logs"]
    actions = [entry["action"] for entry in logs]
    assert "targets_add" in actions
    assert "set_mode" in actions


# =====================================================================
# 3. RAPL Wrap-Around, E_req_mJ & Notebook Generation Tests
# =====================================================================

def test_rapl_wraparound_delta_calculation():
    # Real wrap-around case from Haswell 65.536 GJ counter
    max_rng = 65_536_000_000
    start_uj = 64_273_421_528
    end_uj = 4_814_650_502
    expected = (max_rng - start_uj) + end_uj
    assert compute_rapl_delta_uj(start_uj, end_uj, max_rng) == expected
    assert analyze_rapl_delta(start_uj, end_uj, max_rng) == expected
    # Non-wrap case
    assert compute_rapl_delta_uj(1_000_000, 3_500_000, max_rng) == 2_500_000


def test_hardware_sensor_rapl_wraparound_mock_sysfs(tmp_path):
    rapl_dir = tmp_path / "intel-rapl:0"
    rapl_dir.mkdir()
    energy_file = rapl_dir / "energy_uj"
    max_file = rapl_dir / "max_energy_range_uj"
    max_file.write_text("100000000\n", encoding="utf-8")  # 100 J max
    energy_file.write_text("95000000\n", encoding="utf-8")   # 95 J start

    sensor = PowerSensor.__new__(PowerSensor)
    sensor.sensor_path = str(energy_file)
    sensor.last_joules = None
    sensor.last_time = None
    sensor.available = True

    assert sensor._read_joules() == 0.0  # baseline
    sensor.last_time -= 2.0  # simulate 2 seconds elapsed
    energy_file.write_text("5000000\n", encoding="utf-8")    # wrapped to 5 J -> delta = 10 J
    watts = sensor.get_power_watts()
    assert 4.5 <= watts <= 5.5, f"Expected ~5.0W across wrap-around, got {watts}"


def test_e_req_mj_and_notebook_pdf_ready(tmp_path):
    # 0.00014 kWh = 504 J; at 350 rps * 240s = 84,000 reqs -> 504 / 84000 = 0.006 J = 6.0 mJ/req
    e_mj = compute_energy_per_request_mj(0.00014, 350.0, 240.0)
    assert abs(e_mj - 6.0) < 1e-4
    assert abs(compute_e_req_mj(0.00014, 350.0, 240.0) - 6.0) < 1e-4

    # Verify paired Cohen's d_z and Holm-Bonferroni
    d_z = cohens_d_paired([10.0, 11.0, 12.0], [12.0, 13.5, 14.0])
    assert d_z < 0
    adj = holm_adjust([0.03125, 0.03125, 1.0])
    assert adj[0] == 0.09375 and adj[2] == 1.0

    # Verify generated notebook combines phase1..phase4 and uses .to_markdown() (no Styler)
    nb_path = generate_rcbd_notebook(str(tmp_path))
    nb_text = open(nb_path, "r", encoding="utf-8").read()
    assert "phase4_overload_server_metrics.csv" in nb_text
    assert "to_markdown" in nb_text
    assert ".style" not in nb_text
    assert "e_req_mj" in nb_text


# =====================================================================
# 4. PREEMPTIVE_SCALEUP Priority, Rising-Edge & Cooldown Arbitration
# =====================================================================

def test_preemptive_scaleup_rising_edge_and_max_2_cycles():
    state = {}
    # 1. Guardrail always overrides even on rising-edge spike
    act, _, _, _ = decide_full_hecf_action("c1", True, tier_int=1, spike_ratio=2.5, ema_derivative=2.0, preemptive_state=state)
    assert act == "GUARDRAIL"

    # 2. Flat derivative (0.0 <= 0.5) must NOT trigger PREEMPTIVE_SCALEUP -> hands to Tier 1 (AGGRESSIVE)
    act, _, _, _ = decide_full_hecf_action("c1", False, tier_int=1, spike_ratio=2.5, ema_derivative=0.0, preemptive_state=state)
    assert act == "AGGRESSIVE"

    # 3. Rising edge (0.5 < dEMA/dt <= 5.0) triggers PREEMPTIVE_SCALEUP for max 2 consecutive cycles
    a1, _, _, _ = decide_full_hecf_action("c1", False, tier_int=1, spike_ratio=2.5, ema_derivative=2.0, preemptive_state=state)
    a2, _, _, _ = decide_full_hecf_action("c1", False, tier_int=1, spike_ratio=2.5, ema_derivative=2.5, preemptive_state=state)
    assert a1 == "PREEMPTIVE_SCALEUP"
    assert a2 == "PREEMPTIVE_SCALEUP"

    # 4. 3rd cycle enters cooldown and yields control to Tier 1 (AGGRESSIVE)
    a3, _, _, _ = decide_full_hecf_action("c1", False, tier_int=1, spike_ratio=2.5, ema_derivative=2.5, preemptive_state=state)
    assert a3 == "AGGRESSIVE"


# =====================================================================
# 5. Sub-Second Async MicroFreezer Timer vs Tick-Based Mode
# =====================================================================

def test_micro_freezer_async_timer_precision(tmp_path, monkeypatch):
    freeze_file = tmp_path / "cgroup.freeze"
    freeze_file.write_text("0", encoding="utf-8")

    mf = MicroFreezer(
        idle_trigger_seconds=0.01,
        max_freeze_duration_ms=80.0,
        dry_run=False,
        timer_mode="async_timer",
    )
    monkeypatch.setattr(mf, "_get_freeze_path", lambda cid: str(freeze_file))
    monkeypatch.setattr(mf, "_check_populated", lambda cid: True)

    mf._state["cid1"] = {"frozen": False, "frozen_at": 0.0, "last_activity": time.time() - 2.0}
    res = mf.evaluate("web", "cid1", priority=False, cpu_percent=0.0)
    assert res["action"] == "freeze"
    assert freeze_file.read_text(encoding="utf-8").strip() == "1"

    # Wait 250ms — async timer should have thawed at ~80ms without waiting for a polling tick
    time.sleep(0.25)
    assert mf.is_frozen("cid1") is False
    assert freeze_file.read_text(encoding="utf-8").strip() == "0"
    cum_s = mf.get_cumulative_freeze_seconds("cid1")
    assert 0.05 <= cum_s < 0.5, f"Expected sub-second freeze duration (~0.08s), got {cum_s}s"


def test_micro_freezer_tick_based_mode_waits_for_tick(tmp_path, monkeypatch):
    freeze_file = tmp_path / "cgroup.freeze"
    freeze_file.write_text("0", encoding="utf-8")

    mf = MicroFreezer(
        idle_trigger_seconds=0.01,
        max_freeze_duration_ms=50.0,
        dry_run=False,
        timer_mode="tick_based",
    )
    monkeypatch.setattr(mf, "_get_freeze_path", lambda cid: str(freeze_file))
    monkeypatch.setattr(mf, "_check_populated", lambda cid: True)

    mf._state["cid2"] = {"frozen": False, "frozen_at": 0.0, "last_activity": time.time() - 2.0}
    mf.evaluate("web", "cid2", priority=False, cpu_percent=0.0)
    time.sleep(0.10)
    # Still frozen until next polling tick calls evaluate()
    assert mf.is_frozen("cid2") is True
    res2 = mf.evaluate("web", "cid2", priority=False, cpu_percent=0.0)
    assert res2["action"] == "thaw"
    assert mf.is_frozen("cid2") is False


# =====================================================================
# 6. Accept-Queue Stress Test Smoke Test (Local HTTP Server)
# =====================================================================

def test_accept_queue_stress_smoke(tmp_path):
    class _OkHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
        def log_message(self, format, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), _OkHandler)
    port = server.server_address[1]
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        mock_freeze = tmp_path / "cgroup.freeze"
        mock_freeze.write_text("0", encoding="utf-8")
        res = run_accept_queue_stress(
            url=f"http://127.0.0.1:{port}/",
            freeze_path=str(mock_freeze),
            freeze_ms=50.0,
            concurrency=8,
            timeout_s=3.0,
        )
        assert res["total"] == 8
        assert res["success"] == 8
        assert res["failures"] == 0
        assert mock_freeze.read_text(encoding="utf-8").strip() == "0"
    finally:
        server.shutdown()
        server.server_close()
