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
from framework.main import decide_full_hecf_action, compute_psi_aimd_quota
from framework.shaper import consolidate_cores
from framework.tier_detector import TierDetector, P2QuantileEstimator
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

    # 7. Verify OWASP security headers & frontend Login/MFA/Audit modal HTML
    r_index = client.get("/")
    assert r_index.status_code == 200
    assert r_index.headers.get("X-Content-Type-Options") == "nosniff"
    assert r_index.headers.get("X-Frame-Options") == "DENY"
    assert r_index.headers.get("Referrer-Policy") == "no-referrer"
    html = r_index.get_data(as_text=True)
    assert "auth-modal-overlay" in html and "doVerifyMfa" in html and "audit-modal-overlay" in html
    assert r_audit.headers.get("Cache-Control") == "no-store"


def test_dashboard_bruteforce_lockout_and_totp_replay_protection(tmp_path, monkeypatch):
    import dashboard

    audit_file = tmp_path / "audit_lockout.log"
    mgr = DashboardAuthManager(audit_log_path=str(audit_file), max_failures=3, lockout_seconds=120)
    monkeypatch.setattr(dashboard, "auth_manager", mgr)
    client = dashboard.app.test_client()

    # 1. Brute-force lockout after 3 failed password attempts -> 429 + Retry-After
    for attempt in range(2):
        r = client.post("/api/auth/login", json={"username": "admin", "password": "wrong-password"})
        assert r.status_code == 401
    r_lock = client.post("/api/auth/login", json={"username": "admin", "password": "wrong-password"})
    assert r_lock.status_code == 429
    assert int(r_lock.headers.get("Retry-After", "0")) > 0

    # Even with correct password, account stays locked during window
    r_still_locked = client.post("/api/auth/login", json={"username": "admin", "password": "hecf-admin-change-me"})
    assert r_still_locked.status_code == 429

    # 2. TOTP single-use replay protection within same 30s time step
    mgr.reset_failures("admin", "127.0.0.1")
    code = generate_totp("JBSWY3DPEHPK3PXP")
    r_ok = client.post("/api/auth/login", json={"username": "admin", "password": "hecf-admin-change-me", "totp_code": code})
    assert r_ok.status_code == 200
    assert r_ok.get_json()["mfa_verified"] is True
    assert "HttpOnly" in r_ok.headers.get("Set-Cookie", "")

    # Replaying the exact same TOTP code in the same 30s window must be rejected (401)
    r_replay = client.post("/api/auth/login", json={"username": "admin", "password": "hecf-admin-change-me", "totp_code": code})
    assert r_replay.status_code == 401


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


# =====================================================================
# 7. Intel i3 Gen-4 Efficiency Optimizations (P², PSI-AIMD, cpuset, Pulsed)
# =====================================================================

def test_p2_quantile_estimator_and_deque_tier_detector():
    # Verify O(1) P² streaming quantile accuracy on 200 samples
    p50 = P2QuantileEstimator(0.50)
    p95 = P2QuantileEstimator(0.95)
    for i in range(1, 201):
        p50.update(float(i))
        p95.update(float(i))
    assert 90.0 <= p50.estimate() <= 110.0, f"P2 P50 out of range: {p50.estimate()}"
    assert 180.0 <= p95.estimate() <= 200.0, f"P2 P95 out of range: {p95.estimate()}"

    td = TierDetector(use_p2=True)
    for _ in range(30):
        td.add_sample("c1", 40.0)
    assert td.get_tier("c1") == 3  # constant load -> Soft


def test_psi_aimd_quota_controller_tightens_and_protects_sla():
    aimd_state = {}
    # 1. Low PSI (< 5.0), unthrottled, at 40% EMA -> tightens but never below Pareto-optimal 0.80 core floor
    q_low_psi = compute_psi_aimd_quota("c1", "BALANCED", 90000, ema_pred=40.0, psi_some_avg10=1.0, aimd_state=aimd_state)
    assert q_low_psi == 80000, f"Expected Pareto-optimal floor 80000, got {q_low_psi}"

    # 2. High PSI (> 15.0) -> expands quota rapidly to protect SLA P95 < 500ms
    q_high_psi = compute_psi_aimd_quota("c1", "BALANCED", 90000, ema_pred=50.0, psi_some_avg10=22.0, aimd_state=aimd_state)
    assert q_high_psi > q_low_psi

    # 3. GUARDRAIL with low PSI -> 0.80 core; with high PSI -> relaxes to 0.85 core
    q_gr_calm = compute_psi_aimd_quota("c1", "GUARDRAIL", 80000, ema_pred=85.0, psi_some_avg10=3.0, aimd_state=aimd_state)
    q_gr_hot = compute_psi_aimd_quota("c1", "GUARDRAIL", 80000, ema_pred=85.0, psi_some_avg10=25.0, aimd_state=aimd_state)
    assert q_gr_calm == 80000
    assert q_gr_hot == 85000

    # 4. PREEMPTIVE_SCALEUP always returns unlimited (-1)
    q_pre = compute_psi_aimd_quota("c1", "PREEMPTIVE_SCALEUP", -1, ema_pred=60.0, psi_some_avg10=10.0, aimd_state=aimd_state)
    assert q_pre == -1


def test_aimd_breaks_self_throttling_ema_deadlock():
    """
    Regression for Stage B+ 10-Dec P95=1333ms: CPU pinned at quota -> EMA == quota ->
    ceiling never rises. With throttled_ratio feedback, quota must climb out of the trap
    even when PSI is low and EMA is stale.
    """
    aimd_state = {"bench": 0.80}
    quotas = []
    for _ in range(3):
        # Container saturates its own cpu.max (throttled 60% of wall time), EMA stuck ~30%
        q = compute_psi_aimd_quota("bench", "AGGRESSIVE", 80000, ema_pred=30.0,
                                   psi_some_avg10=2.0, aimd_state=aimd_state, throttled_ratio=0.60)
        quotas.append(q)
    assert quotas[0] > 80000, "Must expand on first throttled sample"
    assert quotas[-1] >= 95000, f"Must reach max_cores quickly, got {quotas}"

    # Once unthrottled and calm, it relaxes back toward the 0.80 floor (no Burst throttling!)
    for _ in range(10):
        q = compute_psi_aimd_quota("bench", "AGGRESSIVE", 80000, ema_pred=30.0,
                                   psi_some_avg10=1.0, aimd_state=aimd_state, throttled_ratio=0.0)
    assert q == 80000


def test_monitor_reports_throttled_ratio(tmp_path, monkeypatch):
    from framework.monitor import Monitor
    cg = tmp_path
    (cg / "memory.current").write_text("1000\n")
    (cg / "memory.stat").write_text("inactive_file 0\n")
    (cg / "memory.max").write_text("max\n")
    stat = cg / "cpu.stat"
    stat.write_text("usage_usec 0\nthrottled_usec 0\n")
    m = Monitor()
    monkeypatch.setattr(m, "_get_cgroup_path", lambda cid: str(cg))
    m.get_stats("c", "id")
    m._prev_stats["c"]["time"] -= 1.0  # simulate 1s elapsed
    stat.write_text("usage_usec 300000\nthrottled_usec 500000\n")
    s = m.get_stats("c", "id")
    assert 0.4 <= s["throttled_ratio"] <= 0.6
    assert 25.0 <= s["cpu_percent"] <= 35.0


def test_cpuset_core_consolidation_pin_and_release(tmp_path, monkeypatch):
    import framework.shaper as shaper
    cpuset_file = tmp_path / "cpuset.cpus"
    cpuset_file.write_text("0-3", encoding="utf-8")
    monkeypatch.setattr(shaper, "get_cgroup_path", lambda cid: str(tmp_path))

    # Consolidate to core 0 for low-load non-priority container
    assert consolidate_cores("bench-json", "cid1", priority=False, consolidate=True, cpu_count=4, pin_cpus="0", dry_run=False) is True
    assert cpuset_file.read_text(encoding="utf-8").strip() == "0"

    # Release back to all 4 threads when load rises
    assert consolidate_cores("bench-json", "cid1", priority=False, consolidate=False, cpu_count=4, pin_cpus="0", dry_run=False) is True
    assert cpuset_file.read_text(encoding="utf-8").strip() == "0-3"


def test_micro_freezer_pulsed_duty_cycle_sla_safe(tmp_path, monkeypatch):
    freeze_file = tmp_path / "cgroup.freeze"
    freeze_file.write_text("0", encoding="utf-8")

    # Fast pulse (40ms frozen / 20ms awake) to verify multiple cycles in < 250ms
    mf = MicroFreezer(
        idle_trigger_seconds=0.01,
        max_freeze_duration_ms=400.0,
        dry_run=False,
        timer_mode="pulsed",
        pulse_freeze_ms=40.0,
        pulse_thaw_ms=20.0,
    )
    monkeypatch.setattr(mf, "_get_freeze_path", lambda cid: str(freeze_file))
    monkeypatch.setattr(mf, "_check_populated", lambda cid: True)

    mf._state["cid_p"] = {"frozen": False, "frozen_at": 0.0, "last_activity": time.time() - 2.0, "pulsing": False}
    res = mf.evaluate("web", "cid_p", priority=False, cpu_percent=0.0)
    assert res["action"] == "freeze"
    assert mf.is_frozen("cid_p") is True

    time.sleep(0.18)  # ~3 pulse cycles
    mf.record_activity("cid_p")  # Must stop pulsing & thaw in <1ms
    time.sleep(0.03)
    assert mf.is_frozen("cid_p") is False
    assert freeze_file.read_text(encoding="utf-8").strip() == "0"
    assert mf.get_cumulative_freeze_seconds("cid_p") >= 0.06


def test_micro_freezer_pulsed_auto_thaws_on_awake_window_cpu_traffic(tmp_path, monkeypatch):
    """Verify pulsed freeze self-terminates within 1 awake window (<100ms) when CPU traffic arrives."""
    freeze_file = tmp_path / "cgroup.freeze"
    freeze_file.write_text("0", encoding="utf-8")

    mf = MicroFreezer(
        idle_trigger_seconds=0.01,
        max_freeze_duration_ms=400.0,
        dry_run=False,
        timer_mode="pulsed",
        pulse_freeze_ms=30.0,
        pulse_thaw_ms=30.0,
    )
    monkeypatch.setattr(mf, "_get_freeze_path", lambda cid: str(freeze_file))
    monkeypatch.setattr(mf, "_check_populated", lambda cid: True)

    # Simulate rising usage_usec (10,000 us per read => >5% CPU during 30ms awake window)
    counter = {"u": 0}
    def _fake_usage(cid):
        counter["u"] += 10_000
        return counter["u"]
    monkeypatch.setattr(mf, "_read_usage_usec", _fake_usage)

    mf._state["cid_auto"] = {"frozen": False, "frozen_at": 0.0, "last_activity": time.time() - 2.0, "pulsing": False}
    mf.evaluate("web", "cid_auto", priority=False, cpu_percent=0.0)
    time.sleep(0.15)  # 1 freeze (30ms) + 1 awake (30ms) -> auto-thaw!
    assert mf.is_frozen("cid_auto") is False
    assert freeze_file.read_text(encoding="utf-8").strip() == "0"

