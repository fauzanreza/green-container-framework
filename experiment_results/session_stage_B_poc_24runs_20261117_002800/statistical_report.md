# HECF Statistical & Gate Verification Report

```text

=== 1. DESCRIPTIVE STATISTICS (MEAN ± SD [95% CI]) ===
Mode             | Energy (kWh)                 | Mean RT (ms)     | P95 RT (ms)      | ELP (kWh*ms)     | Overhead (%)
--------------------------------------------------------------------------------------------------------------------
default_docker   | 0.000156 ± 0.000001 (±0.000001) |   11.0 ±   0.2 |   28.3 ±   1.0 |  0.00442 ± 0.00018 |  0.24 ± 0.01%
static_cap       | 0.000138 ± 0.000000 (±0.000000) |   73.0 ±   1.2 |  228.3 ±   4.1 |  0.03154 ± 0.00057 |  0.24 ± 0.00%
reactive_only    | 0.000141 ± 0.000002 (±0.000002) |   53.1 ±   1.4 |  200.0 ±   6.3 |  0.02813 ± 0.00101 |  0.24 ± 0.00%
full_hecf        | 0.000140 ± 0.000002 (±0.000003) |   56.1 ±   3.7 |  221.7 ±  17.2 |  0.03113 ± 0.00247 |  0.26 ± 0.01%

=== 2. PAIRED WILCOXON + COHEN'S D + HOLM ADJUSTMENT (Container Energy kWh) ===
full_hecf vs default_docker: ΔEnergy= -9.89% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d=-6.338
full_hecf vs static_cap    : ΔEnergy= +1.65% | W= 0.0 | p_raw=0.0312 | p_Holm=0.0938 | Cohen's d=+0.966
full_hecf vs reactive_only : ΔEnergy= -0.16% | W=10.0 | p_raw=1.0000 | p_Holm=1.0000 | Cohen's d=-0.076

=== 3. GATE 2 VERIFICATION CHECKLIST (TAHAP B -> TAHAP B+) ===
- Guardrail triggers across session : 147 (Target >= 1)
- Tier 1 (Aggressive) triggers      : 170 (Target >= 1)
- Micro-Freeze triggers             : 30 (Target >= 1)
- HECF Overhead Mean                : 0.26% (Target < 5.0%)
- Total HTTP Failures               : 0 (Target == 0)
- HECF P95 Latency                  : 221.7 ms (Target < 500 ms)
- HECF vs Reactive Mean RT Ratio    : 1.055x (Target <= 1.05x)
```
