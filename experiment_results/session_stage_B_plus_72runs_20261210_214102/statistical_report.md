# HECF Statistical & Gate Verification Report

```text

=== 1. DESCRIPTIVE STATISTICS (MEAN ± SD [95% CI]) ===
Mode             | Energy (kWh)                 | E_req (mJ/req)   | Mean RT (ms)   | P95 RT (ms)    | ELP (kWh*ms)     | Overhead (%)
------------------------------------------------------------------------------------------------------------------------------------
default_docker   | 0.000142 ± 0.000003 (±0.000003) |  5.608 ± 0.111 |  24.1 ±  1.9 |  82.7 ±  8.4 |  0.01166 ± 0.00106 |  0.23 ± 0.00%
static_cap       | 0.000137 ± 0.000000 (±0.000000) |  5.700 ± 0.067 |  55.1 ±  7.7 | 195.0 ± 21.3 |  0.02665 ± 0.00287 |  0.22 ± 0.00%
reactive_only    | 0.000138 ± 0.000002 (±0.000002) |  5.593 ± 0.119 |  37.5 ±  5.2 | 165.6 ± 20.0 |  0.02291 ± 0.00314 |  0.22 ± 0.00%
full_hecf        | 0.000075 ± 0.000001 (±0.000001) |  6.897 ± 0.083 | 783.5 ±  2.0 | 1333.3 ± 36.5 |  0.10004 ± 0.00318 |  0.28 ± 0.00%

=== 2. PAIRED WILCOXON + COHEN'S d_z + HOLM ADJUSTMENT (Container Energy kWh) ===
full_hecf vs default_docker: Δ=-47.03% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d_z=-19.943
full_hecf vs static_cap    : Δ=-45.09% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d_z=-56.072
full_hecf vs reactive_only : Δ=-45.62% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d_z=-34.820

=== 2. PAIRED WILCOXON + COHEN'S d_z + HOLM ADJUSTMENT (Energy per Request (E_req mJ/req)) ===
full_hecf vs default_docker: Δ=+23.00% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d_z=+9.689
full_hecf vs static_cap    : Δ=+20.99% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d_z=+11.030
full_hecf vs reactive_only : Δ=+23.32% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d_z=+9.792

=== 3. GATE 2 VERIFICATION CHECKLIST (TAHAP B -> TAHAP B+) ===
- Guardrail triggers across session : 113 (Target >= 1)
- Tier 1 (Aggressive) triggers      : 585 (Target >= 1)
- Micro-Freeze triggers             : 126 (Target >= 1)
- HECF Overhead Mean                : 0.28% (Target < 5.0%)
- Total HTTP Failures               : 0 (Target == 0)
- HECF P95 Latency                  : 1333.3 ms (Target < 500 ms)
- HECF vs Reactive Mean RT Ratio    : 20.869x (Target <= 1.05x)
```
