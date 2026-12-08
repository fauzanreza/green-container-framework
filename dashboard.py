import os
import csv
import json
import platform
from functools import wraps
from flask import Flask, render_template_string, jsonify, request, send_file, g, make_response
from framework.dashboard_auth import DashboardAuthManager
from framework.modes import OperationMode

app = Flask(__name__)
auth_manager = DashboardAuthManager()


@app.after_request
def _apply_owasp_security_headers(response):
    """OWASP Secure Headers for Dashboard UI and API responses."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Pragma"] = "no-cache"
    return response

HTML_TEMPLATE = """
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>HECF Dashboard</title>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">
    <link href="https://cdn.jsdelivr.net/npm/bootstrap@5.3.0/dist/css/bootstrap.min.css" rel="stylesheet">
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        :root {
            --primary: #1a56db;
            --primary-light: #ebf0ff;
            --accent: #0d9488;
            --accent-light: #e6fffa;
            --warning: #d97706;
            --warning-light: #fef3c7;
            --danger: #dc2626;
            --danger-light: #fee2e2;
            --purple: #7c3aed;
            --purple-light: #f5f3ff;
            --bg: #f1f5f9;
            --surface: #ffffff;
            --border: #e2e8f0;
            --text: #0f172a;
            --text-muted: #64748b;
            --shadow: 0 1px 3px rgba(0,0,0,0.08), 0 1px 2px rgba(0,0,0,0.05);
            --shadow-md: 0 4px 6px -1px rgba(0,0,0,0.07), 0 2px 4px -1px rgba(0,0,0,0.05);
        }
        *, *::before, *::after { box-sizing: border-box; }
        body {
            background: var(--bg);
            color: var(--text);
            font-family: 'Inter', sans-serif;
            font-size: 14px;
            min-height: 100vh;
        }
        /* ---- NAVBAR ---- */
        .topbar {
            background: var(--surface);
            border-bottom: 1px solid var(--border);
            padding: 0 24px;
            height: 56px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            position: sticky;
            top: 0;
            z-index: 100;
            box-shadow: var(--shadow);
        }
        .brand { font-weight: 700; font-size: 1.1rem; color: var(--primary); letter-spacing: -0.3px; }
        .brand span { color: var(--text); }
        .host-chips { display: flex; gap: 8px; align-items: center; }
        .chip {
            background: var(--bg);
            border: 1px solid var(--border);
            border-radius: 20px;
            padding: 3px 10px;
            font-size: 12px;
            font-weight: 500;
            color: var(--text-muted);
        }
        .btn-export {
            background: var(--primary-light);
            color: var(--primary);
            border: 1px solid #c7d7fb;
            border-radius: 8px;
            padding: 5px 14px;
            font-size: 12px;
            font-weight: 600;
            text-decoration: none;
            transition: all .15s;
        }
        .btn-export:hover { background: var(--primary); color: #fff; }
        .status-badge {
            display: flex;
            align-items: center;
            gap: 6px;
            font-size: 12px;
            font-weight: 600;
            color: var(--accent);
        }
        .status-dot {
            width: 8px; height: 8px;
            border-radius: 50%;
            background: var(--accent);
            animation: pulse-dot 2s infinite;
        }
        @keyframes pulse-dot {
            0%, 100% { opacity: 1; }
            50% { opacity: 0.3; }
        }
        .status-dot.inactive { background: #94a3b8; animation: none; }
        /* ---- TOGGLE ---- */
        .switch { position: relative; display: inline-block; width: 42px; height: 24px; }
        .switch input { opacity: 0; width: 0; height: 0; }
        .slider {
            position: absolute; cursor: pointer;
            top: 0; left: 0; right: 0; bottom: 0;
            background: #cbd5e1; border-radius: 24px; transition: .3s;
        }
        .slider:before {
            position: absolute; content: "";
            height: 18px; width: 18px;
            left: 3px; bottom: 3px;
            background: white; border-radius: 50%; transition: .3s;
        }
        input:checked + .slider { background: var(--accent); }
        input:checked + .slider:before { transform: translateX(18px); }
        /* ---- LAYOUT ---- */
        .page { padding: 24px; max-width: 1400px; margin: 0 auto; }
        /* ---- METRIC CARDS ---- */
        .metric-grid {
            display: grid;
            grid-template-columns: repeat(5, 1fr);
            gap: 16px;
            margin-bottom: 24px;
        }
        .metric-card {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 20px;
            box-shadow: var(--shadow);
        }
        .metric-card .label {
            font-size: 11px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.8px;
            color: var(--text-muted);
            margin-bottom: 8px;
        }
        .metric-card .value {
            font-size: 1.8rem;
            font-weight: 700;
            line-height: 1;
            margin-bottom: 4px;
        }
        .metric-card .sub { font-size: 11px; color: var(--text-muted); }
        .metric-card .badge-layer {
            float: right;
            background: var(--primary-light);
            color: var(--primary);
            border-radius: 6px;
            padding: 2px 7px;
            font-size: 10px;
            font-weight: 600;
        }
        .v-cpu { color: var(--primary); }
        .v-ram { color: var(--purple); }
        .v-energy { color: var(--warning); }
        .v-latency { color: var(--accent); }
        .v-overhead { color: var(--danger); }
        /* ---- PANELS ---- */
        .panel {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 12px;
            box-shadow: var(--shadow);
        }
        .panel-header {
            padding: 16px 20px;
            border-bottom: 1px solid var(--border);
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .panel-header h6 {
            margin: 0;
            font-weight: 600;
            font-size: 14px;
            color: var(--text);
        }
        .panel-body { padding: 20px; }
        .panel-tag {
            background: var(--accent-light);
            color: var(--accent);
            border-radius: 6px;
            padding: 2px 8px;
            font-size: 11px;
            font-weight: 600;
        }
        /* ---- INSIGHTS ---- */
        .insight-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 6px;
        }
        .insight-label { font-size: 12px; color: var(--text-muted); }
        .insight-val { font-size: 13px; font-weight: 700; }
        .progress-thin {
            height: 5px;
            background: var(--border);
            border-radius: 4px;
            overflow: hidden;
            margin-bottom: 16px;
        }
        .progress-fill { height: 100%; border-radius: 4px; transition: width .4s; }
        .status-box {
            background: #f0fdf4;
            border: 1px solid #bbf7d0;
            border-radius: 10px;
            padding: 14px;
            display: flex;
            align-items: center;
            gap: 12px;
            margin-top: auto;
        }
        .status-box .icon { font-size: 1.6rem; }
        .status-box .title { font-weight: 600; font-size: 13px; color: #15803d; }
        .status-box .desc { font-size: 11px; color: #4ade80; }
        /* ---- TABLE ---- */
        .table { font-size: 13px; }
        .table th {
            background: #f8fafc;
            color: var(--text-muted);
            font-weight: 600;
            font-size: 11px;
            text-transform: uppercase;
            letter-spacing: 0.5px;
            border-bottom: 1px solid var(--border);
            padding: 10px 14px;
        }
        .table td { padding: 10px 14px; border-bottom: 1px solid #f1f5f9; vertical-align: middle; }
        .table tr:last-child td { border-bottom: none; }
        .table tr:hover td { background: #f8fafc; }
        .badge-tier {
            padding: 3px 8px;
            border-radius: 5px;
            font-size: 11px;
            font-weight: 700;
        }
        .tier-agg { background: #fee2e2; color: #dc2626; }
        .tier-bal { background: #fef3c7; color: #d97706; }
        .tier-soft { background: #dcfce7; color: #16a34a; }
        .tier-na { background: #f1f5f9; color: #94a3b8; }
        .badge-action {
            padding: 3px 8px;
            border-radius: 5px;
            font-size: 11px;
            font-weight: 600;
        }
        .act-guardrail { background: #fee2e2; color: #dc2626; }
        .act-agg { background: #fef9c3; color: #92400e; }
        .act-bal { background: #dbeafe; color: #1d4ed8; }
        .act-soft { background: #dcfce7; color: #15803d; }
        .act-micro { background: #e0f2fe; color: #0369a1; }
        .act-other { background: #f1f5f9; color: #64748b; }
        /* ---- CHART ---- */
        #resourceChart { max-height: 300px; }

        /* ---- CHART & LEGEND ---- */
        #resourceChart { min-height: 250px; }

        /* ---- MANAGED CONTAINERS PANEL ---- */
        .target-panel {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 12px;
            box-shadow: var(--shadow);
            margin-bottom: 24px;
        }
        .target-mode-badge {
            display: inline-flex;
            align-items: center;
            gap: 5px;
            padding: 3px 10px;
            border-radius: 20px;
            font-size: 11px;
            font-weight: 700;
        }
        .mode-all { background: #fef3c7; color: #92400e; }
        .mode-whitelist { background: #dcfce7; color: #15803d; }
        .btn-add-container {
            background: var(--primary);
            color: #fff;
            border: none;
            border-radius: 8px;
            padding: 7px 16px;
            font-size: 12px;
            font-weight: 600;
            cursor: pointer;
            transition: all 0.15s;
            font-family: inherit;
        }
        .btn-add-container:hover { background: #1447b5; }
        /* Managed chip */
        .m-chip {
            display: inline-flex;
            align-items: center;
            gap: 6px;
            background: #f0fdf4;
            border: 1.5px solid #86efac;
            color: #15803d;
            border-radius: 20px;
            padding: 5px 10px 5px 12px;
            font-size: 12px;
            font-weight: 600;
        }
        .m-chip .rm-btn {
            background: none;
            border: none;
            cursor: pointer;
            color: #dc2626;
            font-size: 14px;
            line-height: 1;
            padding: 0 2px;
            border-radius: 50%;
            transition: background 0.15s;
        }
        .m-chip .rm-btn:hover { background: #fee2e2; }
        /* Modal list item */
        .modal-item {
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 9px 12px;
            border-radius: 8px;
            margin-bottom: 4px;
            cursor: pointer;
            transition: background 0.15s;
            border: 1.5px solid transparent;
        }
        .modal-item:hover { background: #f0fdf4; border-color: #86efac; }
        .modal-item.is-managed { background: #f0fdf4; border-color: #86efac; cursor: default; }
        .modal-item .mi-name { font-size: 13px; font-weight: 600; color: var(--text); }
        .modal-item .mi-img { font-size: 11px; color: var(--text-muted); margin-top:1px; }
        .modal-item .mi-btn {
            font-size: 11px;
            font-weight: 700;
            padding: 4px 12px;
            border-radius: 6px;
            border: none;
            cursor: pointer;
            font-family: inherit;
        }
        .modal-item .mi-btn.add { background: #dcfce7; color: #15803d; }
        .modal-item .mi-btn.add:hover { background: #22c55e; color: #fff; }
        .modal-item .mi-btn.remove { background: #fee2e2; color: #dc2626; }
        .modal-item .mi-btn.remove:hover { background: #dc2626; color: #fff; }
        .custom-legend {
            display: flex;
            flex-wrap: wrap;
            gap: 8px;
            max-height: 80px;
            overflow-y: auto;
            padding: 8px;
            background: #f8fafc;
            border-radius: 8px;
            margin-bottom: 12px;
            border: 1px solid var(--border);
        }
        .legend-item {
            display: flex;
            align-items: center;
            gap: 4px;
            font-size: 11px;
            cursor: pointer;
            padding: 2px 6px;
            border-radius: 4px;
            transition: background 0.2s;
        }
        .legend-item:hover { background: #e2e8f0; }
        .legend-color { width: 10px; height: 10px; border-radius: 2px; }

        /* ---- HOST RESOURCE CARDS ---- */
        .host-grid {
            display: grid;
            grid-template-columns: 1fr 1fr 1fr;
            gap: 16px;
            margin-bottom: 24px;
        }
        .host-card {
            background: var(--surface);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 20px;
            box-shadow: var(--shadow);
        }
        .host-card .hc-title {
            font-size: 11px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.8px;
            color: var(--text-muted);
            margin-bottom: 14px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }
        .host-card .hc-tag {
            background: var(--bg);
            border: 1px solid var(--border);
            border-radius: 6px;
            padding: 2px 7px;
            font-size: 10px;
            font-weight: 600;
            color: var(--text-muted);
            text-transform: none;
            letter-spacing: 0;
        }
        .cpu-core-grid {
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
            gap: 8px;
        }
        .core-row {
            display: flex;
            align-items: center;
            gap: 8px;
        }
        .core-label {
            font-size: 12px;
            font-weight: 600;
            color: var(--text-muted);
            min-width: 46px;
        }
        .core-bar {
            flex: 1;
            height: 8px;
            background: var(--bg);
            border-radius: 6px;
            overflow: hidden;
        }
        .core-bar-fill {
            height: 100%;
            border-radius: 6px;
            transition: width 0.8s ease;
            background: linear-gradient(90deg, #22c55e, #16a34a);
        }
        .core-bar-fill.hot { background: linear-gradient(90deg, #f59e0b, #ef4444); }
        .core-pct {
            font-size: 12px;
            font-weight: 600;
            color: var(--text);
            min-width: 42px;
            text-align: right;
        }
        .mem-block { margin-bottom: 14px; }
        .mem-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 6px;
        }
        .mem-label { font-size: 12px; font-weight: 500; color: var(--text-muted); }
        .mem-val { font-size: 13px; font-weight: 700; color: var(--text); }
        .mem-bar {
            height: 10px;
            background: var(--bg);
            border-radius: 6px;
            overflow: hidden;
        }
        .mem-bar-fill {
            height: 100%;
            border-radius: 6px;
            transition: width 0.8s ease;
        }
        .mem-bar-fill.ram { background: linear-gradient(90deg, #7c3aed, #a78bfa); }
        .mem-bar-fill.swap { background: linear-gradient(90deg, #d97706, #fbbf24); }
        .sys-stat-row {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 8px 0;
            border-bottom: 1px solid var(--bg);
        }
        .sys-stat-row:last-child { border-bottom: none; }
        .sys-label { font-size: 12px; color: var(--text-muted); }
        .sys-val { font-size: 13px; font-weight: 700; color: var(--text); }
    </style>

</head>
<body>

<nav class="topbar">
    <div class="d-flex align-items-center gap-3">
        <div class="brand">HECF <span>Framework</span></div>
        <div class="host-chips">
            <span class="chip" id="host-name">…</span>
            <span class="chip" id="host-cpu">… vCPU</span>
            <span class="chip" id="host-ram">… GB RAM</span>
        </div>
    </div>
    <div class="d-flex align-items-center gap-3">
        <span class="chip" id="auth-role-badge" style="background:#f1f5f9;color:#475569;font-weight:600;">🔒 Read-Only</span>
        <button id="btn-auth-login" onclick="openAuthModal()" style="background:var(--primary);color:#fff;border:none;border-radius:8px;padding:5px 12px;font-size:12px;font-weight:600;cursor:pointer;">Admin Login</button>
        <button id="btn-audit-logs" onclick="openAuditModal()" style="display:none;background:var(--purple-light);color:var(--purple);border:1px solid #ddd6fe;border-radius:8px;padding:5px 12px;font-size:12px;font-weight:600;cursor:pointer;">📜 Audit Log</button>
        <button id="btn-auth-logout" onclick="doLogout()" style="display:none;background:var(--danger-light);color:var(--danger);border:1px solid #fecaca;border-radius:8px;padding:5px 12px;font-size:12px;font-weight:600;cursor:pointer;">Logout</button>
        <a href="/api/download-csv" class="btn-export" target="_blank">⬇ Export CSV</a>
        <div class="status-badge">
            <div class="status-dot" id="status-dot"></div>
            <span id="status-text">FRAMEWORK ACTIVE</span>
        </div>
        <label class="switch mb-0" title="Requires Admin + MFA">
            <input type="checkbox" id="frameworkToggle" checked onchange="toggleFramework()">
            <span class="slider"></span>
        </label>
    </div>
</nav>

<div class="page">
    <!-- 5 Core Metrics -->
    <div class="metric-grid mb-4">
        <div class="metric-card">
            <div class="label">1. CPU Utilization <span class="badge-layer">Metric 1</span></div>
            <div class="value v-cpu" id="cpu-mean">-- %</div>
            <div class="sub">Avg across targets</div>
        </div>
        <div class="metric-card">
            <div class="label">2. RAM Usage <span class="badge-layer">Metric 2</span></div>
            <div class="value v-ram" id="mem-mean">-- %</div>
            <div class="sub">Avg across targets</div>
        </div>
        <div class="metric-card">
            <div class="label">3. Energy Cons. <span class="badge-layer">Metric 3</span></div>
            <div class="value v-energy" id="energy-total">-- kWh</div>
            <div class="sub">Total accumulated</div>
        </div>
        <div class="metric-card">
            <div class="label">4. Web Latency <span class="badge-layer">Metric 4</span></div>
            <div class="value v-latency" id="latency-p95">N/A</div>
            <div class="sub">Tracked via Locust</div>
        </div>
        <div class="metric-card">
            <div class="label">5. FW Overhead <span class="badge-layer">Metric 5</span></div>
            <div class="value v-overhead" id="overhead-mean">-- %</div>
            <div class="sub">HECF CPU (target &lt;5%)</div>
        </div>

    </div>

    <!-- Host Resource Overview -->
    <div class="host-grid">
        <div class="host-card">
            <div class="hc-title">CPU Cores <span class="hc-tag" id="hc-cpu-tag">0 cores</span></div>
            <div class="cpu-core-grid" id="htop-cpus">
                <div class="text-muted" style="font-size:12px;">Loading…</div>
            </div>
        </div>
        <div class="host-card">
            <div class="hc-title">Memory &amp; Swap <span class="hc-tag">/proc/meminfo</span></div>
            <div class="mem-block">
                <div class="mem-header">
                    <span class="mem-label">RAM</span>
                    <span class="mem-val" id="htop-mem-text">0 / 0 GB</span>
                </div>
                <div class="mem-bar"><div class="mem-bar-fill ram" id="htop-mem-bar" style="width:0%"></div></div>
            </div>
            <div class="mem-block">
                <div class="mem-header">
                    <span class="mem-label">Swap</span>
                    <span class="mem-val" id="htop-swp-text">0 / 0 GB</span>
                </div>
                <div class="mem-bar"><div class="mem-bar-fill swap" id="htop-swp-bar" style="width:0%"></div></div>
            </div>
        </div>
        <div class="host-card">
            <div class="hc-title">System <span class="hc-tag">/proc</span></div>
            <div class="sys-stat-row">
                <span class="sys-label">Tasks</span>
                <span class="sys-val" id="htop-tasks">0</span>
            </div>
            <div class="sys-stat-row">
                <span class="sys-label">Load Avg (1 / 5 / 15 min)</span>
                <span class="sys-val" id="htop-load">0.00 / 0.00 / 0.00</span>
            </div>
            <div class="sys-stat-row">
                <span class="sys-label">Uptime</span>
                <span class="sys-val" id="htop-uptime">0 days, 00:00:00</span>
            </div>
        </div>
    </div>

    <div class="row g-4 mb-4">

        <!-- Chart -->
        <div class="col-md-8">
            <div class="panel h-100">
                <div class="panel-header">
                    <h6>Live Resource Trend</h6>
                    <span class="panel-tag">HECF Monitoring</span>
                </div>

                <div class="panel-body">
                    <div id="customLegend" class="custom-legend"></div>
                    <canvas id="resourceChart"></canvas>

                </div>
            </div>
        </div>
        <!-- Insights -->
        <div class="col-md-4">
            <div class="panel h-100">
                <div class="panel-header"><h6>Control Plane Insights</h6></div>
                <div class="panel-body d-flex flex-column" style="min-height:320px;">
                    <div>
                        <div class="insight-row">
                            <span class="insight-label">Spike Ratio (P95/P50)</span>
                            <span class="insight-val text-primary" id="avg-spike">--</span>
                        </div>
                        <div class="progress-thin">
                            <div class="progress-fill bg-primary" id="spike-bar" style="width:0%"></div>
                        </div>
                        <p style="font-size:11px;color:var(--text-muted);">Dictates Tier classification (Layer 3B)</p>

                        <div class="insight-row">
                            <span class="insight-label">Guardrail Interventions</span>
                            <span class="insight-val text-danger" id="guardrail-count">0</span>
                        </div>
                        <p style="font-size:11px;color:var(--text-muted);">Emergency caps applied (Layer 3A)</p>
                    </div>

                    <!-- MICRO-FREEZE INSIGHTS -->
                    <hr style="border-color: var(--border); margin: 12px 0;">
                    <div>
                        <div class="insight-row">
                            <span class="insight-label">Micro-Freezes (Idle 0% CPU)</span>
                            <span class="insight-val" style="color: #0ea5e9;" id="freeze-count">0</span>
                        </div>
                        <p style="font-size:11px;color:var(--text-muted);">Containers frozen at 0% CPU during idle (Layer 4)</p>
                    </div>
                    <!-- END MICRO-FREEZE INSIGHTS -->

                    <div class="status-box mt-auto">
                        <div class="icon">🚀</div>
                        <div>
                            <div class="title">Framework Active</div>
                            <div class="desc">Adaptive Shaping via cgroups v2</div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    </div>

    <!-- Managed Containers Panel -->
    <div class="target-panel">
        <div class="panel-header">
            <div class="d-flex align-items-center gap-3">
                <h6 style="margin:0;">🎯 HECF Managed Containers</h6>
                <span class="target-mode-badge mode-all" id="target-mode-badge">⚡ All Containers (no filter)</span>
            </div>
            <button class="btn-add-container" onclick="openAddModal()" id="btn-add-container">
                + Add Container
            </button>
        </div>
        <!-- Managed chips -->
        <div style="padding: 14px 20px 6px;">
            <div style="font-size:11px;font-weight:600;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.6px;margin-bottom:10px;">✅ Managed by HECF</div>
            <div id="managed-chips" style="display:flex;flex-wrap:wrap;gap:8px;min-height:36px;align-items:center;">
                <span style="color:var(--text-muted);font-size:12px;font-style:italic;">Loading…</span>
            </div>
        </div>
        <div style="padding:0 20px 16px;">
            <p style="font-size:11px;color:var(--text-muted);margin:8px 0 0;" id="target-hint"></p>
        </div>
    </div>

    <!-- Add Container Modal -->
    <div id="add-modal-overlay" style="display:none;position:fixed;inset:0;background:rgba(15,23,42,0.5);z-index:1000;align-items:center;justify-content:center;">
        <div style="background:#fff;border-radius:16px;width:520px;max-width:95vw;box-shadow:0 20px 60px rgba(0,0,0,0.2);overflow:hidden;">
            <div style="padding:20px 24px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;">
                <div>
                    <div style="font-size:15px;font-weight:700;color:var(--text);">Add Container to HECF</div>
                    <div style="font-size:12px;color:var(--text-muted);margin-top:2px;">Select containers to optimize, or type a name manually</div>
                </div>
                <button onclick="closeAddModal()" style="background:none;border:none;font-size:20px;cursor:pointer;color:var(--text-muted);line-height:1;padding:4px;">&times;</button>
            </div>
            <!-- Search -->
            <div style="padding:16px 24px 8px;">
                <input type="text" id="modal-search" placeholder="🔍  Search container name…"
                    oninput="filterModalList()"
                    style="width:100%;padding:9px 14px;border:1.5px solid var(--border);border-radius:10px;font-size:13px;outline:none;font-family:inherit;">
            </div>
            <!-- Container list -->
            <div id="modal-list" style="max-height:280px;overflow-y:auto;padding:4px 24px 8px;"></div>
            <!-- Manual input -->
            <div style="padding:12px 24px;border-top:1px dashed var(--border);">
                <div style="font-size:11px;font-weight:600;color:var(--text-muted);text-transform:uppercase;letter-spacing:0.6px;margin-bottom:8px;">Or type a container name manually</div>
                <div style="display:flex;gap:8px;">
                    <input type="text" id="manual-container-input" placeholder="e.g. bench-json"
                        style="flex:1;padding:8px 12px;border:1.5px solid var(--border);border-radius:8px;font-size:13px;outline:none;font-family:inherit;"
                        onkeydown="if(event.key==='Enter') addManualContainer()">
                    <button onclick="addManualContainer()" style="background:var(--primary);color:#fff;border:none;border-radius:8px;padding:8px 16px;font-size:12px;font-weight:600;cursor:pointer;">Add</button>
                </div>
            </div>
            <div style="padding:12px 24px 20px;text-align:right;border-top:1px solid var(--border);">
                <button onclick="closeAddModal()" style="background:var(--bg);border:1px solid var(--border);border-radius:8px;padding:8px 18px;font-size:13px;cursor:pointer;font-family:inherit;">Done</button>
            </div>
        </div>
    </div>


    <!-- Admin Login + TOTP MFA Modal (OWASP Authentication & MFA) -->
    <div id="auth-modal-overlay" style="display:none;position:fixed;inset:0;background:rgba(15,23,42,0.55);z-index:1100;align-items:center;justify-content:center;">
        <div style="background:#fff;border-radius:16px;width:420px;max-width:95vw;box-shadow:0 20px 60px rgba(0,0,0,0.25);overflow:hidden;">
            <div style="padding:20px 24px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;">
                <div>
                    <div style="font-size:15px;font-weight:700;color:var(--text);">🔐 Admin Authentication &amp; MFA</div>
                    <div style="font-size:12px;color:var(--text-muted);margin-top:2px;">Required for mutating whitelist, priority, or mode</div>
                </div>
                <button onclick="closeAuthModal()" style="background:none;border:none;font-size:20px;cursor:pointer;color:var(--text-muted);">&times;</button>
            </div>
            <div style="padding:20px 24px;">
                <div id="auth-error" style="display:none;background:#fee2e2;color:#b91c1c;border:1px solid #fecaca;border-radius:8px;padding:8px 12px;font-size:12px;margin-bottom:12px;"></div>
                <div id="auth-step-creds">
                    <div style="margin-bottom:12px;">
                        <label style="font-size:12px;font-weight:600;color:var(--text-muted);display:block;margin-bottom:4px;">Username</label>
                        <input type="text" id="auth-username" value="admin" autocomplete="username" style="width:100%;padding:9px 12px;border:1.5px solid var(--border);border-radius:8px;font-size:13px;">
                    </div>
                    <div style="margin-bottom:12px;">
                        <label style="font-size:12px;font-weight:600;color:var(--text-muted);display:block;margin-bottom:4px;">Password</label>
                        <input type="password" id="auth-password" autocomplete="current-password" placeholder="Enter password" style="width:100%;padding:9px 12px;border:1.5px solid var(--border);border-radius:8px;font-size:13px;">
                    </div>
                    <div style="margin-bottom:16px;">
                        <label style="font-size:12px;font-weight:600;color:var(--text-muted);display:block;margin-bottom:4px;">TOTP 6-Digit Code (Authenticator App)</label>
                        <input type="text" id="auth-totp" inputmode="numeric" maxlength="6" placeholder="123456 (optional here, prompted next if blank)" style="width:100%;padding:9px 12px;border:1.5px solid var(--border);border-radius:8px;font-size:13px;letter-spacing:2px;" onkeydown="if(event.key==='Enter') doLogin()">
                    </div>
                    <button onclick="doLogin()" style="width:100%;background:var(--primary);color:#fff;border:none;border-radius:8px;padding:10px;font-size:13px;font-weight:600;cursor:pointer;">Sign In</button>
                </div>
                <div id="auth-step-mfa" style="display:none;">
                    <p style="font-size:12px;color:var(--text-muted);margin-bottom:12px;">Password verified. Enter the 6-digit RFC 6238 TOTP code from your authenticator app to complete Admin MFA:</p>
                    <input type="text" id="auth-mfa-code" inputmode="numeric" maxlength="6" placeholder="000000" style="width:100%;padding:10px 12px;border:1.5px solid var(--border);border-radius:8px;font-size:16px;letter-spacing:4px;text-align:center;margin-bottom:14px;" onkeydown="if(event.key==='Enter') doVerifyMfa()">
                    <button onclick="doVerifyMfa()" style="width:100%;background:var(--accent);color:#fff;border:none;border-radius:8px;padding:10px;font-size:13px;font-weight:600;cursor:pointer;">Verify TOTP MFA</button>
                </div>
            </div>
        </div>
    </div>

    <!-- Audit Log Modal (Admin + MFA Only) -->
    <div id="audit-modal-overlay" style="display:none;position:fixed;inset:0;background:rgba(15,23,42,0.55);z-index:1100;align-items:center;justify-content:center;">
        <div style="background:#fff;border-radius:16px;width:760px;max-width:95vw;box-shadow:0 20px 60px rgba(0,0,0,0.25);overflow:hidden;">
            <div style="padding:18px 24px;border-bottom:1px solid var(--border);display:flex;justify-content:space-between;align-items:center;">
                <div style="font-size:15px;font-weight:700;color:var(--text);">📜 Security &amp; Configuration Audit Log</div>
                <button onclick="closeAuditModal()" style="background:none;border:none;font-size:20px;cursor:pointer;color:var(--text-muted);">&times;</button>
            </div>
            <div style="max-height:420px;overflow-y:auto;padding:12px 20px;">
                <table class="table table-sm mb-0">
                    <thead><tr><th>Timestamp (UTC)</th><th>Actor</th><th>Role</th><th>Action</th><th>Resource</th><th>Status</th></tr></thead>
                    <tbody id="audit-log-body"><tr><td colspan="6" class="text-center text-muted py-3">Loading…</td></tr></tbody>
                </table>
            </div>
        </div>
    </div>

    <!-- Container Table -->
    <div class="panel">
        <div class="panel-header">
            <h6>Active Container Tracking — HECF 4-Layer Anatomy</h6>
            <span style="font-size:12px;color:var(--text-muted);" id="container-count"></span>
        </div>
        <div class="table-responsive">
            <table class="table mb-0">
                <thead>
                    <tr>
                        <th>Container (Target)</th>
                        <th>L2: CPU %</th>
                        <th>L2: MEM %</th>
                        <th>Priority</th>
                        <th>L3B: Tier Class</th>
                        <th>L3C: EMA Pred.</th>
                        <th>L4: Shaper Action</th>
                        <th>Power (W)</th>
                    </tr>
                </thead>
                <tbody id="container-table-body">
                    <tr><td colspan="7" class="text-center text-muted py-4">Waiting for HECF engine data…</td></tr>
                </tbody>
            </table>
        </div>
    </div>
</div>

<script>
// Host info
fetch('/api/system-info').then(r=>r.json()).then(d=>{
    document.getElementById('host-name').innerText = d.hostname || 'Node';
    document.getElementById('host-cpu').innerText = (d.vcpus||'?') + ' vCPU';
    document.getElementById('host-ram').innerText = d.ram_mb ? (d.ram_mb/1024).toFixed(1)+' GB RAM' : '? GB RAM';
});

// Framework toggle state
fetch('/api/status').then(r=>r.json()).then(d=>{
    const t = document.getElementById('frameworkToggle');
    t.checked = d.active;
    updateStatusUI(d.active);
});

function updateStatusUI(active) {
    const dot = document.getElementById('status-dot');
    const txt = document.getElementById('status-text');
    if (active) {
        dot.classList.remove('inactive');
        txt.innerText = 'FRAMEWORK ACTIVE';
        txt.style.color = 'var(--accent)';
    } else {
        dot.classList.add('inactive');
        txt.innerText = 'FRAMEWORK INACTIVE';
        txt.style.color = 'var(--text-muted)';
    }
}

// === OWASP Auth + RBAC + TOTP MFA Client State ===
function getAuthToken() { return sessionStorage.getItem('hecf_auth_token') || ''; }
function setAuthToken(tok) { if (tok) sessionStorage.setItem('hecf_auth_token', tok); else sessionStorage.removeItem('hecf_auth_token'); }

async function authFetch(url, options = {}) {
    const headers = Object.assign({}, options.headers || {});
    const tok = getAuthToken();
    if (tok) headers['Authorization'] = 'Bearer ' + tok;
    const res = await fetch(url, Object.assign({}, options, { headers, credentials: 'same-origin' }));
    if (res.status === 401 || res.status === 403) {
        const errData = await res.clone().json().catch(() => ({}));
        openAuthModal(errData.error || 'Admin + MFA authentication required.');
    }
    return res;
}

async function refreshAuthUI() {
    try {
        const res = await fetch('/api/auth/me', {
            headers: getAuthToken() ? { 'Authorization': 'Bearer ' + getAuthToken() } : {},
            credentials: 'same-origin'
        });
        const d = await res.json();
        const badge = document.getElementById('auth-role-badge');
        const btnLogin = document.getElementById('btn-auth-login');
        const btnLogout = document.getElementById('btn-auth-logout');
        const btnAudit = document.getElementById('btn-audit-logs');
        if (d.authenticated && d.role === 'admin' && d.mfa_verified) {
            badge.textContent = '🛡️ ' + d.username + ' (Admin + MFA)';
            badge.style.background = '#dcfce7'; badge.style.color = '#15803d';
            btnLogin.style.display = 'none';
            btnLogout.style.display = 'inline-block';
            btnAudit.style.display = 'inline-block';
        } else if (d.authenticated) {
            badge.textContent = '🔑 ' + d.username + ' (' + d.role + (d.role === 'admin' ? ' — MFA Pending' : ' — Read-Only') + ')';
            badge.style.background = '#fef3c7'; badge.style.color = '#92400e';
            btnLogin.style.display = 'inline-block';
            btnLogout.style.display = 'inline-block';
            btnAudit.style.display = 'none';
        } else {
            badge.textContent = '🔒 Read-Only';
            badge.style.background = '#f1f5f9'; badge.style.color = '#475569';
            btnLogin.style.display = 'inline-block';
            btnLogout.style.display = 'none';
            btnAudit.style.display = 'none';
        }
    } catch (e) {}
}

window.openAuthModal = function(msg) {
    document.getElementById('auth-modal-overlay').style.display = 'flex';
    document.getElementById('auth-step-creds').style.display = 'block';
    document.getElementById('auth-step-mfa').style.display = 'none';
    const errEl = document.getElementById('auth-error');
    if (msg) { errEl.textContent = msg; errEl.style.display = 'block'; } else { errEl.style.display = 'none'; }
};
window.closeAuthModal = function() { document.getElementById('auth-modal-overlay').style.display = 'none'; };

window.doLogin = async function() {
    const username = document.getElementById('auth-username').value.trim();
    const password = document.getElementById('auth-password').value;
    const totp_code = document.getElementById('auth-totp').value.trim();
    const errEl = document.getElementById('auth-error');
    errEl.style.display = 'none';
    const res = await fetch('/api/auth/login', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        credentials: 'same-origin',
        body: JSON.stringify({ username, password, totp_code })
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) {
        errEl.textContent = d.error || ('Login failed (HTTP ' + res.status + ')');
        errEl.style.display = 'block';
        return;
    }
    setAuthToken(d.token);
    if (d.mfa_required) {
        document.getElementById('auth-step-creds').style.display = 'none';
        document.getElementById('auth-step-mfa').style.display = 'block';
        document.getElementById('auth-mfa-code').value = '';
        document.getElementById('auth-mfa-code').focus();
    } else {
        closeAuthModal();
    }
    refreshAuthUI();
};

window.doVerifyMfa = async function() {
    const totp_code = document.getElementById('auth-mfa-code').value.trim();
    const errEl = document.getElementById('auth-error');
    errEl.style.display = 'none';
    const res = await fetch('/api/auth/mfa/verify', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + getAuthToken() },
        credentials: 'same-origin',
        body: JSON.stringify({ totp_code })
    });
    const d = await res.json().catch(() => ({}));
    if (!res.ok) {
        errEl.textContent = d.error || ('MFA verification failed (HTTP ' + res.status + ')');
        errEl.style.display = 'block';
        return;
    }
    setAuthToken(d.token);
    closeAuthModal();
    refreshAuthUI();
};

window.doLogout = async function() {
    await fetch('/api/auth/logout', {
        method: 'POST',
        headers: getAuthToken() ? { 'Authorization': 'Bearer ' + getAuthToken() } : {},
        credentials: 'same-origin'
    });
    setAuthToken('');
    refreshAuthUI();
};

window.openAuditModal = async function() {
    document.getElementById('audit-modal-overlay').style.display = 'flex';
    const tbody = document.getElementById('audit-log-body');
    tbody.innerHTML = '<tr><td colspan="6" class="text-center text-muted py-3">Loading…</td></tr>';
    const res = await authFetch('/api/audit-logs?limit=50');
    if (!res.ok) { closeAuditModal(); return; }
    const d = await res.json();
    const logs = (d.logs || []).slice().reverse();
    tbody.innerHTML = logs.length ? logs.map(l => `<tr>
        <td style="font-size:11px;">${l.timestamp}</td>
        <td><strong>${l.actor}</strong></td>
        <td>${l.role}</td>
        <td><code>${l.action}</code></td>
        <td style="font-size:11px;">${l.resource}</td>
        <td><span class="badge-action ${l.status.startsWith('ok') ? 'act-soft' : 'act-guardrail'}">${l.status}</span></td>
    </tr>`).join('') : '<tr><td colspan="6" class="text-center text-muted py-3">No audit records yet.</td></tr>';
};
window.closeAuditModal = function() { document.getElementById('audit-modal-overlay').style.display = 'none'; };

refreshAuthUI();

async function toggleFramework() {
    const cb = document.getElementById('frameworkToggle');
    const active = cb.checked;
    const res = await authFetch('/api/toggle', { method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({active}) });
    if (!res.ok) {
        cb.checked = !active; // revert UI on 401/403
        return;
    }
    updateStatusUI(active);
}

// Chart
Chart.defaults.font.family = "'Inter', sans-serif";
Chart.defaults.color = '#64748b';
const ctx = document.getElementById('resourceChart').getContext('2d');
const chart = new Chart(ctx, {
    type: 'line',
    data: { labels: [], datasets: [] },
    options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: 'index', intersect: false },
        scales: {
            x: {
                grid: { color: '#f1f5f9' },
                ticks: { maxTicksLimit: 8, font: { size: 10 } }
            },
            y: {
                grid: { color: '#f1f5f9' },
                suggestedMax: 100,
                title: { display: true, text: 'CPU Utilization %', font: { size: 11 } }
            }
        },

        plugins: {
            legend: { display: false },
            tooltip: {

                backgroundColor: '#1e293b',
                titleColor: '#f1f5f9',
                bodyColor: '#cbd5e1',
                borderColor: '#334155',
                borderWidth: 1,
                padding: 10,
                cornerRadius: 6
            }
        }
    }
});

const COLORS = ['#1a56db','#0d9488','#7c3aed','#d97706','#dc2626',
                '#0891b2','#16a34a','#c026d3','#ea580c','#65a30d'];


function renderCustomLegend() {
    const legendDiv = document.getElementById('customLegend');
    let html = '';
    chart.data.datasets.forEach((ds, i) => {
        const hidden = chart.getDatasetMeta(i).hidden;
        const op = hidden ? 0.4 : 1;
        html += `<div class="legend-item" style="opacity:${op}" onclick="toggleDataset(${i})">
            <div class="legend-color" style="background:${ds.borderColor}"></div>
            <span>${ds.label}</span>
        </div>`;
    });
    legendDiv.innerHTML = html;
}

window.toggleDataset = function(i) {
    const meta = chart.getDatasetMeta(i);
    meta.hidden = meta.hidden === null ? !chart.data.datasets[i].hidden : null;
    chart.update('none');
    renderCustomLegend();
};

async function fetchHtop() {
    try {
        const res = await fetch('/api/htop');
        const data = await res.json();
        
        let cpuHtml = '';
        data.cpus.forEach((cpu, i) => {
            const hot = cpu > 60 ? ' hot' : '';
            cpuHtml += `<div class="core-row">
                <span class="core-label">Core ${i}</span>
                <div class="core-bar"><div class="core-bar-fill${hot}" style="width:${cpu}%"></div></div>
                <span class="core-pct">${cpu.toFixed(1)}%</span>
            </div>`;
        });
        document.getElementById('htop-cpus').innerHTML = cpuHtml;
        document.getElementById('hc-cpu-tag').innerText = data.cpus.length + ' cores';
        
        const m = data.memory;
        document.getElementById('htop-mem-bar').style.width = m.mem_percent + '%';
        document.getElementById('htop-mem-text').innerText = `${m.mem_used_gb} / ${m.mem_total_gb} GB`;
        document.getElementById('htop-swp-bar').style.width = m.swap_percent + '%';
        document.getElementById('htop-swp-text').innerText = `${m.swap_used_gb} / ${m.swap_total_gb} GB`;
        
        const s = data.system;
        document.getElementById('htop-tasks').innerText = s.tasks + ' total';
        document.getElementById('htop-load').innerText = s.load.map(x=>x.toFixed(2)).join(' / ');
        document.getElementById('htop-uptime').innerText = s.uptime;
    } catch(e) {}
}
setInterval(fetchHtop, 2000);
fetchHtop();

async function fetchLatency() {
    try {
        const res = await fetch('/api/latency');
        const data = await res.json();
        if(data.p95 && data.p95 !== 'N/A') {
            document.getElementById('latency-p95').innerText = data.p95 + ' ms';
        }
    } catch(e) {}
}
setInterval(fetchLatency, 5000);
fetchLatency();

async function fetchMetrics() {

    try {
        const res = await fetch('/api/metrics');
        const data = await res.json();
        if (data.status !== 'success' || !data.data.length) return;

        const rows = data.data;
        let cpuSum=0, memSum=0, energyTotal=0, overheadSum=0, spikeSum=0, spikeCount=0, guardrailCount=0;
        const timeSet=[], dsMap={}, latest={};

        rows.forEach(row => {
            const cpu = parseFloat(row.cpu_percent)||0;
            const mem = parseFloat(row.mem_percent)||0;
            const energy = parseFloat(row.energy_kwh)||0;
            const overhead = parseFloat(row.overhead_cpu)||0;
            const spike = parseFloat(row.spike_ratio)||0;

            cpuSum += cpu; memSum += mem; energyTotal += energy; overheadSum += overhead;
            if(spike > 0){ spikeSum += spike; spikeCount++; }
            if(row.action === 'GUARDRAIL') guardrailCount++;

            latest[row.container_name] = row;
            if(!timeSet.includes(row.time)) timeSet.push(row.time);
            if(!dsMap[row.container_name]) {
                const clr = COLORS[Object.keys(dsMap).length % COLORS.length];
                dsMap[row.container_name] = { label: row.container_name, data:[], borderColor: clr, backgroundColor: clr+'20', fill:true, tension:0.4, pointRadius:0, pointHoverRadius:4, borderWidth:1.5 };
            }
            dsMap[row.container_name].data.push(cpu);
        });

        const n = rows.length;
        document.getElementById('cpu-mean').innerText = (cpuSum/n).toFixed(1)+' %';
        document.getElementById('mem-mean').innerText = (memSum/n).toFixed(1)+' %';
        document.getElementById('energy-total').innerText = energyTotal.toFixed(6)+' kWh';
        document.getElementById('overhead-mean').innerText = (overheadSum/n).toFixed(2)+' %';

        const avgSpike = spikeCount > 0 ? spikeSum/spikeCount : 0;
        document.getElementById('avg-spike').innerText = avgSpike.toFixed(2);
        document.getElementById('spike-bar').style.width = Math.min((avgSpike/3)*100,100)+'%';
        document.getElementById('guardrail-count').innerText = guardrailCount;

        const trimmedLabels = timeSet.slice(-30).map(t => t.substring(11,16));
        chart.data.labels = trimmedLabels;
        chart.data.datasets = Object.values(dsMap).map(ds => ({ ...ds, data: ds.data.slice(-30) }));

        chart.update('none');
        renderCustomLegend();


        const tbody = document.getElementById('container-table-body');
        const containers = Object.values(latest);
        syncDiscoveredFromMetrics(containers);  // fallback: keep modal populated even without discovered.json

        const metricNames = new Set(containers.map(c => c.container_name));
        if (window._managedList) {
            window._managedList.forEach(name => {
                if (!metricNames.has(name)) {
                    containers.push({
                        container_name: name,
                        cpu_percent: 0,
                        mem_percent: 0,
                        tier: 'N/A',
                        ema_pred: 0,
                        alpha: 0,
                        action: 'OFFLINE',
                        power_watt: 0
                    });
                }
            });
        }

        let priorityMap = {};
        try {
            const pres = await fetch('/api/priorities');
            priorityMap = await pres.json();
        } catch(e) {}

        let activeFreezes = 0;
        containers.forEach(c => {
            const act = (c.action||'').toUpperCase();
            if (act === 'MICRO_FREEZE') activeFreezes++;
        });
        document.getElementById('freeze-count').innerText = activeFreezes;

        document.getElementById('container-count').innerText = containers.length + ' containers';
        tbody.innerHTML = '';
        containers.forEach(c => {
            const tier = (c.tier||'N/A').toUpperCase();
            const action = (c.action||'').toUpperCase();
            const tierClass = tier==='AGGRESSIVE'?'tier-agg':tier==='BALANCED'?'tier-bal':tier==='SOFT'?'tier-soft':'tier-na';
            const actClass = action==='GUARDRAIL'?'act-guardrail':action==='AGGRESSIVE'?'act-agg':action==='BALANCED'?'act-bal':action==='SOFT'?'act-soft':action==='MICRO_FREEZE'?'act-micro':'act-other';
            const cpu = parseFloat(c.cpu_percent||0).toFixed(1);
            const mem = parseFloat(c.mem_percent||0).toFixed(1);
            const ema = parseFloat(c.ema_pred||0).toFixed(1);
            const alpha = parseFloat(c.alpha||0).toFixed(2);
            const pw = parseFloat(c.power_watt||0).toFixed(1);
            const prio = priorityMap[c.container_name] || 'low';

            tbody.innerHTML += `<tr>
                <td><strong>${c.container_name}</strong></td>
                <td>${cpu}%</td>
                <td>${mem}%</td>
                <td>
                    <select class="form-select form-select-sm" style="width: 80px; font-size: 11px;" onchange="updatePriority('${c.container_name}', this.value)">
                        <option value="low" ${prio==='low'?'selected':''}>Low</option>
                        <option value="high" ${prio==='high'?'selected':''}>High</option>
                    </select>
                </td>
                <td><span class="badge-tier ${tierClass}">${tier}</span></td>
                <td>${ema}% <small class="text-muted">(α=${alpha})</small></td>
                <td><span class="badge-action ${actClass}">${action}</span></td>
                <td class="fw-600">${pw} W</td>
            </tr>`;
        });
    } catch(e) { console.error('fetch error:', e); }
}

window.updatePriority = async function(container, priority) {
    try {
        const res = await authFetch('/api/priorities', {
            method: 'POST',
            headers: {'Content-Type':'application/json'},
            body: JSON.stringify({container, priority})
        });
        if (res.ok) fetchMetrics();
    } catch(e) { console.error('updatePriority error:', e); }
};

setInterval(fetchMetrics, 3000);
fetchMetrics();

// === Managed Containers Panel ===
let _allDiscovered = {};  // cached universe from discovered.json or metrics fallback

async function fetchTargets() {
    try {
        const res = await fetch('/api/targets');
        const data = await res.json();
        const managed = data.managed || [];
        window._managedList = managed;
        const discovered = data.discovered || {};
        const isWhitelist = data.mode === 'whitelist';

        // Use discovered.json if available, else keep the metrics-based fallback
        if (Object.keys(discovered).length > 0) _allDiscovered = discovered;

        // Update mode badge
        const badge = document.getElementById('target-mode-badge');
        if (isWhitelist) {
            badge.className = 'target-mode-badge mode-whitelist';
            badge.textContent = `✅ Whitelist (${managed.length} containers)`;
        } else {
            badge.className = 'target-mode-badge mode-all';
            badge.textContent = '⚡ All Containers (no filter)';
        }

        // Render managed chips
        const chipsEl = document.getElementById('managed-chips');
        const hintEl  = document.getElementById('target-hint');
        if (managed.length === 0) {
            chipsEl.innerHTML = `<span style="color:var(--text-muted);font-size:12px;font-style:italic;">
                No filter active — HECF managing ALL discovered containers.
                Click <strong>+ Add Container</strong> to whitelist specific ones.
            </span>`;
            hintEl.innerHTML = '';
        } else {
            chipsEl.innerHTML = managed.map(name => `
                <span class="m-chip">
                    <span>📦 ${name}</span>
                    <button class="rm-btn" onclick="removeTarget('${name}')" title="Remove from HECF">✕</button>
                </span>`).join('');
            hintEl.innerHTML = `<span style="color:#15803d;">✓ HECF only optimizes the ${managed.length} container(s) above.</span>
                <a href="#" onclick="clearAllTargets();return false;" style="color:var(--danger);margin-left:12px;font-size:11px;">Clear all (manage everything)</a>`;
        }
    } catch(e) { console.error('fetchTargets error:', e); }
}

// Populate _allDiscovered from metrics data (runs after fetchMetrics populates 'latest')
function syncDiscoveredFromMetrics(containers) {
    containers.forEach(c => {
        if (!_allDiscovered[c.container_name]) {
            _allDiscovered[c.container_name] = { image: 'running', status: 'running', priority: 'low' };
        }
    });
}

// --- Modal ---
let _modalManaged = [];

window.openAddModal = async function() {
    const overlay = document.getElementById('add-modal-overlay');
    overlay.style.display = 'flex';
    document.getElementById('modal-search').value = '';
    document.getElementById('manual-container-input').value = '';
    try {
        const r = await fetch('/api/targets');
        const d = await r.json();
        _modalManaged = d.managed || [];
        if (Object.keys(d.discovered || {}).length > 0) _allDiscovered = d.discovered;
    } catch(e) { _modalManaged = []; }
    renderModalList('');
    setTimeout(() => document.getElementById('modal-search').focus(), 80);
};

window.closeAddModal = function() {
    document.getElementById('add-modal-overlay').style.display = 'none';
    fetchTargets();
};
document.getElementById('add-modal-overlay').addEventListener('click', function(e) {
    if (e.target === this) closeAddModal();
});

function renderModalList(filter) {
    const list = document.getElementById('modal-list');
    const managedSet = new Set(_modalManaged);
    const all = Object.keys(_allDiscovered).filter(n => !filter || n.toLowerCase().includes(filter.toLowerCase()));
    if (all.length === 0) {
        list.innerHTML = `<div style="text-align:center;padding:24px;color:var(--text-muted);font-size:13px;">
            ${filter ? 'No containers match your search.' : 'No containers discovered yet.<br>Use the manual input below to add by name.'}
        </div>`;
        return;
    }
    list.innerHTML = all.map(name => {
        const isMgd = managedSet.has(name);
        const info = _allDiscovered[name] || {};
        const imgLabel = info.image && info.image !== 'unknown' ? info.image : 'running container';
        const portLabel = info.ports && info.ports.length ? `Ports: ${info.ports.join(', ')}` : '';
        const autoReason = info.auto_reason ? `🔒 Auto-protected: ${info.auto_reason}` : '';
        const subLabel = [imgLabel, portLabel, autoReason].filter(Boolean).join(' · ');
        const isAutoHigh = info.priority === 'high';
        return `<div class="modal-item ${isMgd ? 'is-managed' : ''}">
            <div>
                <div class="mi-name">${isAutoHigh ? '🛡️' : '📦'} ${name}</div>
                <div class="mi-img">${subLabel}</div>
            </div>
            ${isMgd
                ? `<button class="mi-btn remove" onclick="modalToggle('${name}','remove')">✕ Remove</button>`
                : `<button class="mi-btn add"    onclick="modalToggle('${name}','add')">+ Add</button>`}
        </div>`;
    }).join('');
}

window.filterModalList = function() { renderModalList(document.getElementById('modal-search').value); };

window.modalToggle = async function(container, action) {
    try {
        const r = await authFetch('/api/targets', {
            method:'POST', headers:{'Content-Type':'application/json'},
            body: JSON.stringify({container, action})
        });
        if (!r.ok) return;
        const d = await r.json();
        _modalManaged = d.managed || [];
        renderModalList(document.getElementById('modal-search').value);
        fetchTargets();
    } catch(e) { console.error('modalToggle error:', e); }
};

window.addManualContainer = async function() {
    const input = document.getElementById('manual-container-input');
    const name = input.value.trim();
    if (!name) return;
    await modalToggle(name, 'add');
    input.value = '';
};

window.removeTarget = async function(container) {
    await modalToggle(container, 'remove');
};

window.clearAllTargets = async function() {
    if (!confirm('Remove all containers from whitelist? HECF will manage ALL containers again.')) return;
    try {
        const r = await fetch('/api/targets');
        const d = await r.json();
        for (const name of (d.managed || [])) {
            const res = await authFetch('/api/targets', {
                method:'POST', headers:{'Content-Type':'application/json'},
                body: JSON.stringify({container: name, action: 'remove'})
            });
            if (!res.ok) break;
        }
        fetchTargets();
    } catch(e) {}
};

setInterval(fetchTargets, 5000);
fetchTargets();
</script>
</body>
</html>
"""

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_PATH = os.path.join(BASE_DIR, "metrics.csv")
STATUS_PATH = os.path.join(BASE_DIR, "framework_status.json")
PRIORITY_MAP_PATH = os.path.join(BASE_DIR, "priority_map.json")
TARGETS_PATH = os.path.join(BASE_DIR, "targets.json")
DISCOVERED_PATH = os.path.join(BASE_DIR, "discovered_containers.json")
FIELDNAMES = ["time","container_name","cpu_percent","mem_percent","tier","action",
              "power_watt","energy_kwh","ema_pred","alpha","spike_ratio","p50","p95",
              "overhead_cpu","overhead_mem"]


def _extract_token() -> str:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.startswith("Bearer "):
        return auth_header[7:].strip()
    return request.cookies.get("hecf_token", "").strip()


def require_auth(role: str = "viewer", require_mfa: bool = False):
    """RBAC + TOTP MFA guard for Dashboard endpoints (OWASP Auth/MFA)."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            # Allow read-only viewer endpoints publicly when HECF_DASHBOARD_PUBLIC_READ=true
            if role == "viewer" and not require_mfa and auth_manager.public_read:
                g.auth_claims = {"sub": "public-readonly", "role": "viewer", "mfa": False}
                return fn(*args, **kwargs)

            token = _extract_token()
            claims = auth_manager.verify_token(token)
            if not claims:
                auth_manager.record_audit(
                    actor="anonymous", role="none", action=request.method,
                    resource=request.path, status="401_unauthorized",
                    remote_addr=request.remote_addr or "",
                )
                return jsonify({"error": "Authentication required"}), 401

            user_role = claims.get("role", "viewer")
            if role == "admin" and user_role != "admin":
                auth_manager.record_audit(
                    actor=claims.get("sub", "unknown"), role=user_role, action=request.method,
                    resource=request.path, status="403_forbidden_role",
                    remote_addr=request.remote_addr or "",
                )
                return jsonify({"error": "Admin role required"}), 403

            if require_mfa and auth_manager.mfa_required:
                mfa_ok = bool(claims.get("mfa", False))
                # Also support step-up per-request TOTP via X-TOTP-Code header
                totp_hdr = request.headers.get("X-TOTP-Code", "").strip()
                if not mfa_ok and totp_hdr:
                    mfa_ok = auth_manager.verify_user_mfa(claims.get("sub", ""), totp_hdr)
                if not mfa_ok:
                    auth_manager.record_audit(
                        actor=claims.get("sub", "unknown"), role=user_role, action=request.method,
                        resource=request.path, status="403_mfa_required",
                        remote_addr=request.remote_addr or "",
                    )
                    return jsonify({"error": "MFA (TOTP) verification required"}), 403

            g.auth_claims = claims
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def _set_auth_cookie(resp, token: str):
    resp.set_cookie(
        "hecf_token",
        token,
        httponly=True,
        samesite="Strict",
        secure=os.getenv("HECF_COOKIE_SECURE", "false").lower() == "true",
        max_age=auth_manager.token_ttl_s,
    )
    return resp


@app.route("/api/auth/login", methods=["POST"])
def auth_login():
    req = request.get_json(silent=True) or {}
    username = str(req.get("username", "")).strip()
    password = str(req.get("password", ""))
    totp_code = str(req.get("totp_code", "")).strip()
    remote_addr = request.remote_addr or ""

    # OWASP Brute-Force Lockout Check
    locked, retry_after = auth_manager.is_locked_out(username, remote_addr)
    if locked:
        auth_manager.record_audit(
            actor=username or "anonymous", role="none", action="login",
            resource="/api/auth/login", status="429_locked_out", remote_addr=remote_addr,
        )
        resp = make_response(jsonify({"error": f"Too many failed attempts. Retry after {retry_after}s."}), 429)
        resp.headers["Retry-After"] = str(retry_after)
        return resp

    user = auth_manager.authenticate(username, password)
    if not user:
        now_locked, wait_s = auth_manager.record_failure(username, remote_addr)
        auth_manager.record_audit(
            actor=username or "anonymous", role="none", action="login",
            resource="/api/auth/login",
            status="429_locked_out" if now_locked else "failed_credentials",
            remote_addr=remote_addr,
        )
        if now_locked:
            resp = make_response(jsonify({"error": f"Account temporarily locked. Retry after {wait_s}s."}), 429)
            resp.headers["Retry-After"] = str(wait_s)
            return resp
        return jsonify({"error": "Invalid credentials"}), 401

    mfa_verified = False
    if user["role"] == "admin" and auth_manager.mfa_required:
        if totp_code:
            if not auth_manager.verify_user_mfa(username, totp_code):
                now_locked, wait_s = auth_manager.record_failure(username, remote_addr)
                auth_manager.record_audit(
                    actor=username, role=user["role"], action="login_mfa",
                    resource="/api/auth/login",
                    status="429_locked_out" if now_locked else "failed_totp",
                    remote_addr=remote_addr,
                )
                if now_locked:
                    resp = make_response(jsonify({"error": f"Too many failed MFA attempts. Retry after {wait_s}s."}), 429)
                    resp.headers["Retry-After"] = str(wait_s)
                    return resp
                return jsonify({"error": "Invalid or replayed TOTP code"}), 401
            mfa_verified = True
    else:
        mfa_verified = True

    auth_manager.reset_failures(username, remote_addr)
    token = auth_manager.issue_token(username, user["role"], mfa_verified=mfa_verified)
    auth_manager.record_audit(
        actor=username, role=user["role"], action="login",
        resource="/api/auth/login",
        status="ok_mfa_verified" if mfa_verified else "ok_mfa_pending",
        remote_addr=remote_addr,
    )
    resp = make_response(jsonify({
        "status": "ok",
        "token": token,
        "username": username,
        "role": user["role"],
        "mfa_verified": mfa_verified,
        "mfa_required": (user["role"] == "admin" and auth_manager.mfa_required and not mfa_verified),
    }))
    return _set_auth_cookie(resp, token)


@app.route("/api/auth/mfa/verify", methods=["POST"])
@require_auth(role="admin", require_mfa=False)
def auth_mfa_verify():
    req = request.get_json(silent=True) or {}
    totp_code = str(req.get("totp_code", "")).strip()
    username = g.auth_claims.get("sub", "")
    role = g.auth_claims.get("role", "viewer")
    remote_addr = request.remote_addr or ""

    locked, retry_after = auth_manager.is_locked_out(username, remote_addr)
    if locked:
        resp = make_response(jsonify({"error": f"Too many failed MFA attempts. Retry after {retry_after}s."}), 429)
        resp.headers["Retry-After"] = str(retry_after)
        return resp

    if not auth_manager.verify_user_mfa(username, totp_code):
        now_locked, wait_s = auth_manager.record_failure(username, remote_addr)
        auth_manager.record_audit(
            actor=username, role=role, action="mfa_verify",
            resource="/api/auth/mfa/verify",
            status="429_locked_out" if now_locked else "failed_totp",
            remote_addr=remote_addr,
        )
        if now_locked:
            resp = make_response(jsonify({"error": f"Too many failed MFA attempts. Retry after {wait_s}s."}), 429)
            resp.headers["Retry-After"] = str(wait_s)
            return resp
        return jsonify({"error": "Invalid or replayed TOTP code"}), 401

    auth_manager.reset_failures(username, remote_addr)
    new_token = auth_manager.issue_token(username, role, mfa_verified=True)
    auth_manager.record_audit(
        actor=username, role=role, action="mfa_verify",
        resource="/api/auth/mfa/verify", status="ok",
        remote_addr=remote_addr,
    )
    resp = make_response(jsonify({"status": "ok", "token": new_token, "mfa_verified": True}))
    return _set_auth_cookie(resp, new_token)


@app.route("/api/auth/logout", methods=["POST"])
def auth_logout():
    token = _extract_token()
    claims = auth_manager.verify_token(token)
    if token:
        auth_manager.revoke_token(token)
    if claims:
        auth_manager.record_audit(
            actor=claims.get("sub", "unknown"), role=claims.get("role", "none"),
            action="logout", resource="/api/auth/logout", status="ok",
            remote_addr=request.remote_addr or "",
        )
    resp = make_response(jsonify({"status": "ok"}))
    resp.delete_cookie("hecf_token")
    return resp


@app.route("/api/auth/me")
def auth_me():
    claims = auth_manager.verify_token(_extract_token())
    if not claims:
        return jsonify({"authenticated": False, "role": "anonymous", "mfa_verified": False})
    return jsonify({
        "authenticated": True,
        "username": claims.get("sub"),
        "role": claims.get("role"),
        "mfa_verified": bool(claims.get("mfa", False)),
    })


@app.route("/api/audit-logs")
@require_auth(role="admin", require_mfa=True)
def get_audit_logs():
    limit = min(500, max(1, int(request.args.get("limit", 100))))
    return jsonify({"status": "ok", "logs": auth_manager.read_audit_logs(limit=limit)})

@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)

@app.route("/api/metrics")
@require_auth(role="viewer")
def api_metrics():
    """Return the last ~200 rows from metrics.csv using tail-read (O(1) memory)."""
    if not os.path.isfile(CSV_PATH) or os.path.getsize(CSV_PATH) == 0:
        return jsonify({"status": "empty", "data": []})
    try:
        # Read only the tail of the file — seek from end
        tail_lines = _tail_csv(CSV_PATH, max_lines=200)
        data = []
        for line in tail_lines:
            parts = line.split(",")
            if len(parts) >= len(FIELDNAMES):
                row = dict(zip(FIELDNAMES, parts))
                # Skip header row if present
                if row.get("time") == "time":
                    continue
                data.append(row)
        return jsonify({"status": "success", "data": data})
    except Exception as e:
        return jsonify({"status": "error", "message": str(e), "data": []})


def _tail_csv(filepath, max_lines=200, chunk_size=8192):
    """Read the last N lines of a file efficiently by seeking from the end."""
    import os
    with open(filepath, "rb") as f:
        # Seek to end to get file size
        f.seek(0, 2)
        file_size = f.tell()
        if file_size == 0:
            return []

        lines = []
        remaining = file_size
        buffer = b""

        while remaining > 0 and len(lines) <= max_lines:
            read_size = min(chunk_size, remaining)
            remaining -= read_size
            f.seek(remaining)
            chunk = f.read(read_size)
            buffer = chunk + buffer
            lines = buffer.split(b"\n")

        # Decode only the lines we need (last max_lines)
        result = []
        for raw in lines[-max_lines:]:
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                result.append(line)
        return result

@app.route("/api/status")
@require_auth(role="viewer")
def get_status():
    if os.path.isfile(STATUS_PATH):
        try:
            with open(STATUS_PATH) as f:
                return jsonify(json.load(f))
        except:
            pass
    return jsonify({"active": True})

@app.route("/api/toggle", methods=["POST"])
@require_auth(role="admin", require_mfa=True)
def toggle_status():
    req = request.get_json(silent=True) or {}
    before = {}
    if os.path.isfile(STATUS_PATH):
        try:
            with open(STATUS_PATH) as f:
                before = json.load(f)
        except Exception:
            pass
    after = dict(before)
    after["active"] = bool(req.get("active", True))
    with open(STATUS_PATH, "w") as f:
        json.dump(after, f)
    auth_manager.record_audit(
        actor=g.auth_claims.get("sub"), role=g.auth_claims.get("role"),
        action="toggle_framework", resource="framework_status.json",
        status="ok", remote_addr=request.remote_addr or "",
        before=before, after=after,
    )
    return jsonify({"status": "ok", "state": after})


@app.route("/api/mode", methods=["POST"])
@require_auth(role="admin", require_mfa=True)
def set_mode():
    """Admin + MFA endpoint to update runtime HECF operation mode in framework_status.json."""
    req = request.get_json(silent=True) or {}
    mode = str(req.get("mode", "")).strip()
    if not OperationMode.is_valid(mode):
        return jsonify({"error": f"Invalid mode '{mode}'", "valid_modes": OperationMode.ALL_MODES}), 400
    before = {}
    if os.path.isfile(STATUS_PATH):
        try:
            with open(STATUS_PATH) as f:
                before = json.load(f)
        except Exception:
            pass
    after = dict(before)
    after["mode"] = mode
    with open(STATUS_PATH, "w") as f:
        json.dump(after, f)
    auth_manager.record_audit(
        actor=g.auth_claims.get("sub"), role=g.auth_claims.get("role"),
        action="set_mode", resource="framework_status.json",
        status="ok", remote_addr=request.remote_addr or "",
        before=before, after=after,
    )
    return jsonify({"status": "ok", "mode": mode})

@app.route("/api/priorities")
@require_auth(role="viewer")
def get_priorities():
    if os.path.isfile(PRIORITY_MAP_PATH):
        try:
            with open(PRIORITY_MAP_PATH) as f:
                return jsonify(json.load(f))
        except:
            pass
    return jsonify({})

@app.route("/api/priorities", methods=["POST"])
@require_auth(role="admin", require_mfa=True)
def set_priority():
    req = request.get_json(silent=True) or {}
    container = req.get("container")
    priority = req.get("priority")
    
    current_map = {}
    if os.path.isfile(PRIORITY_MAP_PATH):
        try:
            with open(PRIORITY_MAP_PATH) as f:
                current_map = json.load(f)
        except:
            pass
    before = dict(current_map)
    if container:
        current_map[container] = priority
        with open(PRIORITY_MAP_PATH, "w") as f:
            json.dump(current_map, f, indent=2)
    auth_manager.record_audit(
        actor=g.auth_claims.get("sub"), role=g.auth_claims.get("role"),
        action="set_priority", resource="priority_map.json",
        status="ok", remote_addr=request.remote_addr or "",
        before=before, after=current_map,
    )
    return jsonify({"status": "ok", "map": current_map})


@app.route("/api/targets")
@require_auth(role="viewer")
def get_targets():
    """Returns managed whitelist + full discovered container list for the UI.
    
    Primary: queries Docker directly via socket (live container list).
    Fallback: reads discovered_containers.json (written by engine).
    """
    managed = []
    if os.path.isfile(TARGETS_PATH):
        try:
            with open(TARGETS_PATH) as f:
                data = json.load(f)
                if isinstance(data, list):
                    managed = data
        except:
            pass

    # Primary: query Docker directly for running containers
    discovered = _discover_containers_live()

    # Fallback: read from engine-written file if Docker query fails
    if not discovered and os.path.isfile(DISCOVERED_PATH):
        try:
            with open(DISCOVERED_PATH) as f:
                discovered = json.load(f)
        except:
            pass

    return jsonify({
        "managed": managed,
        "discovered": discovered,
        "mode": "whitelist" if managed else "all"
    })


# Containers to exclude from dashboard suggestions (HECF's own containers + tunnels)
_EXCLUDED_NAMES = {"hecf", "hecf-dashboard", "cloudflared", "cloudflared-tunnel",
                   "tailscale", "tailscaled", "wireguard"}
_EXCLUDED_PORTS = {3306, 5432, 6379, 27017, 5672, 22, 2222, 2206}

def _discover_containers_live():
    """Query Docker socket for all running containers, filtered."""
    try:
        import docker as docker_lib
        client = docker_lib.from_env()
        running = client.containers.list()
    except Exception:
        return {}

    result = {}
    for c in running:
        name = c.name
        if name in _EXCLUDED_NAMES:
            continue

        # Parse bound ports
        bound_ports = set()
        try:
            if hasattr(c, 'ports') and c.ports:
                for port_proto in c.ports.keys():
                    try:
                        bound_ports.add(int(port_proto.split("/")[0]))
                    except ValueError:
                        pass
        except Exception:
            pass

        # Skip containers on critical excluded ports (databases, SSH)
        if bound_ports & _EXCLUDED_PORTS:
            continue

        # Determine priority
        image_name = ""
        try:
            image_name = c.image.tags[0] if c.image and c.image.tags else "unknown"
        except Exception:
            image_name = "unknown"

        priority = "low"
        auto_reason = None

        # Auto-priority for network infra
        name_lower = name.lower()
        img_lower = image_name.lower()
        for pattern in ("nginx", "caddy", "traefik", "haproxy", "envoy"):
            if pattern in name_lower or pattern in img_lower:
                priority = "high"
                auto_reason = f"network infra ({pattern})"
                break

        # Auto-priority for HTTP ports
        if priority == "low":
            for port in bound_ports:
                if port in (80, 443, 8080, 8443):
                    priority = "high"
                    auto_reason = f"port {port} (HTTP/S)"
                    break

        result[name] = {
            "image": image_name,
            "status": c.status,
            "priority": priority,
            "ports": sorted(bound_ports),
            "auto_reason": auto_reason,
        }

    return result


@app.route("/api/targets", methods=["POST"])
@require_auth(role="admin", require_mfa=True)
def update_targets():
    """Add or remove a container from the managed whitelist (Admin + MFA + Audit)."""
    req = request.get_json(silent=True) or {}
    action = req.get("action")    # "add" | "remove"
    container = req.get("container")

    current = []
    if os.path.isfile(TARGETS_PATH):
        try:
            with open(TARGETS_PATH) as f:
                data = json.load(f)
                if isinstance(data, list):
                    current = data
        except:
            pass

    before = list(current)
    if action == "add" and container and container not in current:
        current.append(container)
    elif action == "remove" and container in current:
        current.remove(container)

    with open(TARGETS_PATH, "w") as f:
        json.dump(current, f, indent=2)

    auth_manager.record_audit(
        actor=g.auth_claims.get("sub"), role=g.auth_claims.get("role"),
        action=f"targets_{action}", resource="targets.json",
        status="ok", remote_addr=request.remote_addr or "",
        before=before, after=current,
    )
    return jsonify({"status": "ok", "managed": current, "mode": "whitelist" if current else "all"})



_last_cpu_stat = {}

def get_cpu_percents():
    global _last_cpu_stat
    try:
        with open("/proc/stat") as f:
            lines = f.readlines()
    except Exception:
        return []
    
    current_stat = {}
    percents = []
    
    for line in lines:
        if line.startswith("cpu") and line.strip() != "cpu":
            parts = line.split()
            cpu_name = parts[0]
            try:
                user = float(parts[1])
                nice = float(parts[2])
                system = float(parts[3])
                idle = float(parts[4])
                iowait = float(parts[5])
                irq = float(parts[6])
                softirq = float(parts[7])
                steal = float(parts[8])
                
                idle_total = idle + iowait
                non_idle = user + nice + system + irq + softirq + steal
                total = idle_total + non_idle
                
                current_stat[cpu_name] = (idle_total, total)
                
                if cpu_name in _last_cpu_stat:
                    prev_idle, prev_total = _last_cpu_stat[cpu_name]
                    total_diff = total - prev_total
                    idle_diff = idle_total - prev_idle
                    
                    if total_diff > 0:
                        percent = (total_diff - idle_diff) / total_diff * 100
                    else:
                        percent = 0.0
                    percents.append(round(percent, 1))
                else:
                    percents.append(0.0)
            except:
                pass
                
    _last_cpu_stat.update(current_stat)
    return percents

def get_mem_info():
    info = {}
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 2:
                    info[parts[0].replace(":", "")] = int(parts[1])
    except Exception:
        pass
    
    mem_total = info.get("MemTotal", 0)
    mem_free = info.get("MemFree", 0)
    buffers = info.get("Buffers", 0)
    cached = info.get("Cached", 0)
    swap_total = info.get("SwapTotal", 0)
    swap_free = info.get("SwapFree", 0)
    
    mem_used = mem_total - mem_free - buffers - cached
    swap_used = swap_total - swap_free
    
    return {
        "mem_total_gb": round(mem_total / (1024*1024), 2),
        "mem_used_gb": round(mem_used / (1024*1024), 2),
        "mem_percent": round((mem_used / mem_total * 100), 1) if mem_total > 0 else 0,
        "swap_total_gb": round(swap_total / (1024*1024), 2),
        "swap_used_gb": round(swap_used / (1024*1024), 2),
        "swap_percent": round((swap_used / swap_total * 100), 1) if swap_total > 0 else 0
    }

def get_sys_stats():
    import os
    load = [0.0, 0.0, 0.0]
    uptime = "0 days, 00:00:00"
    try:
        with open("/proc/loadavg") as f:
            parts = f.read().split()
            load = [float(parts[0]), float(parts[1]), float(parts[2])]
    except Exception:
        pass
        
    try:
        with open("/proc/uptime") as f:
            up_seconds = float(f.read().split()[0])
            days = int(up_seconds // 86400)
            hours = int((up_seconds % 86400) // 3600)
            mins = int((up_seconds % 3600) // 60)
            secs = int(up_seconds % 60)
            uptime = f"{days} days, {hours:02d}:{mins:02d}:{secs:02d}"
    except Exception:
        pass
        
    tasks = 0
    try:
        tasks = len([d for d in os.listdir("/proc") if d.isdigit()])
    except Exception:
        pass
        
    return {
        "load": load,
        "uptime": uptime,
        "tasks": tasks
    }

@app.route("/api/htop")
@require_auth(role="viewer")
def api_htop():
    return jsonify({
        "cpus": get_cpu_percents(),
        "memory": get_mem_info(),
        "system": get_sys_stats()
    })

LOCUST_CSV_PATH = os.path.join(BASE_DIR, "locustfiles", "results_stats.csv")

@app.route("/api/latency")
@require_auth(role="viewer")
def api_latency():
    try:
        if os.path.isfile(LOCUST_CSV_PATH):
            with open(LOCUST_CSV_PATH, newline='') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    if row.get("Type") == "Aggregated" or row.get("Name") == "Aggregated":
                        p95 = row.get("95%") or row.get("95% (ms)")
                        if p95:
                            return jsonify({"p95": p95})
    except Exception:
        pass
    return jsonify({"p95": "N/A"})

@app.route("/api/download-csv")
@require_auth(role="viewer")
def download_csv():
    if os.path.isfile(CSV_PATH):
        return send_file(CSV_PATH, mimetype='text/csv', as_attachment=True, download_name='hecf_metrics.csv')
    return "metrics.csv not ready yet", 404

@app.route("/api/system-info")
@require_auth(role="viewer")
def system_info():
    cpu_count, mem_mb = 1, 0
    try:
        with open("/proc/cpuinfo") as f:
            cpu_count = sum(1 for l in f if l.strip().startswith("processor"))
    except: pass
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    mem_mb = int(line.split()[1]) // 1024
                    break
    except: pass
    return jsonify({"vcpus": cpu_count, "ram_mb": mem_mb, "hostname": platform.node()})

if __name__ == "__main__":
    # Bind to 127.0.0.1 by default (use TLS reverse proxy / VPN for external access)
    app.run(host=os.getenv("DASHBOARD_HOST", "127.0.0.1"), port=int(os.getenv("DASHBOARD_PORT", "8092")), debug=False)
