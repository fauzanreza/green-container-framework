# HECF Statistical & Gate Verification Report

```text

=== 1. DESCRIPTIVE STATISTICS (MEAN ± SD [95% CI]) ===
Mode             | Energy (kWh)                 | E_req (mJ/req)   | Mean RT (ms)   | P95 RT (ms)    | ELP (kWh*ms)     | Overhead (%)
------------------------------------------------------------------------------------------------------------------------------------
default_docker   | 0.000157 ± 0.000002 (±0.000002) |  6.101 ± 0.070 |  13.4 ±  0.1 |  35.9 ±  0.5 |  0.00564 ± 0.00013 |  0.24 ± 0.00%
static_cap       | 0.000136 ± 0.000000 (±0.000000) |  6.164 ± 0.015 | 104.8 ±  1.1 | 277.2 ± 10.0 |  0.03783 ± 0.00133 |  0.22 ± 0.00%
reactive_only    | 0.000141 ± 0.000001 (±0.000001) |  6.118 ± 0.027 |  78.7 ±  1.8 | 266.1 ±  8.0 |  0.03752 ± 0.00107 |  0.24 ± 0.00%
full_hecf        | 0.000141 ± 0.000001 (±0.000001) |  6.119 ± 0.031 |  79.6 ±  1.4 | 272.8 ± 16.4 |  0.03844 ± 0.00221 |  0.26 ± 0.00%

=== 2. PAIRED WILCOXON + COHEN'S d_z + HOLM ADJUSTMENT (Container Energy kWh) ===
full_hecf vs default_docker: Δ=-10.26% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d_z=-8.548
full_hecf vs static_cap    : Δ= +3.31% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d_z=+3.746
full_hecf vs reactive_only : Δ= -0.03% | W=10.0 | p_raw=1.0000 | p_Holm=1.0000 | Cohen's d_z=-0.042

=== 2. PAIRED WILCOXON + COHEN'S d_z + HOLM ADJUSTMENT (Energy per Request (E_req mJ/req)) ===
full_hecf vs default_docker: Δ= +0.30% | W= 8.0 | p_raw=0.6875 | p_Holm=1.0000 | Cohen's d_z=+0.226
full_hecf vs static_cap    : Δ= -0.73% | W= 2.0 | p_raw=0.0938 | p_Holm=0.2812 | Cohen's d_z=-1.016
full_hecf vs reactive_only : Δ= +0.03% | W=10.0 | p_raw=1.0000 | p_Holm=1.0000 | Cohen's d_z=+0.055

=== 3. GATE 2 VERIFICATION CHECKLIST (TAHAP B -> TAHAP B+) ===
- Guardrail triggers across session : 429 (Target >= 1)
- Tier 1 (Aggressive) triggers      : 485 (Target >= 1)
- Micro-Freeze triggers             : 90 (Target >= 1)
- HECF Overhead Mean                : 0.26% (Target < 5.0%)
- Total HTTP Failures               : 0 (Target == 0)
- HECF P95 Latency                  : 272.8 ms (Target < 500 ms)
- HECF vs Reactive Mean RT Ratio    : 1.012x (Target <= 1.05x)
```
