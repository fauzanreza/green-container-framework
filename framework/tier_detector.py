# framework/tier_detector.py
# Layer 3B: Tier Detection Engine
#
# Single sliding window (TIER_WINDOW samples via O(1) collections.deque),
# with optional O(1) time & O(1) memory P² Online Quantile Estimator
# (Jain & Chlamtac, CACM 1985) for P50 and P95.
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

from collections import defaultdict, deque
from .config import (
    TIER_WINDOW,
    COLD_START_SAMPLES,
    TIER1_AGGRESSIVE_RATIO,
    TIER2_BALANCED_RATIO,
    TIER_HYSTERESIS_SAMPLES,
    USE_P2_QUANTILE,
)


def _percentile(values, q: float) -> float:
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


class P2QuantileEstimator:
    """
    O(1) time and O(1) memory streaming quantile estimator (Jain & Chlamtac, 1985).
    Maintains 5 marker heights and positions without storing the full sample stream.
    """

    def __init__(self, p: float):
        self.p = float(p)
        self._init_buf: list[float] = []
        self.count = 0
        self.q = [0.0] * 5
        self.n = [0, 1, 2, 3, 4]
        self.np_pos = [0.0, 2.0 * p, 4.0 * p, 2.0 + 2.0 * p, 4.0]
        self.dn = [0.0, p / 2.0, p, (1.0 + p) / 2.0, 1.0]

    def update(self, x: float):
        x = float(x)
        self.count += 1
        if len(self._init_buf) < 5:
            self._init_buf.append(x)
            if len(self._init_buf) == 5:
                self.q = sorted(self._init_buf)
            return

        if x < self.q[0]:
            self.q[0] = x
            k = 0
        elif x < self.q[1]:
            k = 0
        elif x < self.q[2]:
            k = 1
        elif x < self.q[3]:
            k = 2
        elif x <= self.q[4]:
            k = 3
        else:
            self.q[4] = x
            k = 3

        for i in range(k + 1, 5):
            self.n[i] += 1
        for i in range(5):
            self.np_pos[i] += self.dn[i]

        for i in range(1, 4):
            d = self.np_pos[i] - self.n[i]
            if (d >= 1.0 and self.n[i + 1] - self.n[i] > 1) or (d <= -1.0 and self.n[i - 1] - self.n[i] < -1):
                ds = 1 if d >= 1.0 else -1
                # Parabolic P² prediction
                n_im1, n_i, n_ip1 = self.n[i - 1], self.n[i], self.n[i + 1]
                q_im1, q_i, q_ip1 = self.q[i - 1], self.q[i], self.q[i + 1]
                num1 = (n_i - n_im1 + ds) * (q_ip1 - q_i) / (n_ip1 - n_i)
                num2 = (n_ip1 - n_i - ds) * (q_i - q_im1) / (n_i - n_im1)
                q_new = q_i + (ds / (n_ip1 - n_im1)) * (num1 + num2)
                if q_im1 < q_new < q_ip1:
                    self.q[i] = q_new
                else:
                    # Linear fallback
                    self.q[i] = q_i + ds * (self.q[i + ds] - q_i) / (self.n[i + ds] - n_i)
                self.n[i] += ds

    def estimate(self) -> float:
        if self.count == 0:
            return 0.0
        if len(self._init_buf) < 5:
            return _percentile(self._init_buf, self.p * 100.0)
        return float(self.q[2])


class TierDetector:
    def __init__(self, use_p2: bool = None):
        self._use_p2 = USE_P2_QUANTILE if use_p2 is None else bool(use_p2)
        # O(1) bounded circular buffer per container
        self._windows: dict = defaultdict(lambda: deque(maxlen=TIER_WINDOW))
        self._p2_estimators: dict = {}
        # Hysteresis state: container_name -> {"current": int, "pending": int, "count": int}
        self._hysteresis: dict = {}

    def add_sample(self, container_name: str, cpu: float):
        """Tambahkan sampel CPU ke circular buffer O(1) (dan estimator P² bila aktif)."""
        self._windows[container_name].append(cpu)
        if self._use_p2:
            if container_name not in self._p2_estimators:
                self._p2_estimators[container_name] = (
                    P2QuantileEstimator(0.50),
                    P2QuantileEstimator(0.95),
                )
            p50_est, p95_est = self._p2_estimators[container_name]
            p50_est.update(cpu)
            p95_est.update(cpu)

    def _compute_p50_p95(self, container_name: str) -> tuple[float, float]:
        if self._use_p2 and container_name in self._p2_estimators:
            p50_est, p95_est = self._p2_estimators[container_name]
            return p50_est.estimate(), p95_est.estimate()
        window = self._windows[container_name]
        return _percentile(window, 50), _percentile(window, 95)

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

        p50, p95 = self._compute_p50_p95(container_name)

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
            state["pending"] = raw_tier
            state["count"] = 0
            return state["current"]

        if raw_tier == state["pending"]:
            state["count"] += 1
            if state["count"] >= TIER_HYSTERESIS_SAMPLES:
                state["current"] = raw_tier
                state["count"] = 0
                return raw_tier
            return state["current"]
        else:
            state["pending"] = raw_tier
            state["count"] = 1
            if TIER_HYSTERESIS_SAMPLES <= 1:
                state["current"] = raw_tier
                state["count"] = 0
                return raw_tier
            return state["current"]

    def get_stats(self, container_name: str) -> dict:
        """Return statistik dari window untuk logging/reporting."""
        window = self._windows[container_name]

        if len(window) < 2:
            return {"p50": 0.0, "p95": 0.0, "spike_ratio": 0.0,
                    "samples": len(window), "short_ratio": 0.0}

        p50, p95 = self._compute_p50_p95(container_name)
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
            self._p2_estimators.pop(name, None)
