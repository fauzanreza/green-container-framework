#!/usr/bin/env python3
"""
scripts/analyze_24runs.py
Evaluasi Statistik Eksperimen RCBD (Stage B 24 Run / Stage B+ 72 Run / Stage C) — 100% Python Standard Library!
Selain mencetak hasil ke terminal, script ini otomatis menghasilkan di dalam folder sesi:
1. statistical_report.md  (Tabel statistik lengkap: Energy, E_req, Mean/P95 RT, ELP_mean & ELP_p95,
                           CPU & RAM Overhead, Per-Phase CPU/RAM Stability & Latency,
                           Paired Wilcoxon + Holm-Bonferroni pada N=6 blok & N=18 pasangan, Cohen's d_z, Gate 2)
2. analysis_summary.ipynb (Jupyter Notebook PDF-ready dengan sumbu waktu kontinu lintas 4 fase,
                           per-phase latency & stability, Shapiro-Wilk normality check, non-overlapping scatter,
                           dan tabel .to_markdown())
"""

import os
import sys
import csv
import glob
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
    """
    Exact two-sided Paired Wilcoxon Signed-Rank Test using 100% Python stdlib.
    Uses exact enumeration for n <= 18 (2^18 = 262,144, fast in Python) and
    continuity-corrected normal approximation for n > 18.
    """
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

    if n <= 18:
        # Fast DP over doubled integer ranks to avoid O(2^n) bitloop for n=18
        int_ranks = [int(round(r * 2)) for r in ranks]
        max_sum = sum(int_ranks)
        dp = [0] * (max_sum + 1)
        dp[0] = 1
        for r in int_ranks:
            for s in range(max_sum, r - 1, -1):
                dp[s] += dp[s - r]
        w_int = int(round(w_stat * 2))
        extreme = sum(
            cnt for s, cnt in enumerate(dp)
            if min(s, max_sum - s) <= w_int
        )
        p_val = min(1.0, extreme / float(1 << n))
        return w_stat, p_val

    # Normal approximation for n > 18
    mu = n * (n + 1) / 4.0
    sigma = math.sqrt(n * (n + 1) * (2 * n + 1) / 24.0)
    z = (abs(w_stat - mu) - 0.5) / sigma if sigma > 0 else 0.0
    p_val = min(1.0, math.erfc(z / math.sqrt(2.0)))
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
               11: 2.201, 12: 2.179, 17: 2.110}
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


def _collect_per_phase_and_ram_metrics(session_dir: str, modes: list[str]) -> tuple[dict, dict]:
    """
    Scan hierarchical session folders to compute:
      1. Mean framework RAM overhead (overhead_mem MB) per mode.
      2. Per-phase CPU stability (mean, SD, CV%), RAM mean, Power (W), and Locust Mean/P95 RT.
    """
    ram_overhead_by_mode = defaultdict(list)
    phase_names = [
        ("phase1_idle", "Phase 1: Idle"),
        ("phase2_steady", "Phase 2: Steady"),
        ("phase3_burst", "Phase 3: Burst"),
        ("phase4_overload", "Phase 4: Overload"),
    ]
    phase_stats = defaultdict(lambda: defaultdict(lambda: {
        "cpu": [], "mem": [], "power": [], "mean_rt": [], "p95_rt": [], "rps": []
    }))

    for m in modes:
        mode_dir = os.path.join(session_dir, m)
        if not os.path.isdir(mode_dir):
            continue
        for srv_csv in glob.glob(os.path.join(mode_dir, "**", "rep*_server_metrics.csv"), recursive=True):
            try:
                with open(srv_csv, "r", encoding="utf-8") as f:
                    for row in csv.DictReader(f):
                        if row.get("overhead_mem"):
                            ram_overhead_by_mode[m].append(float(row["overhead_mem"]))
            except Exception:
                pass
        for pkey, _ in phase_names:
            for pcsv in glob.glob(os.path.join(mode_dir, "**", f"{pkey}_server_metrics.csv"), recursive=True):
                try:
                    with open(pcsv, "r", encoding="utf-8") as f:
                        for row in csv.DictReader(f):
                            phase_stats[m][pkey]["cpu"].append(float(row["cpu_percent"]))
                            phase_stats[m][pkey]["mem"].append(float(row["mem_percent"]))
                            phase_stats[m][pkey]["power"].append(float(row["power_watt"]))
                except Exception:
                    pass
            for lcsv in glob.glob(os.path.join(mode_dir, "**", f"{pkey}_locust_stats.csv"), recursive=True):
                try:
                    with open(lcsv, "r", encoding="utf-8") as f:
                        for row in csv.DictReader(f):
                            if row.get("Name") == "Aggregated":
                                phase_stats[m][pkey]["mean_rt"].append(float(row.get("Average Response Time", 0) or 0))
                                phase_stats[m][pkey]["p95_rt"].append(float(row.get("95%", 0) or 0))
                                phase_stats[m][pkey]["rps"].append(float(row.get("Requests/s", 0) or 0))
                except Exception:
                    pass

    return ram_overhead_by_mode, phase_stats


def generate_rcbd_notebook(session_dir: str, phase_duration_s: float = 240.0):
    """
    Generate PDF-ready analysis_summary.ipynb inside session_dir:
    - Continuous 16-min time-series trajectory combining phase1_idle..phase4_overload
    - Plain DataFrame / .to_markdown() tables (no pandas Styler objects that break PDF export)
    - Energy per request (e_req_mj), ELP (Mean RT & P95), CPU/RAM stability per phase, RAM overhead
    - Shapiro-Wilk normality test, Paired Wilcoxon + Holm-Bonferroni (N=6 blocks & N=18 pairs), Cohen's d_z
    - Non-overlapping scatter plot labels (Energy vs Mean RT / P95)
    """
    nb = {
        "cells": [
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "# HECF Experiment Analysis (RCBD: Stage B / Stage B+ / Stage C)\n",
                    "Notebook ini di-generate otomatis dari hasil eksperimen di folder sesi ini.\n",
                    "- Seluruh tabel menggunakan `.to_markdown()` / DataFrame polos agar ter-render bersih saat ekspor PDF.\n",
                    "- Formula `Cohen's d_z` berpasangan (`mean(HECF - Base) / SD(diff)`) konsisten 100% dengan `statistical_report.md`."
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
                    "df['elp_mean'] = df['target_kwh'] * df['mean_rt_ms']\n",
                    "df['elp_p95'] = df['target_kwh'] * df['p95_rt_ms']\n",
                    "df['e_req_mj'] = ((df['target_kwh'] * 3.6e6) / (df['rps'] * DURATION_S).replace(0, np.nan)) * 1000.0\n",
                    "print(df.head(10).to_markdown(index=False))"
                ]
            },
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "## 1. Ringkasan Metrik per Mode (Mean ± SD, termasuk E_req, ELP Mean/P95, dan Overhead RAM)"
                ]
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "cols = ['target_kwh', 'rapl_pkg_kwh_fixed', 'e_req_mj', 'mean_rt_ms', 'p95_rt_ms', 'rps', 'fail_count', 'overhead_cpu_pct', 'freeze_sec', 'elp_mean', 'elp_p95']\n",
                    "summary = df.groupby('mode')[cols].agg(['mean', 'std']).round(6)\n",
                    "summary.columns = [f'{c}_{stat}' for c, stat in summary.columns]\n",
                    "summary = summary.reset_index()\n",
                    "print(summary.to_markdown(index=False))\n\n",
                    "# Framework RAM Overhead (MB) from per-run server metrics\n",
                    "ram_rows = []\n",
                    "for mode in ['default_docker', 'static_cap', 'reactive_only', 'full_hecf']:\n",
                    "    vals = []\n",
                    "    for fp in glob.glob(os.path.join(mode, '**', 'rep*_server_metrics.csv'), recursive=True):\n",
                    "        part = pd.read_csv(fp)\n",
                    "        if 'overhead_mem' in part.columns:\n",
                    "            vals.extend(part['overhead_mem'].dropna().tolist())\n",
                    "    if vals:\n",
                    "        ram_rows.append({'mode': mode, 'overhead_ram_mean_mb': round(float(np.mean(vals)), 2), 'overhead_ram_sd_mb': round(float(np.std(vals, ddof=1)), 2)})\n",
                    "if ram_rows:\n",
                    "    print('\\n### Framework RAM Overhead (MB)')\n",
                    "    print(pd.DataFrame(ram_rows).to_markdown(index=False))"
                ]
            },
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "## 2. Grafik Perbandingan Energi (kWh), E_req (mJ/req), Latensi P95 (ms), dan Pareto Scatter"
                ]
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "fig, axes = plt.subplots(1, 4, figsize=(21, 5))\n",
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
                    "# Pareto Scatter (Energy vs Mean RT) with non-overlapping label offsets\n",
                    "agg = df.groupby('mode')[['target_kwh', 'mean_rt_ms', 'p95_rt_ms']].mean().reindex(order)\n",
                    "axes[3].scatter(agg['mean_rt_ms'], agg['target_kwh'] * 1e6, s=110, zorder=5)\n",
                    "offsets = {'default_docker': (8, 6), 'static_cap': (-58, 8), 'reactive_only': (8, 8), 'full_hecf': (-50, -16)}\n",
                    "for mode, row in agg.iterrows():\n",
                    "    dx, dy = offsets.get(mode, (6, 6))\n",
                    "    axes[3].annotate(mode, (row['mean_rt_ms'], row['target_kwh'] * 1e6),\n",
                    "                     textcoords='offset points', xytext=(dx, dy), fontsize=9,\n",
                    "                     arrowprops=dict(arrowstyle='-', color='gray', lw=0.6))\n",
                    "axes[3].set_title('Pareto Frontier: Energy (mWh) vs Mean RT')\n",
                    "axes[3].set_xlabel('Mean Response Time (ms)')\n",
                    "axes[3].set_ylabel('Container Energy (µkWh)')\n",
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
                    "## 4. Analisis Per-Fase: Stabilitas CPU/RAM (H1), Daya (W), dan Latensi Per-Fase"
                ]
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "phase_rows = []\n",
                    "for mode in ['default_docker', 'static_cap', 'reactive_only', 'full_hecf']:\n",
                    "    for pkey in ['phase1_idle', 'phase2_steady', 'phase3_burst', 'phase4_overload']:\n",
                    "        cpus, mems, pwrs, mrts, p95s = [], [], [], [], []\n",
                    "        for fp in glob.glob(os.path.join(mode, '**', f'{pkey}_server_metrics.csv'), recursive=True):\n",
                    "            p = pd.read_csv(fp)\n",
                    "            cpus.extend(p['cpu_percent'].dropna().tolist())\n",
                    "            mems.extend(p['mem_percent'].dropna().tolist())\n",
                    "            pwrs.extend(p['power_watt'].dropna().tolist())\n",
                    "        for fp in glob.glob(os.path.join(mode, '**', f'{pkey}_locust_stats.csv'), recursive=True):\n",
                    "            p = pd.read_csv(fp)\n",
                    "            agg_r = p[p['Name'] == 'Aggregated']\n",
                    "            if not agg_r.empty:\n",
                    "                mrts.append(float(agg_r['Average Response Time'].iloc[0]))\n",
                    "                p95s.append(float(agg_r['95%'].iloc[0]))\n",
                    "        cpu_m = float(np.mean(cpus)) if cpus else 0.0\n",
                    "        cpu_sd = float(np.std(cpus, ddof=1)) if len(cpus) > 1 else 0.0\n",
                    "        phase_rows.append({\n",
                    "            'mode': mode, 'phase': pkey,\n",
                    "            'cpu_mean_%': round(cpu_m, 2), 'cpu_sd_%': round(cpu_sd, 2),\n",
                    "            'cpu_cv_%': round((cpu_sd / cpu_m * 100.0) if cpu_m > 0.1 else 0.0, 2),\n",
                    "            'mem_mean_%': round(float(np.mean(mems)), 2) if mems else 0.0,\n",
                    "            'power_mean_W': round(float(np.mean(pwrs)), 3) if pwrs else 0.0,\n",
                    "            'mean_rt_ms': round(float(np.mean(mrts)), 2) if mrts else np.nan,\n",
                    "            'p95_rt_ms': round(float(np.mean(p95s)), 2) if p95s else np.nan,\n",
                    "        })\n",
                    "print(pd.DataFrame(phase_rows).to_markdown(index=False))"
                ]
            },
            {
                "cell_type": "markdown",
                "metadata": {},
                "source": [
                    "## 5. Uji Normalitas (Shapiro-Wilk) & Uji Statistik Berpasangan (Wilcoxon + Holm-Bonferroni + Cohen's d_z)"
                ]
            },
            {
                "cell_type": "code",
                "execution_count": None,
                "metadata": {},
                "outputs": [],
                "source": [
                    "try:\n",
                    "    from scipy.stats import shapiro\n",
                    "    sw_rows = []\n",
                    "    for mode in ['default_docker', 'static_cap', 'reactive_only', 'full_hecf']:\n",
                    "        sub = df[df['mode'] == mode]\n",
                    "        for col in ['target_kwh', 'e_req_mj', 'mean_rt_ms', 'p95_rt_ms']:\n",
                    "            stat, pval = shapiro(sub[col].dropna())\n",
                    "            sw_rows.append({'mode': mode, 'metric': col, 'W_shapiro': round(float(stat), 4), 'p_value': round(float(pval), 4), 'normal_0.05': bool(pval >= 0.05)})\n",
                    "    print('### Shapiro-Wilk Normality Test')\n",
                    "    print(pd.DataFrame(sw_rows).to_markdown(index=False))\n",
                    "except ImportError:\n",
                    "    print('scipy not installed — skipping Shapiro-Wilk; non-parametric Wilcoxon used conservatively.')\n\n",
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
                    "    ir = [int(round(r * 2)) for r in ranks]\n",
                    "    ms = sum(ir)\n",
                    "    dp = [0] * (ms + 1)\n",
                    "    dp[0] = 1\n",
                    "    for r in ir:\n",
                    "        for s in range(ms, r - 1, -1): dp[s] += dp[s - r]\n",
                    "    wi = int(round(w * 2))\n",
                    "    ext = sum(cnt for s, cnt in enumerate(dp) if min(s, ms - s) <= wi)\n",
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
                    "blk = df.groupby(['mode', 'block'])[['target_kwh', 'e_req_mj', 'mean_rt_ms', 'p95_rt_ms', 'elp_mean', 'elp_p95']].mean().reset_index()\n",
                    "rows = []\n",
                    "for metric in ['target_kwh', 'e_req_mj', 'mean_rt_ms', 'p95_rt_ms', 'elp_mean', 'elp_p95']:\n",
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
                    "print('\\n### Paired Wilcoxon (N=6 Block Means, Conservative — Zero Pseudoreplication)')\n",
                    "print(pd.DataFrame(rows).to_markdown(index=False))"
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
    paired_rep_block = defaultdict(dict)  # mode -> (rep, block) -> metrics
    total_gr, total_t1, total_mf, total_fails = 0, 0, 0, 0
    max_range_uj = read_rapl_max_range_uj()

    with open(csv_path, "r") as f:
        reader = csv.DictReader(f)
        for row in reader:
            rep = int(row.get("rep", 1))
            b = int(row["block"])
            m = row["mode"]
            kwh_val = float(row.get("target_kwh") or row.get("rapl_kwh") or 0.0)
            if row.get("rapl_start_uj") and row.get("rapl_end_uj"):
                delta_uj = compute_rapl_delta_uj(int(row["rapl_start_uj"]), int(row["rapl_end_uj"]), max_range_uj)
                pkg_kwh_val = (delta_uj / 1_000_000.0) / 3_600_000.0
            else:
                pkg_kwh_val = float(row.get("rapl_pkg_kwh") or row.get("rapl_kwh") or 0.0)
            rps_val = float(row.get("rps", 0.0) or 0.0)
            mean_rt_val = float(row["mean_rt_ms"])
            p95_val = float(row["p95_rt_ms"])
            fails_val = int(row["fail_count"])
            gr_val = int(row.get("guardrail_triggers", 0))
            t1_val = int(row.get("tier1_triggers", 0))
            mf_val = int(row.get("microfreeze_triggers", 0))

            total_gr += gr_val
            total_t1 += t1_val
            total_mf += mf_val
            total_fails += fails_val

            rec = {
                "kwh": kwh_val,
                "pkg_kwh": pkg_kwh_val,
                "e_req_mj": compute_e_req_mj(kwh_val, rps_val, phase_duration_s),
                "mean_rt": mean_rt_val,
                "p95_rt": p95_val,
                "elp_mean": kwh_val * mean_rt_val,
                "elp_p95": kwh_val * p95_val,
                "fails": fails_val,
                "oh": float(row["overhead_cpu_pct"]),
                "freeze_s": float(row.get("freeze_sec", 0.0)),
            }
            raw_data[m][b].append(rec)
            paired_rep_block[m][(rep, b)] = rec

    data = defaultdict(dict)
    for m, blocks_dict in raw_data.items():
        for b, rep_list in blocks_dict.items():
            data[m][b] = {
                "kwh": mean([r["kwh"] for r in rep_list]),
                "pkg_kwh": mean([r["pkg_kwh"] for r in rep_list]),
                "e_req_mj": mean([r["e_req_mj"] for r in rep_list]),
                "mean_rt": mean([r["mean_rt"] for r in rep_list]),
                "p95_rt": mean([r["p95_rt"] for r in rep_list]),
                "elp_mean": mean([r["elp_mean"] for r in rep_list]),
                "elp_p95": mean([r["elp_p95"] for r in rep_list]),
                "fails": sum(r["fails"] for r in rep_list),
                "oh": mean([r["oh"] for r in rep_list]),
                "freeze_s": mean([r["freeze_s"] for r in rep_list]),
            }

    modes = ["default_docker", "static_cap", "reactive_only", "full_hecf"]
    ram_oh_by_mode, phase_stats = _collect_per_phase_and_ram_metrics(session_dir, modes)
    lines_out = []

    def log(s=""):
        print(s)
        lines_out.append(s)

    log("\n=== 1. DESCRIPTIVE STATISTICS (MEAN ± SD [95% CI]) ===")
    log(
        f"{'Mode':<15} | {'Energy (kWh)':<28} | {'E_req (mJ/req)':<15} | "
        f"{'Mean RT (ms)':<13} | {'P95 RT (ms)':<13} | {'ELP_mean':<15} | {'ELP_p95':<15} | {'CPU OH (%)':<11} | {'RAM OH (MB)':<11}"
    )
    log("-" * 160)
    for m in modes:
        blocks = sorted(data[m].keys())
        if not blocks:
            continue
        kwh_m, kwh_s, kwh_ci = ci95([data[m][b]["kwh"] for b in blocks])
        ereq_m, ereq_s, _ = ci95([data[m][b]["e_req_mj"] for b in blocks])
        rt_m, rt_s, _ = ci95([data[m][b]["mean_rt"] for b in blocks])
        p95_m, p95_s, _ = ci95([data[m][b]["p95_rt"] for b in blocks])
        elpm_m, elpm_s, _ = ci95([data[m][b]["elp_mean"] for b in blocks])
        elpp_m, elpp_s, _ = ci95([data[m][b]["elp_p95"] for b in blocks])
        oh_m, oh_s, _ = ci95([data[m][b]["oh"] for b in blocks])
        ram_m = mean(ram_oh_by_mode[m]) if ram_oh_by_mode[m] else 0.0
        log(
            f"{m:<15} | {kwh_m:.6f} ± {kwh_s:.6f} (±{kwh_ci:.6f}) | {ereq_m:6.3f} ± {ereq_s:5.3f} | "
            f"{rt_m:5.1f} ± {rt_s:4.1f} | {p95_m:5.1f} ± {p95_s:4.1f} | "
            f"{elpm_m:7.5f}±{elpm_s:6.5f} | {elpp_m:7.5f}±{elpp_s:6.5f} | "
            f"{oh_m:4.2f} ± {oh_s:4.2f}% | {ram_m:6.2f} MB"
        )

    baselines = ["default_docker", "static_cap", "reactive_only"]
    common_blocks = sorted(set.intersection(*(set(data[m].keys()) for m in modes))) if all(data[m] for m in modes) else []
    common_pairs = sorted(set.intersection(*(set(paired_rep_block[m].keys()) for m in modes))) if all(paired_rep_block[m] for m in modes) else []

    if len(common_blocks) >= 2:
        for metric_key, metric_label in (
            ("kwh", "Container Energy kWh"),
            ("e_req_mj", "Energy per Request (E_req mJ/req)"),
            ("elp_mean", "ELP based on Mean RT (kWh*ms)"),
        ):
            log(f"\n=== 2A. PAIRED WILCOXON (N={len(common_blocks)} BLOCK MEANS) + COHEN'S d_z + HOLM ({metric_label}) ===")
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

        if len(common_pairs) > len(common_blocks):
            log(f"\n=== 2B. PAIRED WILCOXON (N={len(common_pairs)} REP×BLOCK PAIRS) + HOLM (Container Energy & E_req) ===")
            for metric_key, metric_label in (("kwh", "Energy kWh"), ("e_req_mj", "E_req mJ/req")):
                raw_ps, results = [], []
                hecf_vals = [paired_rep_block["full_hecf"][k][metric_key] for k in common_pairs]
                for base in baselines:
                    base_vals = [paired_rep_block[base][k][metric_key] for k in common_pairs]
                    w, p = wilcoxon_signed_rank_exact(hecf_vals, base_vals)
                    d_z = cohens_d_paired(hecf_vals, base_vals)
                    mean_base = mean(base_vals)
                    pct_diff = ((mean(hecf_vals) - mean_base) / mean_base * 100.0) if mean_base > 0 else 0.0
                    raw_ps.append(p)
                    results.append((base, pct_diff, w, p, d_z))
                adj_ps = holm_adjust(raw_ps)
                for (base, pct_diff, w, p, d_z), p_holm in zip(results, adj_ps):
                    log(f"[{metric_label:<12}] full_hecf vs {base:<14}: Δ={pct_diff:+6.2f}% | W={w:5.1f} | p_raw={p:.6f} | p_Holm={p_holm:.6f} | d_z={d_z:+.3f}")

        if phase_stats:
            log("\n=== 3. PER-PHASE RESOURCE STABILITY (H1) & LATENCY BREAKDOWN ===")
            log(f"{'Mode':<15} | {'Phase':<16} | {'CPU Mean±SD (CV%)':<24} | {'Power (W)':<10} | {'Mean RT':<9} | {'P95 RT':<9}")
            log("-" * 96)
            for pkey in ("phase1_idle", "phase2_steady", "phase3_burst", "phase4_overload"):
                for m in modes:
                    st = phase_stats[m][pkey]
                    if not st["cpu"]:
                        continue
                    cm, cs = mean(st["cpu"]), std_sample(st["cpu"])
                    cv = (cs / cm * 100.0) if cm > 0.1 else 0.0
                    pm = mean(st["power"])
                    mrt = f"{mean(st['mean_rt']):6.1f}ms" if st["mean_rt"] else "   N/A  "
                    p95 = f"{mean(st['p95_rt']):6.1f}ms" if st["p95_rt"] else "   N/A  "
                    log(f"{m:<15} | {pkey:<16} | {cm:5.1f}±{cs:4.1f}% ({cv:5.1f}%) | {pm:8.3f} W | {mrt:<9} | {p95:<9}")

        log("\n=== 4. GATE 2 VERIFICATION CHECKLIST (TAHAP B -> TAHAP B+) ===")
        hecf_oh = mean([data["full_hecf"][b]["oh"] for b in common_blocks])
        hecf_p95 = mean([data["full_hecf"][b]["p95_rt"] for b in common_blocks])
        hecf_rt = mean([data["full_hecf"][b]["mean_rt"] for b in common_blocks])
        reac_rt = mean([data["reactive_only"][b]["mean_rt"] for b in common_blocks])
        hecf_elpm = mean([data["full_hecf"][b]["elp_mean"] for b in common_blocks])
        reac_elpm = mean([data["reactive_only"][b]["elp_mean"] for b in common_blocks])
        log(f"- Guardrail triggers across session : {total_gr} (Target >= 1)")
        log(f"- Tier 1 (Aggressive) triggers      : {total_t1} (Target >= 1)")
        log(f"- Micro-Freeze triggers             : {total_mf} (Target >= 1)")
        log(f"- HECF Overhead Mean                : {hecf_oh:.2f}% (Target < 5.0%)")
        log(f"- Total HTTP Failures               : {total_fails} (Target == 0)")
        log(f"- HECF P95 Latency                  : {hecf_p95:.1f} ms (Target < 500 ms)")
        log(f"- HECF vs Reactive Mean RT Ratio    : {(hecf_rt / reac_rt if reac_rt > 0 else 1.0):.3f}x (Target <= 1.05x)")
        log(f"- HECF vs Reactive ELP (Mean RT)    : {hecf_elpm:.5f} vs {reac_elpm:.5f} ({((hecf_elpm - reac_elpm) / reac_elpm * 100.0) if reac_elpm > 0 else 0.0:+.2f}%)")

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
