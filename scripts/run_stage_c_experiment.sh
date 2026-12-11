#!/usr/bin/env bash
# ==============================================================================
# HECF Stage C — Open-Loop Fixed-RPS, Multi-Workload Burst, Static-Cap Sweep,
# and Scenario 2 (2 vCPU / 2 GB RAM, >= 12 Blocks) RCBD Experiment Runner
# ==============================================================================
# Fitur Stage C:
#   1. Open-loop constant arrival rate (LOAD_MODE=open_loop, TARGET_RPS=200)
#      agar RPS seragam lintas mode dan E_req (mJ/req) bebas confounding throughput.
#   2. Multi-workload HttpArena (WORKLOAD_TYPE=all: JSON + Static + Async DB)
#      dengan pola burst tajam tak terduga (Idle -> Steady -> Sharp Burst -> Overload).
#   3. Sweep static_cap pada 50%, 60%, dan 80% (STATIC_CAP_SWEEP="50 60 80").
#   4. Scenario 2 RCBD default: BLOCKS=12 (2 vCPU / 2 GB RAM container profile).
# ==============================================================================

set -euo pipefail

BLOCKS="${BLOCKS:-12}"
REPLICATIONS="${REPLICATIONS:-1}"
PHASE_DUR="${PHASE_DURATION:-4m}"
LOAD_MODE="${LOAD_MODE:-open_loop}"
TARGET_RPS="${TARGET_RPS:-200}"
WORKLOAD_TYPE="${WORKLOAD_TYPE:-all}"
STATIC_CAP_SWEEP="${STATIC_CAP_SWEEP:-50 60 80}"
SCENARIO_PROFILE="${SCENARIO_PROFILE:-scenario2_2vcpu_2gb}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
GCF_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
cd "$GCF_DIR"

if [ -f "$GCF_DIR/../portfolio-app/docker-compose.yml" ]; then
    COMPOSE_FILE="$GCF_DIR/../portfolio-app/docker-compose.yml"
else
    COMPOSE_FILE="$GCF_DIR/docker-compose.yml"
fi

SESSION_TS="$(date +%Y%m%d_%H%M%S)"
RESULTS_DIR="$GCF_DIR/experiment_results/session_stage_C_${SCENARIO_PROFILE}_${SESSION_TS}"
mkdir -p "$RESULTS_DIR"
SUMMARY_CSV="$RESULTS_DIR/summary_all_runs.csv"

echo "rep,block,run_idx,mode,static_cap_pct,load_mode,target_rps,workload,rapl_start_uj,rapl_end_uj,rapl_pkg_kwh,target_kwh,mean_rt_ms,p95_rt_ms,max_rt_ms,rps,fail_count,overhead_cpu_pct,freeze_sec,nr_throttled_delta,guardrail_triggers,tier1_triggers,microfreeze_triggers" > "$SUMMARY_CSV"

# Build mode list including static_cap sweep (50%, 60%, 80%)
MODE_SPECS=("default_docker:80" "reactive_only:80" "full_hecf:80")
for cap in $STATIC_CAP_SWEEP; do
    MODE_SPECS+=("static_cap:${cap}")
done

TARGET="bench-json"

read_rapl() {
    docker exec hecf cat /sys/class/powercap/intel-rapl:0/energy_uj 2>/dev/null \
        || docker exec hecf cat /sys/class/powercap/intel-rapl/intel-rapl:0/energy_uj 2>/dev/null \
        || cat /sys/class/powercap/intel-rapl:0/energy_uj 2>/dev/null \
        || echo "0"
}

read_rapl_max_range() {
    docker exec hecf cat /sys/class/powercap/intel-rapl:0/max_energy_range_uj 2>/dev/null \
        || docker exec hecf cat /sys/class/powercap/intel-rapl/intel-rapl:0/max_energy_range_uj 2>/dev/null \
        || cat /sys/class/powercap/intel-rapl:0/max_energy_range_uj 2>/dev/null \
        || echo "65536000000"
}

read_nr_throttled() {
    local cid
    cid=$(docker inspect -f '{{.Id}}' "$TARGET" 2>/dev/null || echo "")
    local cg="/sys/fs/cgroup/system.slice/docker-${cid}.scope/cpu.stat"
    if [ -n "$cid" ] && [ -f "$cg" ]; then
        awk '/nr_throttled/ {print $2}' "$cg"
    else
        echo "0"
    fi
}

apply_scenario2_limits() {
    # Reset cpuset.cpus + cpu.max + cgroup.freeze before each run so previous full_hecf pinning never leaks
    local cid
    cid=$(docker inspect -f '{{.Id}}' "$TARGET" 2>/dev/null || echo "")
    if [ -n "$cid" ]; then
        local cg="/sys/fs/cgroup/system.slice/docker-${cid}.scope"
        local max_cpu=$(( $(nproc 2>/dev/null || echo 4) - 1 ))
        docker exec hecf sh -c "echo 'max 100000' > $cg/cpu.max" 2>/dev/null || true
        docker exec hecf sh -c "echo '0' > $cg/cgroup.freeze" 2>/dev/null || true
        docker exec hecf sh -c "echo '0-${max_cpu}' > $cg/cpuset.cpus" 2>/dev/null || true
    fi
    # Enforce Scenario 2 host-constrained envelope (2 vCPU / 2 GB RAM) on target container
    if [ "$SCENARIO_PROFILE" = "scenario2_2vcpu_2gb" ]; then
        docker update --cpus="2.0" --memory="2g" --memory-swap="2g" "$TARGET" >/dev/null 2>&1 || true
    fi
}

write_csv_header() {
    echo "time,container_name,cpu_percent,mem_percent,tier,action,power_watt,energy_kwh,ema_pred,alpha,spike_ratio,p50,p95,overhead_cpu,overhead_mem,freeze_seconds" > "$GCF_DIR/metrics.csv"
}

save_phase_metrics() {
    local start_line="$1"
    local out_file="$2"
    python3 - "$GCF_DIR/metrics.csv" "$start_line" "$out_file" << 'PYEOF'
import sys, os
src, start_line, dst = sys.argv[1], int(sys.argv[2]), sys.argv[3]
header = "time,container_name,cpu_percent,mem_percent,tier,action,power_watt,energy_kwh,ema_pred,alpha,spike_ratio,p50,p95,overhead_cpu,overhead_mem,freeze_seconds\n"
lines = [ln for ln in open(src, "r", encoding="utf-8").readlines() if ln.strip()] if os.path.exists(src) else []
if lines and lines[0].startswith("time,"):
    header = lines[0] if lines[0].endswith("\n") else lines[0] + "\n"
    data = lines[1:]
else:
    data = lines
rows = data[max(0, start_line - 1):]
if not rows and data:
    rows = [data[-1]]
with open(dst, "w", encoding="utf-8") as out:
    out.write(header)
    for ln in rows:
        out.write(ln if ln.endswith("\n") else ln + "\n")
PYEOF
}

echo '["bench-json"]' > "$GCF_DIR/targets.json"
apply_scenario2_limits

run_counter=0
for rep in $(seq 1 "$REPLICATIONS"); do
for block in $(seq 1 "$BLOCKS"); do
    SEED=$((rep * 1000 + block * 73))
    SHUFFLED_SPECS=($(python3 -c "import random, sys; m=sys.argv[1:]; random.seed($SEED); random.shuffle(m); print(' '.join(m))" "${MODE_SPECS[@]}"))

    echo "============================================================"
    echo "[STAGE C | $SCENARIO_PROFILE | $LOAD_MODE RPS=$TARGET_RPS] REP $rep/$REPLICATIONS — BLOCK $block/$BLOCKS"
    echo "Urutan acak: ${SHUFFLED_SPECS[*]}"
    echo "============================================================"

    for spec in "${SHUFFLED_SPECS[@]}"; do
        mode="${spec%%:*}"
        cap_pct="${spec##*:}"
        mode_label="$mode"
        if [ "$mode" = "static_cap" ]; then
            mode_label="static_cap_${cap_pct}"
        fi
        run_counter=$((run_counter + 1))
        RUN_ID="rep${rep}_b${block}_r${run_counter}_${mode_label}"
        RUN_DIR="$RESULTS_DIR/$mode_label/$WORKLOAD_TYPE/block_${block}/rep_${rep}"
        mkdir -p "$RUN_DIR"

        echo "[$(date +%H:%M:%S)] >>> Stage C Run $run_counter: Mode=$mode_label (Cap=${cap_pct}%, Rep $rep, Block $block)"
        write_csv_header
        apply_scenario2_limits

        HECF_MODE="$mode" HECF_STATIC_CAP_CPU_PERCENT="$cap_pct" \
            docker compose -f "$COMPOSE_FILE" up -d --no-deps --force-recreate hecf >/dev/null 2>&1 || true
        sleep 5

        START_UJ=$(read_rapl)
        RAPL_MAX_UJ=$(read_rapl_max_range)
        START_THROTTLE=$(read_nr_throttled)

        # Phase 1: Idle (triggers Micro-Freeze in full_hecf)
        P1_START=$(wc -l < "$GCF_DIR/metrics.csv" 2>/dev/null || echo 1)
        sleep "$PHASE_DUR"
        save_phase_metrics "$P1_START" "$RUN_DIR/phase1_idle_server_metrics.csv"

        # Phase 2: Steady Open-Loop (50% of TARGET_RPS)
        STEADY_RPS=$((TARGET_RPS / 2))
        P2_START=$(wc -l < "$GCF_DIR/metrics.csv" 2>/dev/null || echo 1)
        docker compose -f "$COMPOSE_FILE" run --rm --no-deps -T \
            -e WORKLOAD_TYPE="$WORKLOAD_TYPE" -e LOAD_MODE="$LOAD_MODE" \
            -e TARGET_RPS="$STEADY_RPS" -e LOCUST_USERS=60 locust-master \
            -f /mnt/locust/locustfile.py --host http://bench-json:8000 \
            --headless -u 60 -r 20 -t "$PHASE_DUR" \
            --csv="/mnt/locust/tmp_stagec_steady" > "$RUN_DIR/phase2_steady_locust.log" 2>&1 || true
        mv -f "$GCF_DIR/locustfiles/tmp_stagec_steady_stats.csv" "$RUN_DIR/phase2_steady_locust_stats.csv" 2>/dev/null || true
        save_phase_metrics "$P2_START" "$RUN_DIR/phase2_steady_server_metrics.csv"

        # Phase 3: Sharp Unpredictable Burst (instant spawn rate 120/s -> 150% TARGET_RPS)
        BURST_RPS=$((TARGET_RPS * 3 / 2))
        P3_START=$(wc -l < "$GCF_DIR/metrics.csv" 2>/dev/null || echo 1)
        docker compose -f "$COMPOSE_FILE" run --rm --no-deps -T \
            -e WORKLOAD_TYPE="$WORKLOAD_TYPE" -e LOAD_MODE="$LOAD_MODE" \
            -e TARGET_RPS="$BURST_RPS" -e LOCUST_USERS=150 locust-master \
            -f /mnt/locust/locustfile.py --host http://bench-json:8000 \
            --headless -u 150 -r 120 -t "$PHASE_DUR" \
            --csv="/mnt/locust/tmp_stagec_burst" > "$RUN_DIR/phase3_burst_locust.log" 2>&1 || true
        mv -f "$GCF_DIR/locustfiles/tmp_stagec_burst_stats.csv" "$RUN_DIR/phase3_burst_locust_stats.csv" 2>/dev/null || true
        save_phase_metrics "$P3_START" "$RUN_DIR/phase3_burst_server_metrics.csv"

        # Phase 4: Sustained Open-Loop Target RPS (equalized RPS across modes for E_req comparison)
        P4_START=$(wc -l < "$GCF_DIR/metrics.csv" 2>/dev/null || echo 1)
        docker compose -f "$COMPOSE_FILE" run --rm --no-deps -T \
            -e WORKLOAD_TYPE="$WORKLOAD_TYPE" -e LOAD_MODE="$LOAD_MODE" \
            -e TARGET_RPS="$TARGET_RPS" -e LOCUST_USERS=120 locust-master \
            -f /mnt/locust/locustfile.py --host http://bench-json:8000 \
            --headless -u 120 -r 40 -t "$PHASE_DUR" \
            --csv="/mnt/locust/tmp_stagec_overload" > "$RUN_DIR/phase4_overload_locust.log" 2>&1 || true
        mv -f "$GCF_DIR/locustfiles/tmp_stagec_overload_stats.csv" "$RUN_DIR/phase4_overload_locust_stats.csv" 2>/dev/null || true
        sleep 2
        save_phase_metrics "$P4_START" "$RUN_DIR/phase4_overload_server_metrics.csv"

        END_UJ=$(read_rapl)
        END_THROTTLE=$(read_nr_throttled)
        cp -f "$GCF_DIR/metrics.csv" "$RUN_DIR/${RUN_ID}_server_metrics.csv" 2>/dev/null || true

        ROW=$(python3 - "$rep" "$block" "$run_counter" "$mode_label" "$cap_pct" "$LOAD_MODE" "$TARGET_RPS" "$WORKLOAD_TYPE" "$START_UJ" "$END_UJ" "$RAPL_MAX_UJ" "$START_THROTTLE" "$END_THROTTLE" "$RUN_DIR/${RUN_ID}_server_metrics.csv" "$RUN_DIR/phase4_overload_locust_stats.csv" << 'PYEOF'
import sys, csv, os
rep, block, run_idx, mode, cap_pct, load_mode, tgt_rps, wl, s_uj, e_uj, max_uj, s_th, e_th, m_csv, l_csv = sys.argv[1:]
s_uj, e_uj, max_uj = int(s_uj), int(e_uj), int(max_uj)
delta_uj = (e_uj - s_uj) if e_uj >= s_uj else ((max_uj - s_uj) + e_uj if max_uj > s_uj else e_uj)
rapl_pkg_kwh = (delta_uj / 1e6) / 3.6e6
th_delta = max(0, int(e_th) - int(s_th))
oh_list, freeze_max, kwh_sum, gr, t1, mf = [], 0.0, 0.0, 0, 0, 0
if os.path.exists(m_csv):
    with open(m_csv) as f:
        for row in csv.DictReader(f):
            if row.get("time") == "time": continue
            try:
                oh_list.append(float(row.get("overhead_cpu", 0)))
                freeze_max = max(freeze_max, float(row.get("freeze_seconds", 0)))
                kwh_sum += float(row.get("energy_kwh", 0))
                act, tier = (row.get("action") or "").strip(), (row.get("tier") or "").strip()
                if act == "GUARDRAIL": gr += 1
                if tier == "AGGRESSIVE" or act == "AGGRESSIVE": t1 += 1
                if act == "MICRO_FREEZE": mf += 1
            except Exception: pass
target_kwh = kwh_sum if kwh_sum > 0 else rapl_pkg_kwh
oh_mean = (sum(oh_list) / len(oh_list)) if oh_list else 0.0
mean_rt, p95_rt, max_rt, rps, fails = 0.0, 0.0, 0.0, 0.0, 0
if os.path.exists(l_csv):
    with open(l_csv) as f:
        for row in csv.DictReader(f):
            if row.get("Name") == "Aggregated" or row.get("Type") == "Aggregated":
                mean_rt = float(row.get("Average Response Time", 0) or 0)
                p95_rt = float(row.get("95%", 0) or 0)
                max_rt = float(row.get("Max Response Time", 0) or 0)
                rps = float(row.get("Requests/s", 0) or 0)
                fails = int(row.get("Failure Count", 0) or 0)
print(f"{rep},{block},{run_idx},{mode},{cap_pct},{load_mode},{tgt_rps},{wl},{s_uj},{e_uj},{rapl_pkg_kwh:.9f},{target_kwh:.9f},{mean_rt:.2f},{p95_rt:.2f},{max_rt:.2f},{rps:.2f},{fails},{oh_mean:.2f},{freeze_max:.3f},{th_delta},{gr},{t1},{mf}")
PYEOF
)
        echo "$ROW" >> "$SUMMARY_CSV"
        echo "  -> Selesai: $ROW"
        sleep 5
    done
done
done

echo "[OK] Stage C Selesai! Hasil tersimpan di: $RESULTS_DIR"
python3 scripts/analyze_24runs.py "$SUMMARY_CSV"
