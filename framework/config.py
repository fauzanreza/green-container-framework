import os

# framework/config.py
# Constants for HECF (Hybrid Energy-Aware Container Framework)

# === Sampling (Layer 2) ===
SAMPLING_CPU_THRESHOLD   = float(os.getenv("HECF_SAMPLING_CPU_THRESHOLD", 60.0))
SAMPLING_INTERVAL_HIGH   = int(os.getenv("HECF_SAMPLING_INTERVAL_HIGH", 10))
SAMPLING_INTERVAL_LOW    = int(os.getenv("HECF_SAMPLING_INTERVAL_LOW", 30))

# === Guardrail (Layer 3A) ===
GUARDRAIL_WINDOW         = int(os.getenv("HECF_GUARDRAIL_WINDOW", 5))
GUARDRAIL_TRIGGER_COUNT  = int(os.getenv("HECF_GUARDRAIL_TRIGGER_COUNT", 3))
GUARDRAIL_CPU_THRESHOLD  = float(os.getenv("HECF_GUARDRAIL_CPU_THRESHOLD", 80.0))
GUARDRAIL_RAM_THRESHOLD  = float(os.getenv("HECF_GUARDRAIL_RAM_THRESHOLD", 90.0))

# === Tier Detection (Layer 3B) ===
TIER_WINDOW              = int(os.getenv("HECF_TIER_WINDOW", 120))
COLD_START_SAMPLES       = int(os.getenv("HECF_COLD_START_SAMPLES", 10))  # revised: 10×30s = 5min warmup (fits 20min test runs)
FALLBACK_TIER            = int(os.getenv("HECF_FALLBACK_TIER", 2))
TIER1_AGGRESSIVE_RATIO   = float(os.getenv("HECF_TIER1_RATIO", 2.0))
TIER2_BALANCED_RATIO     = float(os.getenv("HECF_TIER2_RATIO", 1.5))
TIER_HYSTERESIS_SAMPLES  = int(os.getenv("HECF_TIER_HYSTERESIS", 3))

# === Predictor (Layer 3C) ===
EMA_ALPHA                = float(os.getenv("HECF_EMA_ALPHA", 0.2))

# === Framework Overhead Target ===
FRAMEWORK_OVERHEAD_TARGET = float(os.getenv("HECF_OVERHEAD_TARGET", 5.0))

# === PSI + Throttle-Aware AIMD Quota Controller (SLA P95 < 500ms & Pareto-Optimal) ===
PSI_ENABLED              = os.getenv("HECF_PSI_ENABLED", "true").lower() == "true"
PSI_SOME_AVG10_THRESHOLD = float(os.getenv("HECF_PSI_THRESHOLD", 25.0))
PSI_AIMD_ENABLED         = os.getenv("HECF_PSI_AIMD_ENABLED", "true").lower() == "true"
PSI_AIMD_LOW_THRESHOLD   = float(os.getenv("HECF_PSI_AIMD_LOW", 5.0))
PSI_AIMD_HIGH_THRESHOLD  = float(os.getenv("HECF_PSI_AIMD_HIGH", 15.0))
PSI_AIMD_THROTTLE_HIGH   = float(os.getenv("HECF_PSI_AIMD_THROTTLE_HIGH", 0.15))
PSI_AIMD_MIN_CORES       = float(os.getenv("HECF_PSI_AIMD_MIN_CORES", 0.80))
PSI_AIMD_MAX_CORES       = float(os.getenv("HECF_PSI_AIMD_MAX_CORES", 0.95))
PSI_AIMD_GUARDRAIL_CORES = float(os.getenv("HECF_PSI_AIMD_GUARDRAIL_CORES", 0.80))

# === Dynamic Core Consolidation (cgroups v2 cpuset.cpus — Intel C6/C7 Deep Sleep) ===
CORE_CONSOLIDATION_ENABLED       = os.getenv("HECF_CORE_CONSOLIDATION", "true").lower() == "true"
CORE_CONSOLIDATION_EMA_THRESHOLD = float(os.getenv("HECF_CONSOLIDATION_EMA_THRESHOLD", 60.0))
CORE_CONSOLIDATION_PIN_CPUS      = os.getenv("HECF_CONSOLIDATION_PIN_CPUS", "0")

# === O(1) P2 Online Quantile Estimator (Jain & Chlamtac 1985) ===
USE_P2_QUANTILE          = os.getenv("HECF_USE_P2_QUANTILE", "false").lower() == "true"

# === Memory Soft-Brake (Gap #9) ===
MEMORY_HIGH_RATIO        = float(os.getenv("HECF_MEMORY_HIGH_RATIO", 0.85))

# === Energy Estimation (Additive CPU + RAM Model) ===
# Ref: Jarus et al. (2014) for CPU; Kansal et al. (Joulemeter) & CNCF Kepler for DRAM
P_IDLE_WATTS             = float(os.getenv("HECF_P_IDLE_WATTS", 15.0))
P_MAX_WATTS              = float(os.getenv("HECF_P_MAX_WATTS", 54.0))
P_DRAM_WATTS_PER_GB      = float(os.getenv("HECF_P_DRAM_WATTS_PER_GB", 0.38))

# === EMA Pre-Warning (Layer 3C → 3A integration) ===
# When EMA prediction is within this margin of the guardrail threshold,
# the effective threshold is lowered to trigger earlier.
# PRD §4.1 Layer 3C: "fine-tune Guardrail threshold sensitivity ahead of time"
PRE_WARNING_MARGIN       = float(os.getenv("HECF_PRE_WARNING_MARGIN", 5.0))

# === Pre-emptive Scale-Up Bounds (Layer 3 → 4 arbitration) ===
# Prevents PREEMPTIVE_SCALEUP from starving Tier 1 (AGGRESSIVE) / Tier 2 (BALANCED).
# Requires rising-edge derivative (0.5 < dEMA/dt <= 5.0), max 2 consecutive cycles, plus cooldown.
PREEMPTIVE_MAX_CYCLES      = int(os.getenv("HECF_PREEMPTIVE_MAX_CYCLES", 2))
PREEMPTIVE_COOLDOWN_CYCLES = int(os.getenv("HECF_PREEMPTIVE_COOLDOWN_CYCLES", 3))
PREEMPTIVE_DERIV_MIN       = float(os.getenv("HECF_PREEMPTIVE_DERIV_MIN", 0.5))
PREEMPTIVE_DERIV_MAX       = float(os.getenv("HECF_PREEMPTIVE_DERIV_MAX", 5.0))

# === Container Shaping (Layer 4) ===
CPU_PERIOD               = 100000
STATIC_CAP_CPU_PERCENT   = float(os.getenv("HECF_STATIC_CAP_CPU_PERCENT", 80.0))
STATIC_CAP_QUOTA         = int((STATIC_CAP_CPU_PERCENT / 100.0) * CPU_PERIOD)

# Precomputed microsecond limits based on general heuristics or host capacity:
# Using same ratio pattern from previous implementation for tiers, but can be dynamic.
CPU_QUOTA_GUARDRAIL      = 80000   # 0.8 core (relaxed from 0.5)
CPU_QUOTA_AGGRESSIVE     = 80000   # 0.8 core (relaxed from 0.75)
CPU_QUOTA_BALANCED       = 90000   # 0.9 core
CPU_QUOTA_SOFT           = -1      # Unlimited

# === Memory Shaping (Layer 4, PRD §4.1 — --memory, --memory-swap) ===
# Ratio of host RAM to cap per non-priority container under Guardrail/Aggressive
MEM_CAP_GUARDRAIL_RATIO  = float(os.getenv("HECF_MEM_CAP_GUARDRAIL", 0.70))
MEM_CAP_AGGRESSIVE_RATIO = float(os.getenv("HECF_MEM_CAP_AGGRESSIVE", 0.80))

# === Monitor Resilience ===
MONITOR_RETRY_COUNT      = int(os.getenv("HECF_MONITOR_RETRY", 1))
MONITOR_RETRY_DELAY_MS   = int(os.getenv("HECF_MONITOR_RETRY_DELAY_MS", 100))

# ============================================================================
# Security & Micro-Freezing Extension (architecture.md §10, prd.md §12)
# All disabled by default — core system stays untouched unless explicitly enabled.
# ============================================================================

# === Security Gate Toggle ===
SECURITY_ENABLED         = os.getenv("HECF_SECURITY_ENABLED", "true").lower() == "true"

# === Micro-Freezing (Layer 4 ext, §10.5/§10.8) ===
MICRO_FREEZE_ENABLED     = os.getenv("HECF_MICRO_FREEZE_ENABLED", "true").lower() == "true"
MICRO_FREEZE_IDLE_TRIGGER_S  = float(os.getenv("HECF_MICRO_FREEZE_IDLE_S", 0.8))
MICRO_FREEZE_MAX_DURATION_MS = float(os.getenv("HECF_MICRO_FREEZE_MAX_MS", 1000.0))
# Timer mode:
#   - "pulsed"      (default): SLA-safe duty-cycle freeze (400ms frozen / 100ms awake = 80% idle freeze,
#                              worst-case wakeup delay <= 400ms < 500ms SLA)
#   - "async_timer"          : single-shot non-blocking threading.Timer thaw at max_freeze_duration_ms
#   - "tick_based"           : thaw evaluated only on the main polling tick
MICRO_FREEZE_TIMER_MODE      = os.getenv("HECF_MICRO_FREEZE_TIMER_MODE", "pulsed").lower()
MICRO_FREEZE_PULSE_FREEZE_MS = float(os.getenv("HECF_PULSE_FREEZE_MS", 400.0))
MICRO_FREEZE_PULSE_THAW_MS   = float(os.getenv("HECF_PULSE_THAW_MS", 100.0))

# === TCP Backlog (Layer 4 ext, §10.5) ===
SOMAXCONN_MIN_HEADROOM   = int(os.getenv("HECF_SOMAXCONN_MIN", 4096))

# === Conntrack Pre-flight (Gap #17) ===
CONNTRACK_MIN            = int(os.getenv("HECF_CONNTRACK_MIN", 65536))

# === DDoS Filter (Layer 2 ext, §10.3) ===
DDOS_PACKET_RATE_THRESHOLD = float(os.getenv("HECF_DDOS_RATE_THRESHOLD", 1000.0))

# === Image Signing (Layer 1 ext, §10.2) ===
IMAGE_SIGNING_REQUIRED   = os.getenv("HECF_IMAGE_SIGNING_REQUIRED", "false").lower() == "true"

# === Encryption Mode (Layer 3 ext, §10.4) ===
ENCRYPTION_MODE          = os.getenv("HECF_ENCRYPTION_MODE", "none")

# === Excluded Containers (Hardcoded — NEVER managed by HECF on any server) ===
# RULE: Keep this list MINIMAL and UNIVERSAL.
# Do NOT add app-specific container names here — use targets.json (UI) for that.
# This list is the last line of defense that cannot be overridden by the UI.
EXCLUDED_CONTAINERS = [
    # HECF itself — managing itself would cause a control loop
    "hecf",
    "hecf-dashboard",
    # Network tunnels & VPN — freezing these kills ALL external access (causes 524)
    "cloudflared",
    "cloudflared-tunnel",
    "tailscale",
    "tailscaled",
    "wireguard",
]

# === Critical Port Auto-Exclusion (Runtime Detection in profiler.py) ===
# If a running container BINDS one of these ports (internal container port),
# it is automatically EXCLUDED from HECF management — no user override possible.
# Rationale: these services crash or corrupt data if CPU/memory is throttled.
CRITICAL_PORTS_EXCLUDE = {
    # --- Databases (data corruption risk under throttling) ---
    3306:  "MySQL / MariaDB",
    5432:  "PostgreSQL",
    6379:  "Redis",
    27017: "MongoDB",
    27018: "MongoDB (shard)",
    5984:  "CouchDB",
    9200:  "Elasticsearch HTTP",
    9300:  "Elasticsearch cluster",
    5672:  "RabbitMQ AMQP",
    15672: "RabbitMQ Management",
    2181:  "ZooKeeper",
    # --- Container runtime / orchestration API ---
    2376:  "Docker TLS API",
    2377:  "Docker Swarm manager",
    # --- SSH / Remote management ---
    22:    "SSH",
    2222:  "SSH alternate",
    2206:  "SSH alternate",
    # --- VPN / Overlay networks ---
    1194:  "OpenVPN",
    51820: "WireGuard",
    500:   "IKEv2 / IPSec",
}

# === Critical Port Auto-Priority (Runtime Detection in profiler.py) ===
# If a running container BINDS one of these ports, it is auto-tagged priority=high
# (protected from hard caps & freezing) but still VISIBLE in the UI Managed panel.
# The user CAN add it to the whitelist, but it will never be frozen.
CRITICAL_PORTS_PRIORITY = {
    80:   "HTTP",
    443:  "HTTPS",
    8080: "HTTP alternate",
    8443: "HTTPS alternate",
    53:   "DNS",
    123:  "NTP",
}

# === Network-Infra Auto-Priority Patterns (image/name matching, Gap #15) ===
NETWORK_INFRA_PATTERNS   = ["nginx", "caddy", "traefik", "cloudflared",
                            "coredns", "haproxy", "envoy", "tailscale", "tailscaled"]

# Mode selection (default_docker, static_cap, reactive_only, full_hecf)
MODE = os.getenv("HECF_MODE", "full_hecf")
DRY_RUN = os.getenv("HECF_DRY_RUN", "False").lower() == "true"
STRICT_WHITELIST_MODE = os.getenv("HECF_STRICT_WHITELIST", "false").lower() == "true"