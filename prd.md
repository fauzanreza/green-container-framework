# Product Requirements Document (PRD)

## Hybrid Energy-Aware Container Framework (HECF)

**Status:** Final — Aligned to `PROPOSAL_THESIS_203012510019_V3`.
**Companion document:** `architecture.md` (Technical Design).

---

### 1. Project Overview & Philosophy

The **Hybrid Energy-Aware Container Framework (HECF)** is an adaptive, lightweight
Docker-native container management system. It is designed to operate efficiently in
resource-constrained environments, reducing unnecessary energy consumption while
preserving web-service latency and reliability — without the operational overhead
of heavy orchestrators like Kubernetes or Docker Swarm.

HECF's core scientific contribution is a **closed-loop control system (MAPE-K)**
that solves a well-documented trade-off in the literature: aggressive energy-saving
algorithms degrade latency/SLA, while latency-first systems waste energy. HECF
intervenes **preventively** (via EMA-driven trend detection) and **reactively**
(via the Guardrail), aiming to hold four core metrics — CPU Utilization, RAM Usage,
Energy Consumption, and Web Latency — in balance simultaneously, on a single host,
with no container migration.

---

### 2. Target Environment

- **Hardware:** resource-constrained servers, 1–4 vCPU / 1–4 GB RAM — covering
  VPS, UMKM/small-business servers, campus labs, and edge devices.
- **Minimum experimental hardware:** ≥2 cores @ ≥1.5GHz, ≥4GB RAM, ≥20GB storage.
  Constrained scenarios simulated via CPU pinning + cgroups limits:
  - Scenario 1: 1 vCPU / 1 GB RAM (entry-level VPS profile)
  - Scenario 2: 2 vCPU / 2 GB RAM (edge/IoT gateway profile)
- **OS:** Linux, kernel `≥ 5.10`, **cgroups v2** unified hierarchy required.
  Validated on Ubuntu Server LTS; targets Rocky Linux 9 for production home-server
  deployment.
- **Dependencies:** Python 3, `numpy`, `docker` SDK, `requests`, `locust`, `Flask`.
  No Kubernetes, Docker Swarm, Podman, or standalone containerd.

---

### 3. Objectives & Goals

Directly tied to the two Research Questions:

- **RQ1 — Design & build:** design and implement an energy-aware, lightweight
  container management framework that runs autonomously on low-spec servers without
  additional orchestration tooling.
- **RQ2 — Evaluate impact:** empirically evaluate the framework's effect on server
  resource-usage efficiency, energy consumption, and web service quality, compared
  to Docker's default resource management.

Concretely:

- **Energy Efficiency:** reduce energy consumption via real-time, preventive resource
  shaping — **target 10–20% reduction** vs. Default Docker baseline.
- **Zero Heavy-ML Overhead:** perform prediction/classification without any ML/DL
  library.
- **Stability under Spikes:** prevent server hang/OOM during traffic spikes via the
  Guardrail and Tier Detector.
- **SLA Preservation:** P95 latency stable **under 500ms**, framework overhead
  consistently **<5%** of total server capacity.
- **Idle Energy Savings:** via Micro-Freezing, achieve additional energy reduction
  during container idle windows beyond what vertical cgroups scaling provides.

---

### 4. Core Features & Functional Requirements

#### 4.1 4-Layer Adaptive Architecture

Full technical spec: `architecture.md` §3.

- **Layer 1: Environment Profiler**
  - Auto-detects host CPU/RAM capacity at init via `/proc/cpuinfo`, `/proc/meminfo`.
  - Attempts to detect hardware power sensors (Intel RAPL / AMD energy counters) for
    real-time electrical measurement (see §4.2).
  - Cold-Start Fallback: forces **Tier 2 (Balanced)** until 10 samples collected
    (revised from 30 — at 30s polling, 10 samples = 5 min, ensuring fast warmup).
  - Container tagging: classifies containers as `priority` (never hard-capped) or
    `non-priority` (safe to throttle first). Managed dynamically via a `priority_map.json`
    Shared State controlled by the Dashboard UI, allowing on-the-fly updates without
    container restart (falling back to static Docker labels if undefined).
  - **Dynamic Target Management:** Layer 1 supports a UI-controlled **whitelist scope model**
    via `targets.json` (shared Docker volume, written by dashboard, read by engine):
    - **Whitelist mode**: `targets.json` contains a non-empty list of container names →
      HECF monitors and shapes **only those containers**. All other containers are fully ignored.
    - **Open mode** (default): `targets.json` is empty (`[]`) → HECF manages all
      non-excluded containers (backward-compatible).
    - Every polling cycle, the engine writes `discovered_containers.json` — a snapshot of
      all discoverable containers — which the Dashboard reads to populate the "Managed
      Containers" UI panel. No restart required to change scope.
  - **Host `/proc` Mount Verification:** validates at cold start that `/proc` is the
    host's (not the container's own) by cross-checking CPU count. Requires `pid: host`.
  - **Critical Port Auto-Exclusion & Auto-Priority:**
    - `CRITICAL_PORTS_EXCLUDE`: containers binding database ports (3306, 5432, 6379, 27017,
      27018, 5984, 9200, 9300, 5672, 15672, 2181), container runtime/orchestration (2376, 2377),
      SSH (22, 2222, 2206), or VPN (1194, 51820, 500) are automatically excluded at runtime to prevent
      data corruption or lockout.
    - `CRITICAL_PORTS_PRIORITY`: containers binding web/DNS ports (80, 443, 8080, 8443, 53, 123)
      are automatically tagged `priority=True` (shielded from hard CPU/RAM caps).
  - **Network-Infra Auto-Priority:** containers matching known proxy/DNS/tunnel image patterns
    (`nginx`, `caddy`, `traefik`, `cloudflared`, `coredns`, `haproxy`, `envoy`, `tailscale`, `tailscaled`) are force-tagged
    `priority=True` to prevent freezing/throttling network infrastructure.
  - **`nf_conntrack_max` Pre-flight:** warns if below 65536 — saturated conntrack
    drops connections regardless of cgroup settings.
  - **Universal Exclusion List:** `EXCLUDED_CONTAINERS` (`hecf`, `hecf-dashboard`, `cloudflared`, `cloudflared-tunnel`, `tailscale`, `tailscaled`, `wireguard`) ensures core framework components and critical tunnels are never throttled or frozen, regardless of whitelist settings.
  - **Strict Whitelist Mode:** `STRICT_WHITELIST_MODE` allows requiring an explicit non-empty whitelist
    before HECF manages any containers.

- **Layer 2: Monitoring Engine**
  - Reads CPU/Memory metrics **directly from cgroups v2 (cgroupfs)**, bypassing the
    Docker REST API to minimize overhead.
  - **`memory.stat` over `memory.current`:** computes `actual = memory.current -
    inactive_file` to exclude reclaimable page-cache from RAM measurement (Metric #2).
  - **Read Retry & Stale Detection:** retries cgroupfs read once after 100ms
    (`MONITOR_RETRY_COUNT=1`, `MONITOR_RETRY_DELAY_MS=100`). If still failing, returns a
    stale marker (`stale: True`) so the control loop safely skips shaping rather than acting
    on corrupted data or terminated containers.
  - **Adaptive Sampling:** 10s interval when CPU(t-1) ≥ 60% OR any container is in an emergency state
    (`GUARDRAIL` or `EDOS_FREEZE`); 30s otherwise (keeps Steady/Burst overhead ~0.22%).

- **Layer 3: Hybrid Control Engine**
  - **3A. Guardrail:** emergency throttle if CPU > effective threshold OR RAM > 90% in ≥3 of last 5
    samples.
  - **EMA Pre-Warning Margin:** If the EMA prediction trend is approaching the limit
    (`EMA ≥ 75.0%`, from `GUARDRAIL_CPU_THRESHOLD - PRE_WARNING_MARGIN 5.0%`), the effective
    CPU threshold automatically lowers to 75.0% for early alertness.
  - **Derivative Pre-emptive Trigger:** `d(EMA)/dt > 5.0` CPU-points/sample AND `EMA > 50%`
    throttles proactively before the hard threshold is reached.
  - **3B. Tier Detection:** $O(1)$ `deque(maxlen=120)` sliding window with optional $O(1)$ **P² Online Quantile Estimator** (`HECF_USE_P2_QUANTILE`); `spike_ratio = P95/P50`.
    - Cold-start fallback: forces **Tier 2 (Balanced)** for the first 10 samples.
    - Tier 1 (Aggressive): ratio > 2.0
    - Tier 2 (Balanced): 1.5 ≤ ratio ≤ 2.0
    - Tier 3 (Soft): ratio < 1.5
  - **3C. Prediction:** Fixed-alpha EMA (`alpha = 0.2`), O(1) time and memory. Fine-tunes Guardrail
    threshold sensitivity ahead of time and provides the derivative signal.
  - **Symmetric Hysteresis:** tier transitions (up or down) require 3 consecutive samples (`TIER_HYSTERESIS_SAMPLES`). Revised from asymmetric 1/5 after experiments showed slow de-escalation held throttling too long and violated the Spike SLA.
  - **PSI + Throttle-Aware AIMD Quota Controller:** combines `cpu.pressure` (`some avg10`) and `cpu.stat` `throttled_ratio` (`Δthrottled_usec / Δtime_usec`) to shift the Energy–Latency Pareto frontier — expanding quota rapidly (up to `0.95 core`, or `0.85 core` under hot Guardrail) whenever `throttled_ratio > 0.15` or `PSI > 15.0` to keep P95 < 500 ms and match/beat `reactive_only` latency, while holding a non-starving `0.80 core` floor so Steady/Burst phases incur zero unnecessary throttling.
  - **Dynamic Core Consolidation (`cpuset.cpus`):** pins low/moderate-load unthrottled non-priority containers (`EMA < 60%` & `throttled_ratio < 0.15`) to a single core (`"0"`) so idle physical cores enter Intel C6/C7 deep sleep states, restoring all host CPUs immediately under load.
  - **Pre-emptive Scale-Up (Bounded Rising-Edge):** When Guardrail is normal, `action = PREEMPTIVE_SCALEUP` releases CPU quota (`quota = -1`) **only** when `spike_ratio > 1.5` AND rising-edge `0.5 < d(EMA)/dt <= 5.0`, capped at **`PREEMPTIVE_MAX_CYCLES = 2`** consecutive cycles followed by **`PREEMPTIVE_COOLDOWN_CYCLES = 3`** so Tier 1 (`AGGRESSIVE`) and Tier 2 (`BALANCED`) are never starved.

- **Layer 4: Adaptive Resource Shaping**
  - Translates Layer 3 decisions into live cgroups v2 parameter updates (`cpu.max`,
    `memory.max`, `memory.high`, `memory.swap.max`) without container restarts.
  - Priority-aware: throttles `non-priority` containers first/harder under Tier 1; shields `priority=True` containers.
  - **CPU Minimum Floor & Validation:** enforces a safety floor of 0.2 Core (`quota ≥ 20000 µs` with period 100000 µs)
    and verifies writes with read-back validation.
  - **Micro-Freezing:** when a non-priority container is idle (no inbound requests)
    for ≥0.8 seconds, Layer 4 writes `cgroup.freeze = 1` to drop CPU usage to exactly
    **0%** while keeping the container resident in RAM, and triggers `memory.reclaim` (kernel ≥ 6.1) to free page cache. On the next request, the
    container thaws in **<1ms**. Hard cap: 1000ms per freeze cycle, configurable via `MICRO_FREEZE_TIMER_MODE` (`"async_timer"` default for non-blocking sub-second `threading.Timer` precision thaw so episodes never accumulate ~30s across polling ticks, or `"tick_based"`), backed by the `WatchdogThaw` background thread.
    Uses **Hybrid Event-Driven + CPU-Idle Detection** (`cgroup.events populated 0` or `cpu_percent ≤ 1.0%` after `idle_trigger_seconds`),
    ensuring persistent web worker processes (`uvicorn`) can still be micro-frozen during silent windows while eliminating false-idle triggers.
  - **zram-as-swap + `memory.swap.max`:** verifies zram-backed swap at cold start;
    sets `memory.swap.max` to allow compressed swap (or 0 if no zram) to prevent
    uncontrolled disk thrashing.
  - **`memory.high` Soft-Brake:** writes `memory.high = 0.85 × memory.max` as a
    kernel soft-throttle point before the hard OOM boundary, giving the Guardrail
    time to react.
  - **TCP Backlog Verification:** at cold start, confirms the host's `somaxconn`
    value provides enough headroom to queue inbound packets during a freeze window
    without dropping connections (default min headroom 4096). Extended to also check app-level listen backlog
    via `/proc/<pid>/net/tcp`.

#### 4.2 Energy Estimation — Hybrid Hardware/Software Model

HECF uses a tiered approach to produce the most accurate energy data possible for
the deployment environment:

- **Hardware-True Mode (bare-metal):** if Layer 1 detects Intel RAPL (`/sys/class/powercap/intel-rapl:0/energy_uj` or `/sys/class/powercap/intel-rapl/intel-rapl:0/energy_uj`) or AMD energy
  counters, the estimator reads real Joules from the motherboard and uses
  **Proportional Power Apportionment** to attribute power per container based on
  CPU usage share (`Total_HW_Watts × (Container_CPU% / Total_CPU_Capacity)`), plus active container memory footprint ($P_{\text{dram}}$), without overriding low/idle readings back to software `p_idle`.

- **Software Estimation Mode (cloud VPS / virtualized):** if hardware sensors are
  blocked, uses an **Additive Multi-Component Model** accounting for both CPU compute
  and active DRAM footprint (Jarus et al., 2014 for CPU + Kansal et al. / CNCF Kepler for DRAM):

  ```text
  P_total(t) = P_cpu(t) + P_dram(t)
  P_cpu(t)   = P_idle + (P_max - P_idle) × CPU_utilization(t)
  P_dram(t)  = RAM_used_GB(t) × C_dram
  ```

  Where $C_{\text{dram}} = 0.38\text{ W/GB}$ (Micron / JEDEC standard for DDR3/DDR4) and
  `P_idle` and `P_max` are dynamically computed from the host's physical CPU core
  count (`cpu_count × 3.75W` and `cpu_count × 13.5W` respectively), making the
  model self-calibrating for the actual hardware environment.

- **Micro-Frozen Container Power:** When a container is micro-frozen (`is_frozen=True`),
  in Hardware-True Mode its CPU share drops to `0.0` (leaving only $P_{\text{dram}}(t)$ while physical package watt savings are captured by RAPL); in Software Fallback Mode, the estimator returns `p_idle + P_dram(t)` as the container baseline footprint (CPU is idle, but allocated DRAM continues to require active refresh and retention power), avoiding zero-value anomalies
  that can disrupt dataset processing in environments without physical power sensors.

- **Output:** Joule and kWh only. **No carbon/CO2e conversion of any kind** —
  explicitly removed from scope (proposal §1.6).

#### 4.3 Framework Overhead Tracking

HECF measures and reports its **own** CPU/RAM consumption directly from its own cgroup v2 (`cpu.stat` `usage_usec` normalized across total host logical cores `cpu_count`, and `memory.current`) as a first-class metric
("Framework Overhead"), separate from the containers it manages. Target: **<5%** of
total server capacity. Required to validate Hypothesis H2 and answer RQ1.

#### 4.4 Real-time Metrics Dashboard & OWASP Security

- **Production-grade Gunicorn server** (1 worker × 2 threads, port 8092, bound to **`127.0.0.1`** by default behind a TLS reverse proxy / VPN) reading the last ~200 rows of `metrics.csv` via tail-read.
- **OWASP Authentication, RBAC, TOTP MFA & Audit Trail (`framework/dashboard_auth.py` + Browser UI):**
  - Read-only telemetry endpoints by default (`viewer` role / `HECF_DASHBOARD_PUBLIC_READ=true`).
  - Mutating endpoints (`POST /api/targets`, `/api/toggle`, `/api/priorities`, `/api/mode`) require `admin` role + **RFC 6238 TOTP MFA** (with single-use replay protection), PBKDF2-SHA256 password hashing, brute-force temporary lockout (`429` + `Retry-After`), `HttpOnly; SameSite=Strict` cookies + Bearer tokens, OWASP secure headers, and structured JSONL audit logging (`dashboard_audit.log`).
  - Integrated Browser UI modals for **Admin Login + 6-digit TOTP MFA** and **Audit Log Viewer**.
- Visualizes exactly the **5 evaluation metrics** defined in §9.
- No historical database; live aggregation from `metrics.csv` only.
- Container action states visible in the tracking table (e.g., MICRO_FREEZE,
  GUARDRAIL, AGGRESSIVE, BALANCED, SOFT).
- **Managed Containers Panel**: card-based UI panel for controlling HECF's optimization
  scope at runtime:
  - Reads `discovered_containers.json` (written by HECF engine) to list all available containers.
  - Green cards = in the managed whitelist (`targets.json`). Click to **remove** from HECF scope.
  - Grey cards = available but unmanaged. Click to **add** to HECF scope.
  - Mode badge: ⚡ All Containers (open mode) or ✅ Whitelist (N selected).
  - Changes take effect within one polling cycle (≤30s), with no restart.

#### 4.5 Operation Modes for Baseline Comparison

Runtime-selectable mode via environment variable:

| Mode | Behavior | Purpose |
| --- | --- | --- |
| `default_docker` | Observes only, no shaping | Absolute baseline (Condition A) |
| `static_cap` | Fixed hard CPU cap (80%), no adaptive logic | Isolates value of adaptive control |
| `reactive_only` | Only Layer 3A (Guardrail) active | Isolates Tier Detection + EMA contribution |
| `full_hecf` | All 4 layers + Micro-Freezing active | The proposed system (Condition B) |

---

### 5. Non-Functional Requirements

- **Strict Library Constraints:** MUST NOT use Pandas, Scikit-Learn, PyTorch, or
  TensorFlow. Computation must be standard library + NumPy only. No ARIMA, ETS, or
  PROPHET-style forecasting.
- **Least-Privilege Isolation (CIS Docker Benchmark v1.8.0):** HECF runs **without `--privileged`**, using `cap_drop: [ALL]`, minimum Linux capabilities (`DAC_OVERRIDE`, `SYS_RESOURCE`, `SYS_PTRACE`), `no-new-privileges:true`, and restricted mounts (`/var/run/docker.sock`, `/sys/fs/cgroup:rw`, `/sys/class/powercap:ro`). Dashboard binds to `127.0.0.1:8092` by default.
- **Configurability:** all thresholds, window sizes, and constants centralized in
  `config.py` and independently overridable at runtime for the ±20% sensitivity sweep.
- **No environmental/carbon claims** anywhere in code, UI, logs, or docs.
- **Minimal footprint:** HECF's framework overhead must not exceed 5% of total server
  capacity under any measured condition.

---

### 6. Research Alignment

| Research Gap | Problem with Existing Solutions | How HECF Closes It |
| --- | --- | --- |
| G1 — Overhead & monitoring paradox | Heavy orchestrators (K8s/Swarm) or ML-based control; heavy monitoring stacks (ELK/Zipkin) consume the same RAM/energy they try to save | O(1) EMA, Adaptive Sampling, direct cgroupfs reads, <5% overhead target, only 5 tracked metrics |
| G2 — Migration dependence | Nearly all reviewed literature saves energy via consolidation/migration across physical hosts | HECF is 100% local vertical scaling via cgroups + Micro-Freezing; no migration, works on single-host VPS |
| G3 — Energy vs. latency trade-off | Aggressive energy saving (e.g., Xu & Buyya: 44% energy saved, latency 174ms→425ms) wreck SLA | Guardrail + Tier Detection + proactive EMA + Micro-Freezing aim to cut energy without breaching P95 <500ms |

| Hypothesis | Statement | Validated by |
| --- | --- | --- |
| H1 | HECF produces more stable resource usage and lower energy consumption than default Docker, under identical workload | Metrics 1–3 (CPU, RAM, Energy); paired t-test/Wilcoxon, Cohen's d, 95% CI |
| H2 | HECF does not degrade web service quality, and the framework's own overhead is not significant | Metrics 4–5 (Latency, Framework Overhead); paired comparison, 95% CI |

---

### 7. Testing & Validation Workloads

- **HttpArena:** **Baseline** category only — 3 workload types: JSON Processing,
  Static Files, Async DB (all as Docker containers).
- **Locust:** 4 traffic intensity profiles:
  - Low: 10–20% peak CPU
  - Medium: 40–60%
  - High: 70–85%
  - Spike: 90–100% burst, then drop to <30%
- **Baseline comparators:**
  1. Default Docker (no dynamic limitation) — absolute baseline
  2. Static Resource Allocation (fixed 80% CPU hard cap)
  3. Reactive Threshold-based System (Guardrail only, no Tier Detection/EMA)

---

### 8. Experimental Design Requirements

- **Independent variable:** resource management condition — Condition A (Default
  Docker) vs. Condition B (HECF active), plus 2 additional baselines for ablation.
- **Dependent variables (5 metrics, see §9):** CPU Utilization, Memory/RAM Usage,
  Energy Consumption, Web Latency (SLA), Framework Overhead.
- **Controlled variables:** identical hardware, OS, Docker Engine version, workload
  type/volume, and experiment duration across all runs.
- **Duration/replication & Three-Stage Experimental Roadmap (Total 49.6 Hours):**
  1. **Stage A — Pilot Study (Completed, 72 runs / 24 hours):** 20 minutes per run (5-minute warm-up excluded, 15-minute steady-state evaluation), replicated 3× across `2 conditions × 3 HttpArena workload types × 4 load levels = 72 executions` (`experiments/run_experiment.py`). Served to diagnose initial open-mode and load-generation bottlenecks.
  2. **Stage B — Proof-of-Concept / PoC (24 runs / 6.4 hours):** Randomized Complete Block Design (RCBD) of `4 modes (default_docker, static_cap, reactive_only, full_hecf) × 6 blocks = 24 runs` on `bench-json` (`targets.json = ["bench-json"]`), 16 minutes per run (4m Idle, 4m Steady, 4m Microburst, 4m Overload via headless Locust) with pre-run manipulation checks (`scripts/run_experiment_24runs.sh`). $n = 6$ blocks provides the minimum statistical power for a two-sided Paired Wilcoxon test to reach $p = 0.03125 < 0.05$.
  3. **Stage B+ — Main Experiment (72 runs / 19.2 hours):** Executed only after Stage B passes Gate 2 verification (Guardrail, Tier 1, Micro-Freeze triggers, RAPL delta $\ge 2\text{ W}$, overhead $< 5\%$, zero failure, Wilcoxon $p < 0.05$). Runs `4 modes × 6 blocks × 3 replications = 72 runs` (`REPLICATIONS=3 ./scripts/run_experiment_24runs.sh`) to establish stable Cohen's $d$ and 95% CI for primary H1 & H2 claims.
  4. **Stage C — Open-Loop Fixed-RPS, Multi-Workload & Scenario 2 (`scripts/run_stage_c_experiment.sh`, `STAGE_C_DEPLOYMENT_CHECKLIST.md`):** Adds open-loop `constant_throughput()` arrival rate (eliminating RPS confounding for `E_req_mJ`), multi-workload sharp bursts (`WORKLOAD_TYPE=all`), `static_cap` sweep (`50%`, `60%`, `80%`), `listen(2)` accept-queue stress test (`scripts/test_accept_queue_freeze.py`), and Scenario 2 (`2 vCPU / 2 GB RAM`, `>= 12` blocks) + VPS/Raspberry Pi validation checklist.
- **External Literature Comparator:** **BrownoutCon** (Klein et al.) — used as a directional/ratio comparator (saved 44% energy by deactivating optional containers in a Docker Swarm cluster, but degraded mean response time by $2.4\times$).

---

### 9. Metrics Specification (5 total — authoritative list)

| # | Metric | Unit | Hypothesis | RQ |
| --- | --- | --- | --- | --- |
| 1 | CPU Utilization | % / cgroups limit | H1 | RQ2 |
| 2 | Memory/RAM Usage | MB/GB | H1 | RQ2 |
| 3 | Energy Consumption | Joule / kWh (hybrid HW/SW model, no carbon) | H1 | RQ2 |
| 4 | Web Latency (SLA) | ms (P95) / average response time | H2 | RQ2 |
| 5 | Framework Overhead | % CPU & RAM consumed by HECF itself | H2 | RQ1 |

No 6th metric and no carbon/environmental metric.

---

### 10. Statistical Analysis Requirements

All analysis at significance level α = 0.05:

- **Preprocessing:** IQR-based outlier removal, cross-scenario normalization,
  per-period aggregation, descriptive stats (mean, median, SD, P95, P50, variance).
- **Normality check:** Shapiro-Wilk.
- **Comparison test:** paired t-test (if normal) or Wilcoxon signed-rank (if not).
- **Effect size:** Cohen's d.
- **Confidence interval:** 95% CI reported for all 5 core metrics.
- **Energy-Latency Product:** `ELP = Energy(kWh) × Latency_p95(ms)` per scenario;
  HECF is considered effective if its ELP is lower than the baseline.
- **Sensitivity analysis:** sweep `GUARDRAIL_CPU_THRESHOLD`, tier ratios (1.5/2.0),
  `EMA_ALPHA`, and `TIER_WINDOW` at ±20%; report as heatmap/contour table.

---

### 11. Explicit Out-of-Scope

- Kubernetes, Docker Swarm, Podman, or any multi-host orchestration.
- Container migration between physical hosts.
- Carbon/CO2e emission estimation or environmental-impact analysis of any kind.
- Any ML/DL library (Pandas, Scikit-Learn, PyTorch, TensorFlow) or ML-based
  forecasting (ARIMA, ETS, PROPHET).
- More than 5 tracked evaluation metrics.
- Adaptive/variable EMA alpha (fixed at 0.2 per the final proposal).
- Physical power-meter hardware integration (software estimation fallback is used
  when hardware sensors are unavailable).

---

## Appendix A — Safenet Features (Hidden, Not Evaluated in Thesis)

> These features are **fully implemented and silently running** but are intentionally
> excluded from the main thesis scope, dashboard UI, and formal evaluation.
> They exist as a safety-net for the defense — ready to demonstrate if an examiner
> raises questions about security hardening or extended energy savings.

| # | Feature | File | Purpose |
| --- | --- | --- | --- |
| 1 | EDoS / IDS-IPS Protection | `framework/security/ddos_filter.py` | Separates DDoS attack traffic from real workload before Layer 3 analysis. |
| 1 | Anti-EDoS Logic | `framework/security/edos_guard.py` | Freezes containers under attack instead of passive throttling (avoids weaponizing HECF's own caps). |
| 2 | eBPF Runtime Introspection | `framework/security/ebpf_sensor.py` | Kernel-level syscall and I/O tracking per container. Detects malware activity invisible to cgroupfs. |
| 2 | Sandbox Isolation | `framework/security/sandbox_isolator.py` | Immediately freezes containers flagged with anomalous behavior via `cgroup.freeze`. |
| 3 | Co-resident Attack Protection | `framework/security/coresident_placement.py` | Heuristic placement to separate high-risk from sensitive tenants on multi-tenant hosts. |
| 4 | Trusted Image Signing | `framework/security/image_signer.py` | Verifies container image signatures at cold start. Blocks backdoored images before runtime. |
| 4 | Minimum Privilege Guard | `framework/security/privilege_guard.py` | Flags non-priority containers requesting `--privileged` mode at cold start. |
| 5 | Encryption Cost Calculator | `framework/security/encryption_calc.py` | Estimates hybrid encryption (AES-RSA / AES-ECC) CPU cost before inter-container transfers. |
| 6 | Watchdog Auto-Thaw | `framework/security/watchdog_thaw.py` | Monitors `cgroup.freeze` state; force-thaws containers stuck frozen beyond `2× max_duration`. |
| 7 | Duty-Cycle Freeze | `framework/security/duty_cycle_freezer.py` | Rapid on/off freeze cycles for active non-priority containers under Tier 1 (defense, not energy metric). |
| 8 | I/O Bandwidth Isolation | `framework/security/io_limiter.py` | Writes `io.max` to cap per-container disk I/O bandwidth. Outside 5 tracked metrics. |
| 9 | Network Bandwidth Isolation | `framework/security/net_limiter.py` | Uses `tc` to cap per-container egress bandwidth. Outside 5 tracked metrics. |
| 10 | Process Bomb Protection | `framework/security/pids_limiter.py` | Writes `pids.max` per non-priority container at cold start. Prevents fork-bomb DoS. |
| 11 | Zombie Healer (Auto-Recovery) | `framework/security/zombie_healer.py` | Detects silent OOM crashes and Event Loop deadlocks via TCP/cgroups polling, automatically restarting the container. |

All modules (#1–11) are unit-tested in `tests/test_security.py` and enabled via
`SECURITY_ENABLED = True` in `framework/config.py`.

---

## Extended Vision (Discussed, Not Implemented)

> The following concept was explored during design but is **not implemented in
> code**. Documented as a future research direction — distinct from Appendix A
> where all features have working code.

**CRIU Checkpoint + zRAM Snapshot + eBPF Zero-Window Proxy:** escalate idle
containers beyond Micro-Freezing to full memory checkpoint. Not implemented
because: (1) CRIU is outside stdlib+NumPy constraint, (2) zero-window is
unreliable behind cloud NAT, (3) checkpoint/restore takes 1–3s vs <1ms thaw,
(4) would require metrics outside §9. Recommended as standalone follow-up study.

---

## Assumptions & Limitations

| # | Assumption / Limitation | Mitigation |
| --- | --- | --- |
| 1 | No active health-check proxy in front of non-priority containers. Freeze cycle 500–1000ms can trigger flapping with health-check intervals < 1s. | Tag such containers `hecf.priority=high` to exempt from freezing. Experimental setup uses direct Locust→container traffic only. |
| 2 | Single-host, no container migration (§11). | By design — targets environments where orchestrator overhead exceeds savings. |
| 3 | cgroups v2 unified hierarchy required (kernel ≥5.10). | Hard requirement documented in §2 and §5. |
| 4 | Micro-Freeze thaw without eBPF is polling-based (10–30s). Production apps may see up to 30s cold response on first post-idle request. | Use the Dashboard "Managed Containers" panel — add only experiment/benchmark containers (`bench-json`) to the whitelist. Never add live production apps unless eBPF is available on the host. |
