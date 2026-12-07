# framework/tier_detector.py
# Layer 3B: Tier Detection Engine
#
# Single sliding window (TIER_WINDOW samples), spike_ratio = P95/P50.
#
# Tier mapping:
#   Tier 1 (Aggressive): spike_ratio > 2.0
#   Tier 2 (Balanced):   1.5 <= spike_ratio <= 2.0
#   Tier 3 (Soft):       spike_ratio < 1.5
#
# Symmetric Hysteresis: TIER_HYSTERESIS_SAMPLES consecutive samples (default 3)
# in either direction before a tier change commits.

try:
    import numpy as np
except ImportError:
    np = None

from collections import defaultdict


def _percentile(values: list[float], q: float) -> float:
    if np is not None:
        return float(np.percentile(values, q))
    s = sorted(values)
    n = len(s)
    if n == 0:
        return 0.0
    if n == 1:
        return float(s[0])
    pos = (q / 100.0) * (n - 1)
    lo = int(pos)
    hi = min(lo + 1, n - 1)
    frac = pos - lo
    return float(s[lo] + frac * (s[hi] - s[lo]))
from .config import (
    TIER_WINDOW,
    COLD_START_SAMPLES,
    TIER1_AGGRESSIVE_RATIO,
    TIER2_BALANCED_RATIO,
    TIER_HYSTERESIS_SAMPLES,
)


class TierDetector:
    def __init__(self):
        self._windows: dict = defaultdict(list)
        # Hysteresis state: container_name -> {"current": int, "pending": int, "count": int}
        self._hysteresis: dict = {}

    def add_sample(self, container_name: str, cpu: float):
        """Tambahkan sampel CPU ke sliding window."""
        window = self._windows[container_name]
        window.append(cpu)
        if len(window) > TIER_WINDOW:
            window.pop(0)

    def get_tier(self, container_name: str) -> int:
        """
        Single-window tier classification with symmetric hysteresis.
        Returns:
            1 for Aggressive
            2 for Balanced
            3 for Soft
        """
        window = self._windows[container_name]

        # Cold-start guard: need minimum samples before tier detection activates
        total_samples = len(window)
        if total_samples < COLD_START_SAMPLES:
            return 2  # Fallback Tier 2 (Balanced)

        p50 = _percentile(window, 50)
        p95 = _percentile(window, 95)

        # Guard: hindari division by zero saat idle
        if p50 <= 0:
            raw_tier = 3  # Soft
        else:
            spike_ratio = p95 / p50
            if spike_ratio > TIER1_AGGRESSIVE_RATIO:
                raw_tier = 1
            elif spike_ratio >= TIER2_BALANCED_RATIO:
                raw_tier = 2
            else:
                raw_tier = 3

        # === Symmetric Hysteresis ===
        if container_name not in self._hysteresis:
            self._hysteresis[container_name] = {
                "current": raw_tier, "pending": raw_tier, "count": 0
            }
            return raw_tier

        state = self._hysteresis[container_name]
        if raw_tier == state["current"]:
            # Still at current tier — reset any pending transition
            state["pending"] = raw_tier
            state["count"] = 0
            return state["current"]

        if raw_tier == state["pending"]:
            # Same pending tier — increment counter
            state["count"] += 1
            if state["count"] >= TIER_HYSTERESIS_SAMPLES:
                state["current"] = raw_tier
                state["count"] = 0
                return raw_tier
            return state["current"]  # Hold previous tier
        else:
            # New different pending tier — start fresh count
            state["pending"] = raw_tier
            state["count"] = 1
            if TIER_HYSTERESIS_SAMPLES <= 1:
                state["current"] = raw_tier
                state["count"] = 0
                return raw_tier
            return state["current"]  # Hold previous tier

    def get_stats(self, container_name: str) -> dict:
        """Return statistik dari window untuk logging/reporting."""
        window = self._windows[container_name]

        if len(window) < 2:
            return {"p50": 0.0, "p95": 0.0, "spike_ratio": 0.0,
                    "samples": len(window), "short_ratio": 0.0}

        p50 = _percentile(window, 50)
        p95 = _percentile(window, 95)
        ratio = (p95 / p50) if p50 > 0 else 0.0

        return {
            "p50":         round(p50, 2),
            "p95":         round(p95, 2),
            "spike_ratio": round(ratio, 3),
            "samples":     len(window),
            "short_ratio": 0.0,
        }

    def cleanup(self, active_containers: set):
        """Remove tracking state for containers that no longer exist."""
        dead = [name for name in self._windows if name not in active_containers]
        for name in dead:
            del self._windows[name]
            self._hysteresis.pop(name, None)