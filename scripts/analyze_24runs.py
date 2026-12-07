#!/usr/bin/env python3
"""
scripts/analyze_24runs.py
Evaluasi Statistik Eksperimen RCBD (Stage B 24 Run / Stage B+ 72 Run / Stage C) — 100% Python Standard Library!
Selain mencetak hasil ke terminal, script ini otomatis menghasilkan di dalam folder sesi:
1. statistical_report.md  (Tabel statistik lengkap, E_req_mJ, ELP, Paired Wilcoxon + Holm-Bonferroni, Cohen's d_z, Gate 2)
2. analysis_summary.ipynb (Jupyter Notebook PDF-ready dengan sumbu waktu kontinu lintas 4 fase & tabel .to_markdown())
"""

import os
import sys
import csv
import json
import math
from collections import defaultdict


def mean(arr: list[float]) -> float:
    return sum(arr) / len(arr) if arr else 0.0


def std_sample(arr: list[float]) -> float:
    n = len(arr)
    if n < 2:
        return 0.0
    m = mean(arr)
    var = sum((x - m) ** 2 for x in arr) / (n - 1)
    return math.sqrt(var)


def read_rapl_max_range_uj() -> int:
    for path in (
        "/sys/class/powercap/intel-rapl:0/max_energy_range_uj",
        "/sys/class/powercap/intel-rapl/intel-rapl:0/max_energy_range_uj",
        "/sys/devices/virtual/powercap/intel-rapl/intel-rapl:0/max_energy_range_uj",
    ):
        try:
            if os.path.exists(path) and os.access(path, os.R_OK):
                with open(path, "r") as f:
                    v = int(f.read().strip())
                    if v > 0:
                        return v
        except (OSError, ValueError):
            continue
    return 65_536_000_000


def compute_rapl_delta_uj(start_uj: int, end_uj: int, max_energy_range_uj: int = None) -> int:
    s_val, e_val = int(start_uj), int(end_uj)
    if e_val >= s_val:
        return e_val - s_val
    max_rng = int(max_energy_range_uj) if max_energy_range_uj is not None else read_rapl_max_range_uj()
    if max_rng <= s_val:
        return e_val
    return (max_rng - s_val) + e_val


def compute_e_req_mj(target_kwh: float, rps: float, duration_s: float = 240.0) -> float:
    """Energy per request in millijoules: (target_kwh * 3.6e6) / (rps * duration_s) * 1000."""
    denom = float(rps) * float(duration_s)
    if denom <= 0.0:
        return 0.0
    return ((float(target_kwh) * 3.6e6) / denom) * 1000.0


def wilcoxon_signed_rank_exact(x: list[float], y: list[float]) -> tuple[float, float]:
    """Exact two-sided Paired Wilcoxon Signed-Rank Test using 100% Python stdlib."""
    d = [float(xi) - float(yi) for xi, yi in zip(x, y) if (float(xi) - float(yi)) != 0.0]
    n = len(d)
    if n == 0:
        return 0.0, 1.0

    abs_d = [abs(val) for val in d]
    order = sorted(range(n), key=lambda idx: abs_d[idx])
    ranks = [0.0] * n
    i = 0
    while i < n:
        j = i
        while j + 1 < n and abs_d[order[j + 1]] == abs_d[order[i]]:
            j += 1
        avg_rank = (i + j + 2) / 2.0
        for k in range(i, j + 1):
            ranks[order[k]] = avg_rank
        i = j + 1

    w_pos = sum(ranks[idx] for idx in range(n) if d[idx] > 0)
    w_neg = sum(ranks[idx] for idx in range(n) if d[idx] < 0)
    w_stat = min(w_pos, w_neg)
    total_rank_sum = sum(ranks)

    total_configs = 1 << n
    extreme_count = 0
    for mask in range(total_configs):
        s = 0.0
        for bit in range(n):
            if (mask >> bit) & 1:
                s += ranks[bit]
        s_min = min(s, total_rank_sum - s)
        if s_min <= w_stat + 1e-9:
            extreme_count += 1

    p_val = min(1.0, extreme_count / float(total_configs))
    return w_stat, p_val


def cohens_d_paired(hecf_vals: list[float], base_vals: list[float]) -> float:
    """Paired Cohen's d_z = mean(HECF - Baseline) / SD(diff)."""
    diff = [float(h) - float(b) for h, b in zip(hecf_vals, base_vals)]
    if len(diff) < 2:
        return 0.0
    sd = std_sample(diff)
    if sd <= 1e-12:
        return 0.0
    return mean(diff) / sd


def ci95(arr: list[float]) -> tuple[float, float, float]:
    """Return (mean, sd, half_width_95ci) using t-critical for df=len-1."""
    a = [float(v) for v in arr]
    n = len(a)
    if n == 0:
        return 0.0, 0.0, 0.0
    m = mean(a)
    if n < 2:
        return m, 0.0, 0.0
    sd = std_sample(a)
    t_table = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571,
               6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228,
               11: 2.201, 12: 2.179}
    t_crit = t_table.get(n - 1, 1.96)
    hw = t_crit * (sd / math.sqrt(n))
    return m, sd, hw


def holm_adjust(p_values: list[float]) -> list[float]:
    """Holm-Bonferroni step-down multiple testing correction."""
    m = len(p_values)
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    adjusted = [0.0] * m
    running_max = 0.0
    for rank, (orig_idx, p) in enumerate(indexed):
        adj = min(1.0, p * (m - rank))
        running_max = max(running_max, adj)
        adjusted[orig_idx] = running_max
    return adjusted


def generate_rcbd_notebook(session_dir: str, phase_duration_s: float = 240.0):
    """
    Generate PDF-ready analysis_summary.ipynb inside session_dir:
    - Continuous time-series trajectory combining phase1_idle..phase4_overload
    - Plain DataFrame / .to_markdown() tables (no pandas Styler objects that break PDF export)
    - Energy per request (e_req_mj), Holm-Bonferroni post-hoc, and paired Cohen's d_z
    """
    nb = {
        "cells": [
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "# HECF Experiment Analysis (RCBD: Stage B / Stage B+ / Stage C)\n",
                    "Notebook ini di-generate otomatis dari hasil eksperimen di folder sesi ini.\n",
                    "Seluruh tabel menggunakan `.to_markdown()` / DataFrame polos (tanpa `Styler`) agar ter-render bersih saat ekspor PDF."
                ]
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "import os, glob, math\n",
                    "import numpy as np\n",
                    "import pandas as pd\n",
                    "import matplotlib.pyplot as plt\n",
                    "import seaborn as sns\n\n",
                    "sns.set_theme(style='whitegrid')\n",
                    "plt.rcParams['figure.figsize'] = (11, 6)\n\n",
                    "DURATION_S = " + str(float(phase_duration_s)) + "\n",
                    "RAPL_MAX_RANGE_UJ = 65_536_000_000\n\n",
                    "def fix_rapl_pkg_kwh(row):\n",
                    "    s_uj, e_uj = int(row['rapl_start_uj']), int(row['rapl_end_uj'])\n",
                    "    delta_uj = (e_uj - s_uj) if e_uj >= s_uj else ((RAPL_MAX_RANGE_UJ - s_uj) + e_uj)\n",
                    "    return (delta_uj / 1e6) / 3.6e6\n\n",
                    "df = pd.read_csv('summary_all_runs.csv')\n",
                    "df['rapl_pkg_kwh_fixed'] = df.apply(fix_rapl_pkg_kwh, axis=1)\n",
                    "df['elp'] = df['target_kwh'] * df['p95_rt_ms']\n",
                    "df['e_req_mj'] = ((df['target_kwh'] * 3.6e6) / (df['rps'] * DURATION_S).replace(0, np.nan)) * 1000.0\n",
                    "print(df.head(10).to_markdown(index=False))"
                ]
            },
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "## 1. Ringkasan Metrik per Mode (Mean ± SD, PDF-Ready Markdown)"
                ]
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "cols = ['target_kwh', 'rapl_pkg_kwh_fixed', 'e_req_mj', 'mean_rt_ms', 'p95_rt_ms', 'rps', 'fail_count', 'overhead_cpu_pct', 'freeze_sec', 'elp']\n",
                    "summary = df.groupby('mode')[cols].agg(['mean', 'std']).round(6)\n",
                    "summary.columns = [f'{c}_{stat}' for c, stat in summary.columns]\n",
                    "summary = summary.reset_index()\n",
                    "print(summary.to_markdown(index=False))"
                ]
            },
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "## 2. Grafik Perbandingan Energi (kWh), E_req (mJ/req), Latensi P95 (ms), dan ELP"
                ]
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "fig, axes = plt.subplots(1, 4, figsize=(20, 5))\n",
                    "order = ['default_docker', 'static_cap', 'reactive_only', 'full_hecf']\n",
                    "sns.barplot(data=df, x='mode', y='target_kwh', order=order, ax=axes[0], palette='viridis')\n",
                    "axes[0].set_title('Container Energy (kWh)')\n",
                    "axes[0].tick_params(axis='x', rotation=20)\n\n",
                    "sns.barplot(data=df, x='mode', y='e_req_mj', order=order, ax=axes[1], palette='rocket')\n",
                    "axes[1].set_title('Energy per Request (mJ/req)')\n",
                    "axes[1].tick_params(axis='x', rotation=20)\n\n",
                    "sns.barplot(data=df, x='mode', y='p95_rt_ms', order=order, ax=axes[2], palette='magma')\n",
                    "axes[2].axhline(500, color='red', linestyle='--', label='SLA 500ms')\n",
                    "axes[2].set_title('Web Latency P95 (ms)')\n",
                    "axes[2].tick_params(axis='x', rotation=20)\n",
                    "axes[2].legend()\n\n",
                    "sns.barplot(data=df, x='mode', y='elp', order=order, ax=axes[3], palette='crest')\n",
                    "axes[3].set_title('ELP (kWh × P95 ms)')\n",
                    "axes[3].tick_params(axis='x', rotation=20)\n",
                    "plt.tight_layout()\n",
                    "plt.show()"
                ]
            },
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "## 3. Time-Series Trajectory Kontinu (Gabungan Phase 1 Idle .. Phase 4 Overload)"
                ]
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "PHASE_FILES = [\n",
                    "    'phase1_idle_server_metrics.csv',\n",
                    "    'phase2_steady_server_metrics.csv',\n",
                    "    'phase3_burst_server_metrics.csv',\n",
                    "    'phase4_overload_server_metrics.csv',\n",
                    "]\n\n",
                    "def load_continuous_trajectory(run_dir):\n",
                    "    frames = []\n",
                    "    for idx, fname in enumerate(PHASE_FILES, 1):\n",
                    "        fpath = os.path.join(run_dir, fname)\n",
                    "        if os.path.isfile(fpath) and os.path.getsize(fpath) > 0:\n",
                    "            part = pd.read_csv(fpath)\n",
                    "            if not part.empty:\n",
                    "                part['phase'] = idx\n",
                    "                frames.append(part)\n",
                    "    # Also include full *_server_metrics.csv to ensure Phase 4 rows are never missing\n",
                    "    for fpath in sorted(glob.glob(os.path.join(run_dir, 'rep*_server_metrics.csv'))):\n",
                    "        part = pd.read_csv(fpath)\n",
                    "        if not part.empty:\n",
                    "            part['phase'] = 0\n",
                    "            frames.append(part)\n",
                    "    if not frames:\n",
                    "        return pd.DataFrame()\n",
                    "    mdf = pd.concat(frames, ignore_index=True)\n",
                    "    mdf['ts'] = pd.to_datetime(mdf['time'], errors='coerce')\n",
                    "    mdf = mdf.dropna(subset=['ts']).drop_duplicates(subset=['time', 'container_name']).sort_values('ts').reset_index(drop=True)\n",
                    "    mdf['elapsed_min'] = (mdf['ts'] - mdf['ts'].min()).dt.total_seconds() / 60.0\n",
                    "    return mdf\n\n",
                    "fig, axes = plt.subplots(2, 1, figsize=(13, 8), sharex=True)\n",
                    "for mode in ['default_docker', 'static_cap', 'reactive_only', 'full_hecf']:\n",
                    "    run_dir = os.path.join(mode, 'json', 'block_1', 'rep_1')\n",
                    "    mdf = load_continuous_trajectory(run_dir)\n",
                    "    if not mdf.empty:\n",
                    "        axes[0].plot(mdf['elapsed_min'], mdf['cpu_percent'], label=mode)\n",
                    "        axes[1].plot(mdf['elapsed_min'], mdf['power_watt'], label=mode)\n",
                    "for ax in axes:\n",
                    "    for boundary in (4.0, 8.0, 12.0):\n",
                    "        ax.axvline(boundary, color='gray', linestyle=':', alpha=0.6)\n",
                    "axes[0].set_title('Container CPU Utilization (%) — Continuous 16-Minute Trajectory (Phase 1..4)')\n",
                    "axes[0].set_ylabel('CPU %')\n",
                    "axes[0].legend()\n",
                    "axes[1].set_title('Container Attributed RAPL Power (Watts) — Continuous 16-Minute Trajectory')\n",
                    "axes[1].set_ylabel('Power (W)')\n",
                    "axes[1].set_xlabel('Elapsed Time (minutes)')\n",
                    "axes[1].legend()\n",
                    "plt.tight_layout()\n",
                    "plt.show()"
                ]
            },
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "## 4. Uji Statistik Berpasangan (Exact Paired Wilcoxon + Holm-Bonferroni + Paired Cohen's d_z)"
                ]
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "def wilcoxon_exact(x, y):\n",
                    "    d = [float(a) - float(b) for a, b in zip(x, y) if (float(a) - float(b)) != 0.0]\n",
                    "    n = len(d)\n",
                    "    if n == 0: return 0.0, 1.0\n",
                    "    abs_d = [abs(v) for v in d]\n",
                    "    order = sorted(range(n), key=lambda i: abs_d[i])\n",
                    "    ranks = [0.0] * n\n",
                    "    i = 0\n",
                    "    while i < n:\n",
                    "        j = i\n",
                    "        while j + 1 < n and abs_d[order[j + 1]] == abs_d[order[i]]: j += 1\n",
                    "        for k in range(i, j + 1): ranks[order[k]] = (i + j + 2) / 2.0\n",
                    "        i = j + 1\n",
                    "    w = min(sum(ranks[k] for k in range(n) if d[k] > 0), sum(ranks[k] for k in range(n) if d[k] < 0))\n",
                    "    tot = sum(ranks)\n",
                    "    ext = sum(1 for mask in range(1 << n) if min(sum(ranks[b] for b in range(n) if (mask >> b) & 1), tot - sum(ranks[b] for b in range(n) if (mask >> b) & 1)) <= w + 1e-9)\n",
                    "    return w, min(1.0, ext / float(1 << n))\n\n",
                    "def holm_bonferroni(pvals):\n",
                    "    m = len(pvals)\n",
                    "    idx_sorted = sorted(enumerate(pvals), key=lambda x: x[1])\n",
                    "    adj = [0.0] * m\n",
                    "    rmax = 0.0\n",
                    "    for rank, (orig_i, p) in enumerate(idx_sorted):\n",
                    "        rmax = max(rmax, min(1.0, p * (m - rank)))\n",
                    "        adj[orig_i] = rmax\n",
                    "    return adj\n\n",
                    "blk = df.groupby(['mode', 'block'])[['target_kwh', 'e_req_mj', 'p95_rt_ms', 'elp']].mean().reset_index()\n",
                    "rows = []\n",
                    "for metric in ['target_kwh', 'e_req_mj', 'p95_rt_ms', 'elp']:\n",
                    "    hecf_s = blk[blk['mode'] == 'full_hecf'].sort_values('block')[metric].values\n",
                    "    raw_ps, tmp = [], []\n",
                    "    for base in ['default_docker', 'static_cap', 'reactive_only']:\n",
                    "        base_s = blk[blk['mode'] == base].sort_values('block')[metric].values\n",
                    "        diff = hecf_s - base_s\n",
                    "        sd_diff = float(np.std(diff, ddof=1)) if len(diff) > 1 else 0.0\n",
                    "        d_z = float(np.mean(diff) / sd_diff) if sd_diff > 1e-12 else 0.0\n",
                    "        pct = ((np.mean(hecf_s) - np.mean(base_s)) / np.mean(base_s) * 100.0) if np.mean(base_s) > 0 else 0.0\n",
                    "        w, p_raw = wilcoxon_exact(hecf_s, base_s)\n",
                    "        raw_ps.append(p_raw)\n",
                    "        tmp.append({'Metric': metric, 'Comparison': f'full_hecf vs {base}', 'Delta_%': round(pct, 2), 'W': w, 'p_raw': round(p_raw, 4), 'Cohens_dz': round(d_z, 3)})\n",
                    "    for rec, p_h in zip(tmp, holm_bonferroni(raw_ps)):\n",
                    "        rec['p_Holm'] = round(p_h, 4)\n",
                    "        rows.append(rec)\n",
                    "stats_df = pd.DataFrame(rows)\n",
                    "print(stats_df.to_markdown(index=False))"
                ]
            }
        ],
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python", "version": "3.10.0"}
        },
        "nbformat": 4,
        "nbformat_minor": 4
    }
    nb_path = os.path.join(session_dir, "analysis_summary.ipynb")
    with open(nb_path, "w", encoding="utf-8") as f:
        json.dump(nb, f, indent=2)
    return nb_path


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 scripts/analyze_24runs.py <summary_all_runs.csv> [phase_duration_s]")
        sys.exit(1)

    csv_path = os.path.abspath(sys.argv[1])
    phase_duration_s = float(sys.argv[2]) if len(sys.argv) > 2 else 240.0
    session_dir = os.path.dirname(csv_path)

    raw_data = defaultdict(lambda: defaultdict(list))
    total_gr, total_t1, total_mf, total_fails = 0, 0, 0, 0
    max_range_uj = read_rapl_max_range_uj()

    with open(csv_path, "r") as f:
        reader = csv.DictReader(f)
        for row in reader:
            b = int(row["block"])
            m = row["mode"]
            kwh_val = float(row.get("target_kwh") or row.get("rapl_kwh") or 0.0)
            # Recompute wrap-around-safe package kWh if raw counters are present
            if row.get("rapl_start_uj") and row.get("rapl_end_uj"):
                delta_uj = compute_rapl_delta_uj(int(row["rapl_start_uj"]), int(row["rapl_end_uj"]), max_range_uj)
                pkg_kwh_val = (delta_uj / 1_000_000.0) / 3_600_000.0
            else:
                pkg_kwh_val = float(row.get("rapl_pkg_kwh") or row.get("rapl_kwh") or 0.0)
            rps_val = float(row.get("rps", 0.0) or 0.0)
            p95_val = float(row["p95_rt_ms"])
            fails_val = int(row["fail_count"])
            gr_val = int(row.get("guardrail_triggers", 0))
            t1_val = int(row.get("tier1_triggers", 0))
            mf_val = int(row.get("microfreeze_triggers", 0))

            total_gr += gr_val
            total_t1 += t1_val
            total_mf += mf_val
            total_fails += fails_val

            raw_data[m][b].append({
                "kwh": kwh_val,
                "pkg_kwh": pkg_kwh_val,
                "e_req_mj": compute_e_req_mj(kwh_val, rps_val, phase_duration_s),
                "mean_rt": float(row["mean_rt_ms"]),
                "p95_rt": p95_val,
                "elp": kwh_val * p95_val,
                "fails": fails_val,
                "oh": float(row["overhead_cpu_pct"]),
                "freeze_s": float(row.get("freeze_sec", 0.0)),
            })

    # Average across replications within each (mode, block) pair
    data = defaultdict(dict)
    for m, blocks_dict in raw_data.items():
        for b, rep_list in blocks_dict.items():
            data[m][b] = {
                "kwh": mean([r["kwh"] for r in rep_list]),
                "pkg_kwh": mean([r["pkg_kwh"] for r in rep_list]),
                "e_req_mj": mean([r["e_req_mj"] for r in rep_list]),
                "mean_rt": mean([r["mean_rt"] for r in rep_list]),
                "p95_rt": mean([r["p95_rt"] for r in rep_list]),
                "elp": mean([r["elp"] for r in rep_list]),
                "fails": sum(r["fails"] for r in rep_list),
                "oh": mean([r["oh"] for r in rep_list]),
                "freeze_s": mean([r["freeze_s"] for r in rep_list]),
            }

    modes = ["default_docker", "static_cap", "reactive_only", "full_hecf"]
    lines_out = []

    def log(s=""):
        print(s)
        lines_out.append(s)

    log("\n=== 1. DESCRIPTIVE STATISTICS (MEAN ± SD [95% CI]) ===")
    log(f"{'Mode':<16} | {'Energy (kWh)':<28} | {'E_req (mJ/req)':<16} | {'Mean RT (ms)':<14} | {'P95 RT (ms)':<14} | {'ELP (kWh*ms)':<16} | {'Overhead (%)':<12}")
    log("-" * 132)
    for m in modes:
        blocks = sorted(data[m].keys())
        if not blocks:
            continue
        kwh_m, kwh_s, kwh_ci = ci95([data[m][b]["kwh"] for b in blocks])
        ereq_m, ereq_s, _ = ci95([data[m][b]["e_req_mj"] for b in blocks])
        rt_m, rt_s, _ = ci95([data[m][b]["mean_rt"] for b in blocks])
        p95_m, p95_s, _ = ci95([data[m][b]["p95_rt"] for b in blocks])
        elp_m, elp_s, _ = ci95([data[m][b]["elp"] for b in blocks])
        oh_m, oh_s, _ = ci95([data[m][b]["oh"] for b in blocks])
        log(f"{m:<16} | {kwh_m:.6f} ± {kwh_s:.6f} (±{kwh_ci:.6f}) | {ereq_m:6.3f} ± {ereq_s:5.3f} | {rt_m:5.1f} ± {rt_s:4.1f} | {p95_m:5.1f} ± {p95_s:4.1f} | {elp_m:8.5f} ± {elp_s:6.5f} | {oh_m:5.2f} ± {oh_s:4.2f}%")

    baselines = ["default_docker", "static_cap", "reactive_only"]
    common_blocks = sorted(set.intersection(*(set(data[m].keys()) for m in modes))) if all(data[m] for m in modes) else []

    if len(common_blocks) >= 2:
        for metric_key, metric_label in (
            ("kwh", "Container Energy kWh"),
            ("e_req_mj", "Energy per Request (E_req mJ/req)"),
        ):
            log(f"\n=== 2. PAIRED WILCOXON + COHEN'S d_z + HOLM ADJUSTMENT ({metric_label}) ===")
            raw_ps, results = [], []
            hecf_vals = [data["full_hecf"][b][metric_key] for b in common_blocks]
            for base in baselines:
                base_vals = [data[base][b][metric_key] for b in common_blocks]
                w, p = wilcoxon_signed_rank_exact(hecf_vals, base_vals)
                d_z = cohens_d_paired(hecf_vals, base_vals)
                mean_base = mean(base_vals)
                pct_diff = ((mean(hecf_vals) - mean_base) / mean_base * 100.0) if mean_base > 0 else 0.0
                raw_ps.append(p)
                results.append((base, pct_diff, w, p, d_z))

            adj_ps = holm_adjust(raw_ps)
            for (base, pct_diff, w, p, d_z), p_holm in zip(results, adj_ps):
                log(f"full_hecf vs {base:<14}: Δ={pct_diff:+6.2f}% | W={w:4.1f} | p_raw={p:.4f} | p_Holm={p_holm:.4f} | Cohen's d_z={d_z:+.3f}")

        log("\n=== 3. GATE 2 VERIFICATION CHECKLIST (TAHAP B -> TAHAP B+) ===")
        hecf_oh = mean([data["full_hecf"][b]["oh"] for b in common_blocks])
        hecf_p95 = mean([data["full_hecf"][b]["p95_rt"] for b in common_blocks])
        hecf_rt = mean([data["full_hecf"][b]["mean_rt"] for b in common_blocks])
        reac_rt = mean([data["reactive_only"][b]["mean_rt"] for b in common_blocks])
        log(f"- Guardrail triggers across session : {total_gr} (Target >= 1)")
        log(f"- Tier 1 (Aggressive) triggers      : {total_t1} (Target >= 1)")
        log(f"- Micro-Freeze triggers             : {total_mf} (Target >= 1)")
        log(f"- HECF Overhead Mean                : {hecf_oh:.2f}% (Target < 5.0%)")
        log(f"- Total HTTP Failures               : {total_fails} (Target == 0)")
        log(f"- HECF P95 Latency                  : {hecf_p95:.1f} ms (Target < 500 ms)")
        log(f"- HECF vs Reactive Mean RT Ratio    : {(hecf_rt / reac_rt if reac_rt > 0 else 1.0):.3f}x (Target <= 1.05x)")

    report_path = os.path.join(session_dir, "statistical_report.md")
    with open(report_path, "w", encoding="utf-8") as rf:
        rf.write("# HECF Statistical & Gate Verification Report\n\n```text\n")
        rf.write("\n".join(lines_out))
        rf.write("\n```\n")

    nb_path = generate_rcbd_notebook(session_dir, phase_duration_s=phase_duration_s)
    print(f"\n[OK] Laporan Markdown tersimpan di : {report_path}")
    print(f"[OK] Jupyter Notebook tersimpan di : {nb_path}")


if __name__ == "__main__":
    main()
