# framework/main.py
# HECF Entry Point — Main Control Loop
#
# Core (§1-§9): 4-layer adaptive architecture — always active.
# Security (§10/§12): Security & Micro-Freezing extensions — opt-in via config.
#
# Hardening improvements:
#   - Stale detection, container cleanup, atomic CSV, EMA→guardrail wiring
#   - Memory shaping under Guardrail/Aggressive
#   - Security gate: image signing, privilege guard (cold start)
#   - Micro-Freezing: cgroup.freeze for idle non-priority containers
#   - DDoS/EDoS defense: traffic classification → freeze instead of throttle
#   - Sandbox isolation: freeze suspicious containers

import os
import time
import logging
import csv
import json

from .profiler      import profile_host, discover_containers
from .monitor       import Monitor, get_adaptive_interval
from .guardrail     import Guardrail
from .tier_detector import TierDetector
from .predictor     import EMAPredictor
from .shaper        import shape_container, reclaim_memory, consolidate_cores
from .energy        import estimate_all
from .overhead_tracker import OverheadTracker
from .modes         import OperationMode
from .config        import (
    SAMPLING_INTERVAL_LOW,
    SAMPLING_INTERVAL_HIGH,
    CPU_QUOTA_GUARDRAIL,
    CPU_QUOTA_AGGRESSIVE,
    CPU_QUOTA_BALANCED,
    CPU_QUOTA_SOFT,
    STATIC_CAP_QUOTA,
    DRY_RUN,
    MODE,
    MEM_CAP_GUARDRAIL_RATIO,
    MEM_CAP_AGGRESSIVE_RATIO,
    SECURITY_ENABLED,
    MICRO_FREEZE_ENABLED,
    MICRO_FREEZE_IDLE_TRIGGER_S,
    MICRO_FREEZE_MAX_DURATION_MS,
    MICRO_FREEZE_TIMER_MODE,
    MICRO_FREEZE_PULSE_FREEZE_MS,
    MICRO_FREEZE_PULSE_THAW_MS,
    CPU_PERIOD,
    PSI_AIMD_ENABLED,
    PSI_AIMD_LOW_THRESHOLD,
    PSI_AIMD_HIGH_THRESHOLD,
    PSI_AIMD_THROTTLE_HIGH,
    PSI_AIMD_MIN_CORES,
    PSI_AIMD_MAX_CORES,
    PSI_AIMD_GUARDRAIL_CORES,
    CORE_CONSOLIDATION_ENABLED,
    CORE_CONSOLIDATION_EMA_THRESHOLD,
    CORE_CONSOLIDATION_PIN_CPUS,
    PREEMPTIVE_MAX_CYCLES,
    PREEMPTIVE_COOLDOWN_CYCLES,
    PREEMPTIVE_DERIV_MIN,
    PREEMPTIVE_DERIV_MAX,
    DDOS_PACKET_RATE_THRESHOLD,
    IMAGE_SIGNING_REQUIRED,
    ENCRYPTION_MODE,
    SOMAXCONN_MIN_HEADROOM,
    P_DRAM_WATTS_PER_GB,
)

# === Logging setup ===
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("hecf.main")

# CSV column header
CSV_HEADER = [
    "time", "container_name", "cpu_percent", "mem_percent",
    "tier", "action", "power_watt", "energy_kwh",
    "ema_pred", "alpha", "spike_ratio", "p50", "p95",
    "overhead_cpu", "overhead_mem", "freeze_seconds"
]


def _init_security(host_profile: dict):
    """
    Initialize security modules if SECURITY_ENABLED.
    Returns dict of security components (or empty dict if disabled).
    Cold-start only — these checks run once, not in the polling loop.
    """
    if not SECURITY_ENABLED and not MICRO_FREEZE_ENABLED:
        logger.info("Security extensions DISABLED (set HECF_SECURITY_ENABLED=true to enable)")
        return {}

    components = {}

    if SECURITY_ENABLED:
        logger.info("=" * 40)
        logger.info("Security Extensions ENABLED (§10/§12)")
        logger.info("=" * 40)

        # Layer 1: Image Signing
        from .security.image_signer import ImageSigner
        components["image_signer"] = ImageSigner(
            required=IMAGE_SIGNING_REQUIRED,
        )

        # Layer 1: Privilege Guard
        from .security.privilege_guard import PrivilegeGuard
        components["privilege_guard"] = PrivilegeGuard(enforce=False)

        # Layer 2: eBPF Sensor
        from .security.ebpf_sensor import EBPFSensor
        components["ebpf_sensor"] = EBPFSensor()

        # Layer 2: DDoS Filter
        from .security.ddos_filter import DDoSFilter
        components["ddos_filter"] = DDoSFilter(
            rate_threshold=DDOS_PACKET_RATE_THRESHOLD,
        )

        # Layer 3: EDoS Guard
        from .security.edos_guard import EDoSGuard
        components["edos_guard"] = EDoSGuard(
            ddos_filter=components["ddos_filter"],
        )

        # Layer 3: Encryption Calculator
        from .security.encryption_calc import EncryptionCostCalculator
        components["encryption_calc"] = EncryptionCostCalculator(
            mode=ENCRYPTION_MODE,
            host_cpu_count=host_profile.get("cpu_count", 1),
        )

        # Layer 3: Co-resident Placement (single-tenant → no-op)
        from .security.coresident_placement import CoResidentPlacement
        components["coresident"] = CoResidentPlacement(multi_tenant=False)

        # Layer 4: Sandbox Isolator
        from .security.sandbox_isolator import SandboxIsolator
        components["sandbox"] = SandboxIsolator(
            ebpf_sensor=components["ebpf_sensor"],
            dry_run=DRY_RUN,
        )

    if MICRO_FREEZE_ENABLED:
        logger.info("Micro-Freezing ENABLED (idle_trigger=%.1fs, max=%dms)",
                     MICRO_FREEZE_IDLE_TRIGGER_S, MICRO_FREEZE_MAX_DURATION_MS)

        # Layer 4: Micro-Freezer
        from .security.micro_freezer import MicroFreezer
        ebpf = components.get("ebpf_sensor")
        components["micro_freezer"] = MicroFreezer(
            idle_trigger_seconds=MICRO_FREEZE_IDLE_TRIGGER_S,
            max_freeze_duration_ms=MICRO_FREEZE_MAX_DURATION_MS,
            ebpf_sensor=ebpf,
            dry_run=DRY_RUN,
            timer_mode=MICRO_FREEZE_TIMER_MODE,
            pulse_freeze_ms=MICRO_FREEZE_PULSE_FREEZE_MS,
            pulse_thaw_ms=MICRO_FREEZE_PULSE_THAW_MS,
        )

        # Layer 4: TCP Backlog check (cold-start pre-flight)
        from .security.tcp_backlog_manager import TCPBacklogManager
        tcp_mgr = TCPBacklogManager(
            min_headroom=SOMAXCONN_MIN_HEADROOM,
            max_freeze_duration_ms=MICRO_FREEZE_MAX_DURATION_MS,
        )
        tcp_result = tcp_mgr.verify()
        components["tcp_backlog"] = tcp_mgr

        if not tcp_result["safe"]:
            logger.warning(
                "⚠ TCP backlog insufficient for micro-freezing — "
                "consider: %s", tcp_result["recommendation"]
            )

    # === Kategori 2 Hidden Modules (Appendix A #6-10) ===
    if SECURITY_ENABLED:
        # #6: Watchdog Auto-Thaw
        from .security.watchdog_thaw import WatchdogThaw
        watchdog = WatchdogThaw(
            max_freeze_duration_ms=MICRO_FREEZE_MAX_DURATION_MS,
            dry_run=DRY_RUN,
        )
        if MICRO_FREEZE_ENABLED:
            watchdog.start()
            if "micro_freezer" in components:
                components["micro_freezer"].set_watchdog(watchdog)
        components["watchdog_thaw"] = watchdog

        # #7: Duty-Cycle Freezer
        from .security.duty_cycle_freezer import DutyCycleFreezer
        components["duty_cycle_freezer"] = DutyCycleFreezer(dry_run=DRY_RUN)

        # #8: I/O Limiter
        from .security.io_limiter import IOLimiter
        components["io_limiter"] = IOLimiter(dry_run=DRY_RUN)

        # #9: Net Limiter (best-effort, requires tc)
        from .security.net_limiter import NetLimiter
        components["net_limiter"] = NetLimiter(dry_run=DRY_RUN)

        # #10: PID Limiter
        # #11: Zombie Healer (Auto-Recovery)
        from .security.zombie_healer import ZombieHealer
        components["zombie_healer"] = ZombieHealer(dry_run=DRY_RUN)

    return components


def decide_full_hecf_action(
    name: str,
    guardrail_active: bool,
    tier_int: int,
    spike_ratio: float,
    ema_derivative: float,
    preemptive_state: dict,
    max_cycles: int = PREEMPTIVE_MAX_CYCLES,
    cooldown_cycles: int = PREEMPTIVE_COOLDOWN_CYCLES,
    deriv_min: float = PREEMPTIVE_DERIV_MIN,
    deriv_max: float = PREEMPTIVE_DERIV_MAX,
) -> tuple[str, int, float | None, str]:
    """
    Arbitrate Layer 3 decisions in full_hecf mode:
      1. GUARDRAIL always wins on emergency overload.
      2. PREEMPTIVE_SCALEUP activates ONLY on rising-edge spikes
         (spike_ratio > 1.5 AND deriv_min < dEMA/dt <= deriv_max),
         capped at `max_cycles` consecutive cycles followed by `cooldown_cycles`,
         so Tier 1 (AGGRESSIVE) and Tier 2 (BALANCED) are never starved.
      3. Otherwise, delegate to Tier 1 / Tier 2 / Tier 3 shaping.
    Returns: (action, quota, mem_ratio, tier_str)
    """
    tier_map = {1: "AGGRESSIVE", 2: "BALANCED", 3: "SOFT"}
    tier_str = tier_map.get(tier_int, "SOFT")

    st = preemptive_state.setdefault(name, {"consecutive": 0, "cooldown": 0})

    if guardrail_active:
        st["consecutive"] = 0
        if st["cooldown"] > 0:
            st["cooldown"] -= 1
        return "GUARDRAIL", CPU_QUOTA_GUARDRAIL, MEM_CAP_GUARDRAIL_RATIO, tier_str

    rising_edge = (deriv_min < ema_derivative <= deriv_max)
    if spike_ratio > 1.5 and rising_edge and st["cooldown"] == 0 and st["consecutive"] < max_cycles:
        st["consecutive"] += 1
        if st["consecutive"] >= max_cycles:
            # Next cycle enters cooldown and yields control to Tier 1/2
            st["consecutive"] = 0
            st["cooldown"] = cooldown_cycles
        return "PREEMPTIVE_SCALEUP", CPU_QUOTA_SOFT, None, tier_str

    # Non-preemptive cycle: reset consecutive counter and tick down cooldown
    st["consecutive"] = 0
    if st["cooldown"] > 0:
        st["cooldown"] -= 1

    if tier_int == 1:
        return "AGGRESSIVE", CPU_QUOTA_AGGRESSIVE, MEM_CAP_AGGRESSIVE_RATIO, tier_str
    elif tier_int == 2:
        return "BALANCED", CPU_QUOTA_BALANCED, None, tier_str
    else:
        return "SOFT", CPU_QUOTA_SOFT, None, tier_str


def compute_psi_aimd_quota(
    name: str,
    action: str,
    base_quota: int,
    ema_pred: float,
    psi_some_avg10: float | None,
    aimd_state: dict,
    throttled_ratio: float = 0.0,
    cpu_period: int = CPU_PERIOD,
    min_cores: float = PSI_AIMD_MIN_CORES,
    max_cores: float = PSI_AIMD_MAX_CORES,
    guardrail_cores: float = PSI_AIMD_GUARDRAIL_CORES,
    psi_low: float = PSI_AIMD_LOW_THRESHOLD,
    psi_high: float = PSI_AIMD_HIGH_THRESHOLD,
    throttle_high: float = PSI_AIMD_THROTTLE_HIGH,
) -> int:
    """
    Throttle-Aware & PSI-Guided AIMD Continuous Quota Controller (full_hecf only).
    Combines kernel `cpu.pressure` (host contention) with `cpu.stat` `throttled_ratio`
    (self-inflicted cgroup quota starvation) to break self-throttling EMA deadlocks:
      - PREEMPTIVE_SCALEUP: releases quota (-1) and resets state to max_cores.
      - GUARDRAIL: applies `guardrail_cores` (0.72 core) when PSI/throttling is bounded,
        or relaxes to 0.80 core when PSI > psi_high to protect SLA P95 < 500 ms.
      - AGGRESSIVE / BALANCED / SOFT:
        * If `throttled_ratio > throttle_high` (0.15) OR `psi > psi_high`:
          rapidly expands quota (`prev * 1.35 + 0.10`, up to `max_cores`) so bursts
          never get trapped behind a stale low-EMA ceiling!
        * Otherwise, smoothly tightens toward `max(min_cores, ema * (1 + headroom))`
          (floor `0.65 core` keeps P95 strictly < 500 ms while preventing Turbo Boost spikes).
    """
    if action == "PREEMPTIVE_SCALEUP":
        aimd_state[name] = max_cores
        return CPU_QUOTA_SOFT

    if action == "GUARDRAIL":
        if (psi_some_avg10 is not None and psi_some_avg10 > psi_high) or throttled_ratio > 0.35:
            cores = max(guardrail_cores, min(max_cores, 0.85))
        else:
            cores = guardrail_cores
        aimd_state[name] = cores
        return int(round(cores * cpu_period))

    if action not in ("AGGRESSIVE", "BALANCED", "SOFT"):
        return base_quota

    headroom_map = {"AGGRESSIVE": 0.15, "BALANCED": 0.22, "SOFT": 0.25}
    cap_map = {"AGGRESSIVE": min(max_cores, 0.85), "BALANCED": min(max_cores, 0.90), "SOFT": max_cores}
    headroom = headroom_map[action]
    tier_cap = cap_map[action]

    ema_cores = max(min_cores, min(tier_cap, (max(0.0, float(ema_pred)) / 100.0) * (1.0 + headroom)))
    prev_cores = aimd_state.get(name, tier_cap)

    starved = (throttled_ratio > throttle_high) or (psi_some_avg10 is not None and psi_some_avg10 > psi_high)
    if starved:
        # Container is hitting its own cpu.max or host contention -> expand immediately to protect SLA
        new_cores = min(max_cores, max(prev_cores * 1.35 + 0.10, ema_cores + 0.20))
    elif psi_some_avg10 is None or psi_some_avg10 < psi_low:
        # Healthy & unthrottled -> tighten smoothly toward EMA-tracked ceiling (above min_cores floor)
        new_cores = max(min_cores, min(prev_cores * 0.92, ema_cores))
    else:
        new_cores = max(min_cores, min(tier_cap, max(prev_cores, ema_cores)))

    aimd_state[name] = round(new_cores, 4)
    return int(round(new_cores * cpu_period))


def main():
    logger.info("=" * 60)
    logger.info("HECF v2.1 — Hybrid Energy-Aware Container Framework")
    logger.info("MODE: %s", MODE)
    if not OperationMode.is_valid(MODE):
        logger.warning("Unrecognized MODE '%s', falling back to full_hecf", MODE)
    if DRY_RUN:
        logger.info("[DRY RUN] No actual resource changes will be applied.")
    logger.info("=" * 60)

    # === Layer 1: Environment Profiler ===
    host_profile = profile_host()
    host_mem_bytes = host_profile.get("mem_total_mb", 0) * 1024 * 1024
    p_idle = host_profile.get("p_idle_watts", 15.0)
    p_max = host_profile.get("p_max_watts", 54.0)
    cpu_count = host_profile.get("cpu_count", 1)
    hw_sensor = host_profile.get("hw_sensor", None)

    # === Security Extensions Init (cold-start, §10) ===
    security = _init_security(host_profile)

    # === CSV Initialization ===
    csv_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "metrics.csv")
    if not os.path.exists(csv_path) or os.path.getsize(csv_path) == 0:
        with open(csv_path, "w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(CSV_HEADER)

    # === Initialize Core Components ===
    monitor = Monitor()
    guardrail = Guardrail()
    tier_detector = TierDetector()
    predictor = EMAPredictor()
    overhead_tracker = OverheadTracker(cpu_count=cpu_count)
    preemptive_state = {}
    aimd_state = {}

    current_interval = SAMPLING_INTERVAL_LOW
    logger.info("Framework started. Waiting %d seconds for first sample...", current_interval)

    status_file = os.path.join(os.path.dirname(os.path.dirname(__file__)), "framework_status.json")

    while True:
        # Dashboard toggle
        is_active = True
        if os.path.exists(status_file):
            try:
                with open(status_file, "r") as sf:
                    st = json.load(sf)
                    is_active = st.get("active", True)
            except Exception:
                pass

        time.sleep(current_interval)
        
        # Read true hardware power if available
        total_hw_power = None
        if hw_sensor and hw_sensor.available:
            total_hw_power = hw_sensor.get_power_watts()

        # Layer 1/2: Discover containers & tags
        env_targets = os.getenv("HECF_TARGETS", "").strip().strip('"').strip("'")
        targets_meta = discover_containers()
        
        if env_targets:
            allowed = [t.strip() for t in env_targets.split(",") if t.strip()]
            targets_meta = {k: v for k, v in targets_meta.items() if k in allowed}

        # === Security Gate: Cold-start checks on newly discovered containers ===
        if security:
            targets_meta = _apply_security_gates(targets_meta, security)

        if not targets_meta:
            logger.warning("No target containers discovered. Waiting %ds...", current_interval)
            continue

        max_cpu_seen = 0.0
        overhead = overhead_tracker.get_overhead()
        seen_containers = set()
        seen_container_ids = set()
        csv_rows = []

        for name, meta in targets_meta.items():
            cid = meta["id"]
            priority = meta["priority"]
            pid = meta.get("pid")
            seen_containers.add(name)
            seen_container_ids.add(cid)

            # === Security Layer: Zombie Healer (if enabled) ===
            healed = False
            if "zombie_healer" in security:
                heal_result = security["zombie_healer"].evaluate(name, cid, priority, pid)
                if heal_result["action"] == "heal":
                    security["zombie_healer"].heal(name, cid)
                    healed = True
                    # Skip normal shaping if we just healed it
                    
            if healed:
                continue

            # Layer 2: Monitor
            stats = monitor.get_stats(name, cid)

            # Stale detection — skip shaping if we can't read the container's state
            if stats.get("stale", False):
                logger.warning(
                    "⚠ STALE reading for %s — skipping shaping (container may be dying)",
                    name
                )
                continue

            cpu = stats["cpu_percent"]
            mem = stats["mem_percent"]
            max_cpu_seen = max(max_cpu_seen, cpu)

            # === Security Layer 2: eBPF scan (if enabled) ===
            if "ebpf_sensor" in security:
                security["ebpf_sensor"].scan_container(name, cid)

            # === Security Layer 4: Sandbox check (if enabled) ===
            if "sandbox" in security:
                sandbox_result = security["sandbox"].evaluate(name, cid)
                if sandbox_result["action"] == "isolate":
                    logger.critical("🔒 SANDBOX: %s isolated — skipping normal control", name)
                    csv_rows.append([
                        time.strftime("%Y-%m-%d %H:%M:%S"),
                        name,
                        f"{cpu:.1f}",
                        f"{mem:.1f}",
                        "N/A",
                        "SANDBOX",
                        "0.0",
                        "0.000000000",
                        "0.0",
                        "0.000",
                        "0.00",
                        "0.0",
                        "0.0",
                        f"{overhead['cpu_percent']:.2f}",
                        f"{overhead['mem_usage_mb']:.2f}"
                    ])
                    continue  # Skip all normal shaping for sandboxed containers

            # Layer 3B & 3C
            tier_detector.add_sample(name, cpu)
            tier_int = tier_detector.get_tier(name)
            tier_stats = tier_detector.get_stats(name)
            
            ema_pred = predictor.update(name, cpu)
            alpha = predictor.get_alpha(name)
            ema_derivative = predictor.get_derivative(name)

            # === Security Layer 3: EDoS check (if enabled) ===
            edos_action = "normal"
            if "edos_guard" in security:
                edos_result = security["edos_guard"].evaluate(name, cid, priority)
                edos_action = edos_result["action"]

            # Layer 3A — pass EMA prediction for pre-warning (full_hecf only)
            # Also pass cgroup_path for PSI internal signal (Gap #10)
            ema_for_guardrail = ema_pred if OperationMode.is_predictor_enabled(MODE) else None
            ema_deriv_for_guardrail = ema_derivative if OperationMode.is_predictor_enabled(MODE) else None
            cgroup_path = monitor._get_cgroup_path(cid)
            guardrail_active = guardrail.update(
                name, cpu, mem, ema_pred=ema_for_guardrail, ema_derivative=ema_deriv_for_guardrail, cgroup_path=cgroup_path
            )

            # Mode Selection Logic
            action = "OBSERVE"
            quota = -1
            mem_ratio = None

            # EDoS override: freeze instead of throttle
            if edos_action == "freeze":
                action = "EDOS_FREEZE"
                # Micro-freezer handles the actual cgroup.freeze write
                if "micro_freezer" in security:
                    security["micro_freezer"]._freeze(name, cid)
                tier_str = "N/A"
            elif not is_active or MODE == OperationMode.DEFAULT_DOCKER:
                action = "OBSERVE"
                quota = CPU_QUOTA_SOFT
                tier_str = "N/A"
            elif MODE == OperationMode.STATIC_CAP:
                action = "STATIC"
                quota = STATIC_CAP_QUOTA
                tier_str = "N/A"
            elif MODE == OperationMode.REACTIVE_ONLY:
                tier_str = "N/A"
                if guardrail_active:
                    action = "GUARDRAIL"
                    quota = CPU_QUOTA_GUARDRAIL
                    mem_ratio = MEM_CAP_GUARDRAIL_RATIO
                else:
                    action = "SOFT"
                    quota = CPU_QUOTA_SOFT
            else:
                # full_hecf — bounded rising-edge PREEMPTIVE_SCALEUP + Tier 1/2/3 arbitration
                spike_ratio = tier_stats.get("spike_ratio", 0.0)
                action, quota, mem_ratio, tier_str = decide_full_hecf_action(
                    name=name,
                    guardrail_active=guardrail_active,
                    tier_int=tier_int,
                    spike_ratio=spike_ratio,
                    ema_derivative=ema_derivative,
                    preemptive_state=preemptive_state,
                )
                if PSI_AIMD_ENABLED:
                    psi_val = Guardrail._read_psi(cgroup_path) if cgroup_path else None
                    quota = compute_psi_aimd_quota(
                        name=name,
                        action=action,
                        base_quota=quota,
                        ema_pred=ema_pred,
                        psi_some_avg10=psi_val,
                        aimd_state=aimd_state,
                        throttled_ratio=stats.get("throttled_ratio", 0.0),
                    )

            # === Security Layer 4: Micro-Freezing (if enabled, ONLY in full_hecf mode) ===
            is_currently_frozen = False
            cumulative_freeze_s = 0.0
            if "micro_freezer" in security and is_active and MODE == OperationMode.FULL_HECF:
                mf = security["micro_freezer"]
                # Always stop any active pulsed freeze immediately when CPU rises or escalated
                if cpu > 1.0 or action in ("GUARDRAIL", "PREEMPTIVE_SCALEUP", "AGGRESSIVE"):
                    mf.record_activity(cid)
                elif action not in ("EDOS_FREEZE",):
                    freeze_result = mf.evaluate(name, cid, priority, cpu)
                    if freeze_result["action"] == "freeze":
                        action = "MICRO_FREEZE"
                        quota = -1
                        reclaim_memory(cid, name)
                    elif freeze_result["action"] == "thaw":
                        logger.info("[THAW] %s thawed — resuming normal shaping", name)
                is_currently_frozen = mf.is_frozen(cid)
                cumulative_freeze_s = mf.get_cumulative_freeze_seconds(cid)

            # Layer 4: Shaper — CPU/memory shaping + dynamic cpuset core consolidation
            if action not in ("MICRO_FREEZE", "EDOS_FREEZE"):
                shape_container(
                    name, cid, priority, quota,
                    mem_ratio=mem_ratio,
                    host_mem_bytes=host_mem_bytes,
                )
                if CORE_CONSOLIDATION_ENABLED and is_active and MODE == OperationMode.FULL_HECF:
                    throttled_ratio = stats.get("throttled_ratio", 0.0)
                    should_pin = (
                        ema_pred < CORE_CONSOLIDATION_EMA_THRESHOLD
                        and throttled_ratio < PSI_AIMD_THROTTLE_HIGH
                        and action not in ("GUARDRAIL", "PREEMPTIVE_SCALEUP")
                    )
                    consolidate_cores(
                        name, cid, priority,
                        consolidate=should_pin,
                        cpu_count=cpu_count,
                        pin_cpus=CORE_CONSOLIDATION_PIN_CPUS,
                    )

            # Energy Estimator (Additive CPU + DRAM model)
            energy_data = estimate_all(
                cpu, current_interval, p_idle, p_max,
                hw_power=total_hw_power, cpu_count=cpu_count,
                is_frozen=is_currently_frozen,
                memory_bytes=stats.get("mem_usage", 0),
                p_dram_per_gb=P_DRAM_WATTS_PER_GB
            )

            # Logging
            logger.info(
                "%s (Prio:%s) | CPU=%.1f%% MEM=%.1f%% | Tier=%s | "
                "EMA=%.1f | Action=%s | P=%.1fW | OH=%.1f%%",
                name, priority, cpu, mem, tier_str, 
                ema_pred, action, energy_data["power_watt"], overhead["cpu_percent"]
            )

            # Collect CSV row (written atomically after the loop)
            csv_rows.append([
                time.strftime("%Y-%m-%d %H:%M:%S"),
                name,
                f"{cpu:.1f}",
                f"{mem:.1f}",
                tier_str,
                action,
                f"{energy_data['power_watt']:.3f}",
                f"{energy_data['energy_kwh']:.9f}",
                f"{ema_pred:.1f}",
                f"{alpha:.3f}",
                f"{tier_stats['spike_ratio']:.2f}",
                f"{tier_stats['p50']:.1f}",
                f"{tier_stats['p95']:.1f}",
                f"{overhead['cpu_percent']:.2f}",
                f"{overhead['mem_usage_mb']:.2f}",
                f"{cumulative_freeze_s:.3f}"
            ])

            if guardrail_active and OperationMode.is_guardrail_enabled(MODE):
                logger.warning("⚠ GUARDRAIL triggered for %s", name)

        # === Post-loop: Atomic CSV write ===
        if csv_rows:
            _write_csv_atomic(csv_path, csv_rows)

        # === Post-loop: Container disappearance cleanup ===
        monitor.cleanup(seen_containers)
        guardrail.cleanup(seen_containers)
        tier_detector.cleanup(seen_containers)
        predictor.cleanup(seen_containers)
        for dead_name in [k for k in preemptive_state if k not in seen_containers]:
            del preemptive_state[dead_name]
        for dead_name in [k for k in aimd_state if k not in seen_containers]:
            del aimd_state[dead_name]

        # Security cleanup
        for key in ("ddos_filter", "edos_guard", "sandbox", "zombie_healer"):
            if key in security:
                security[key].cleanup(
                    seen_container_ids if key in ("sandbox", "zombie_healer") else seen_containers
                )
        if "micro_freezer" in security:
            security["micro_freezer"].cleanup(seen_container_ids)

        # Force 10s polling only under true high-load / emergency states (GUARDRAIL, EDOS_FREEZE,
        # or CPU >= SAMPLING_CPU_THRESHOLD) so Steady/Burst don't triple Docker API overhead.
        if any(row[5] in ("GUARDRAIL", "EDOS_FREEZE") for row in csv_rows):
            current_interval = SAMPLING_INTERVAL_HIGH
        else:
            current_interval = get_adaptive_interval(max_cpu_seen)


def _apply_security_gates(targets_meta: dict, security: dict) -> dict:
    """
    Apply cold-start security checks (image signing, privilege guard).
    Filters out containers that fail required checks.
    """
    filtered = {}

    for name, meta in targets_meta.items():
        cid = meta["id"]
        priority = meta["priority"]

        # Image signing check
        if "image_signer" in security:
            signer = security["image_signer"]
            # Get image info from Docker
            try:
                import docker
                client = docker.from_env()
                container = client.containers.get(cid)
                image_id = container.image.id if container.image else ""
                image_attrs = container.image.attrs if container.image else {}
            except Exception:
                image_id = ""
                image_attrs = {}

            result = signer.verify_container(name, cid, image_id, image_attrs)
            if not result["trusted"] and signer.required:
                logger.warning("[GATE] %s REJECTED — untrusted image", name)
                continue

        # Privilege guard check
        if "privilege_guard" in security:
            guard = security["privilege_guard"]
            try:
                import docker
                client = docker.from_env()
                container = client.containers.get(cid)
                host_config = container.attrs.get("HostConfig", {})
                privileged = host_config.get("Privileged", False)
                cap_add = host_config.get("CapAdd") or []
            except Exception:
                privileged = False
                cap_add = []

            guard.check_container(name, cid, priority, privileged, cap_add)
            if guard.should_exclude(cid):
                logger.warning("[GATE] %s EXCLUDED — privilege violation", name)
                continue

        filtered[name] = meta

        # === Hidden Module Cold-Start Application (Appendix A #8, #10) ===
        if "pids_limiter" in security:
            security["pids_limiter"].apply(name, cid, priority)
        if "io_limiter" in security:
            security["io_limiter"].apply(name, cid, priority)

    return filtered


MAX_CSV_LINES = 10000  # Hard cap — rotates when exceeded


def _write_csv_atomic(csv_path: str, rows: list):
    """
    Append CSV rows directly — O(1) memory, no full-file read.
    Rotation is disabled by default (set HECF_CSV_ROTATE=true to enable) to avoid
    [Errno 16] Device or resource busy when metrics.csv is bind-mounted as a file,
    and to preserve complete thesis experiment data.
    """
    try:
        with open(csv_path, "a", newline="") as f:
            writer = csv.writer(f)
            for row in rows:
                writer.writerow(row)
    except Exception as e:
        logger.error("Failed writing to CSV: %s", e)

    if os.getenv("HECF_CSV_ROTATE", "false").lower() == "true":
        try:
            _maybe_rotate_csv(csv_path)
        except Exception as e:
            logger.debug("CSV rotation check skipped: %s", e)


def _maybe_rotate_csv(csv_path: str):
    """
    If the CSV exceeds MAX_CSV_LINES, keep only the last half.
    Uses in-place copy instead of os.replace() to support Docker single-file bind mounts.
    """
    try:
        with open(csv_path, "r") as f:
            line_count = sum(1 for _ in f)
    except Exception:
        return

    if line_count <= MAX_CSV_LINES:
        return

    keep_from = line_count - (MAX_CSV_LINES // 2)
    tmp_path = csv_path + ".rotate"
    try:
        with open(csv_path, "r", newline="") as src, \
             open(tmp_path, "w", newline="") as dst:
            for i, line in enumerate(src):
                if i == 0 or i >= keep_from:
                    dst.write(line)
        # Write back in-place instead of os.replace() so single-file bind mounts don't fail with EBUSY
        with open(tmp_path, "r", newline="") as src, \
             open(csv_path, "w", newline="") as dst:
            for line in src:
                dst.write(line)
        os.remove(tmp_path)
        logger.info("CSV rotated in-place: %d → %d lines", line_count, MAX_CSV_LINES // 2)
    except Exception as e:
        logger.error("CSV rotation failed: %s", e)
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass


if __name__ == "__main__":
    main()