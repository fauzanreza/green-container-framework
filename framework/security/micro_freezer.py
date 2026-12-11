# framework/security/micro_freezer.py
# Layer 4 Extension: Micro-Freezing via cgroup.freeze (cgroups v2)
# Architecture §10.5, PRD §12.5
#
# Supports three thaw/cycling modes (`timer_mode`):
#   - "pulsed" (default): SLA-safe duty-cycle freezing during idle windows
#     (e.g. 400ms frozen / 100ms awake = 80% idle freeze duty cycle, while
#     guaranteeing worst-case wakeup latency <= 400ms < 500ms SLA).
#   - "async_timer": single-shot non-blocking threading.Timer thaw at max_freeze_duration_ms.
#   - "tick_based": thaw evaluated only on the main polling tick.

import os
import time
import logging
import threading

logger = logging.getLogger("hecf.security.micro_freezer")


class MicroFreezer:
    """
    Micro-Freezing engine: drops idle non-priority containers to literal 0% CPU
    via cgroup.freeze (cgroups v2 only).
    Thaw is sub-millisecond since memory state is never evicted.
    """

    def __init__(self, idle_trigger_seconds: float = 2.0,
                 max_freeze_duration_ms: float = 1000.0,
                 ebpf_sensor=None, dry_run: bool = False,
                 timer_mode: str = "async_timer",
                 pulse_freeze_ms: float = 400.0,
                 pulse_thaw_ms: float = 100.0):
        self._idle_trigger = idle_trigger_seconds
        self._max_freeze_ms = max_freeze_duration_ms
        self._ebpf_sensor = ebpf_sensor
        self._dry_run = dry_run
        self._timer_mode = timer_mode if timer_mode in ("pulsed", "async_timer", "tick_based") else "async_timer"
        self._pulse_freeze_ms = max(20.0, float(pulse_freeze_ms))
        self._pulse_thaw_ms = max(20.0, float(pulse_thaw_ms))
        self._watchdog = None
        self._lock = threading.Lock()
        self._timers = {}        # container_id -> threading.Timer (async_timer mode)
        self._pulse_stops = {}   # container_id -> threading.Event (pulsed mode)

        # container_id -> {"frozen": bool, "frozen_at": float, "last_activity": float, "pulsing": bool}
        self._state = {}
        self._cumulative_freeze_seconds = {}

        logger.info(
            "Micro-Freezer initialized (idle_trigger=%.1fs, max_freeze=%dms, "
            "dry_run=%s, timer_mode=%s, pulse=%dms/%dms)",
            idle_trigger_seconds, max_freeze_duration_ms, dry_run,
            self._timer_mode, self._pulse_freeze_ms, self._pulse_thaw_ms,
        )

    def set_watchdog(self, watchdog):
        """Attach WatchdogThaw instance for automatic background thawing safety net."""
        self._watchdog = watchdog

    def record_activity(self, container_id: str):
        """Record that a container had activity (request, I/O, etc.) — stops freeze/pulse immediately."""
        now = time.time()
        should_thaw = False
        with self._lock:
            if container_id not in self._state:
                self._state[container_id] = {
                    "frozen": False, "frozen_at": 0.0, "last_activity": now, "pulsing": False,
                }
            else:
                self._state[container_id]["last_activity"] = now
                if self._state[container_id].get("frozen") or self._state[container_id].get("pulsing"):
                    should_thaw = True
        if should_thaw:
            self._thaw(container_id, reason="new_activity")

    def evaluate(self, container_name: str, container_id: str,
                 priority: bool, cpu_percent: float) -> dict:
        """
        Evaluate whether a container should be frozen or thawed.
        Returns: {"action": "none"|"freeze"|"thaw"|"defer", "reason": str}
        """
        if priority:
            return {"action": "none", "reason": "priority_exempt"}

        now = time.time()
        state = self._state.get(container_id)
        if state is None:
            self._state[container_id] = {
                "frozen": False, "frozen_at": 0.0, "last_activity": now, "pulsing": False,
            }
            return {"action": "none", "reason": "first_seen"}

        # If pulsing is already active in background and container is still idle -> keep pulsing
        if state.get("pulsing"):
            if cpu_percent > 1.0:
                self._thaw(container_id, reason="cpu_activity_detected")
                return {"action": "thaw", "reason": "cpu_activity_detected"}
            return {"action": "freeze", "reason": "pulsed_idle_active"}

        # If single-shot frozen, check max duration -> force thaw
        if state["frozen"]:
            frozen_duration_ms = (now - state["frozen_at"]) * 1000.0
            if frozen_duration_ms >= self._max_freeze_ms:
                self._thaw(container_id, reason="max_duration_reached")
                return {"action": "thaw", "reason": f"max_duration:{frozen_duration_ms:.0f}ms"}
            return {"action": "none", "reason": "already_frozen"}

        idle_duration = now - state["last_activity"]
        populated = self._check_populated(container_id)
        if idle_duration < self._idle_trigger:
            return {"action": "none", "reason": f"not_idle_enough:{idle_duration:.1f}s"}
        if populated is True and cpu_percent > 1.0:
            return {"action": "none", "reason": "populated_active"}

        if self._ebpf_sensor and self._ebpf_sensor.has_open_connections(container_id):
            logger.debug("[DEFER] %s has open connections — deferring freeze", container_name)
            return {"action": "defer", "reason": "open_connections"}

        self._freeze(container_name, container_id)
        return {"action": "freeze", "reason": f"idle:{idle_duration:.1f}s"}

    def _write_freeze_file(self, container_name: str, container_id: str, val: str) -> bool:
        freeze_path = self._get_freeze_path(container_id)
        if not freeze_path:
            if not self._dry_run:
                logger.warning("Cannot write cgroup.freeze=%s for %s: path not found", val, container_name)
                return False
            return True
        if self._dry_run:
            return True
        try:
            with open(freeze_path, "w") as f:
                f.write(val)
            return True
        except OSError as e:
            logger.error("Failed writing cgroup.freeze=%s for %s: %s", val, container_name, e)
            return False

    def _freeze(self, container_name: str, container_id: str):
        """Freeze container (pulsed duty-cycle, async_timer, or tick_based)."""
        if self._timer_mode == "pulsed":
            self._start_pulsed_freeze(container_name, container_id)
            return

        if not self._write_freeze_file(container_name, container_id, "1"):
            return
        if self._dry_run:
            logger.info("[DRY-RUN] Would FREEZE %s", container_name)
        else:
            logger.info("[FROZEN] %s → 0%% CPU (cgroup.freeze=1)", container_name)

        with self._lock:
            self._state[container_id]["frozen"] = True
            self._state[container_id]["frozen_at"] = time.time()
            if self._timer_mode == "async_timer" and self._max_freeze_ms > 0:
                self._cancel_timer_locked(container_id)
                t = threading.Timer(self._max_freeze_ms / 1000.0, self._async_auto_thaw, args=(container_id,))
                t.daemon = True
                t.name = f"hecf-thaw-{container_id[:8]}"
                self._timers[container_id] = t
                t.start()
        if self._watchdog:
            self._watchdog.track_freeze(container_id)

    def _start_pulsed_freeze(self, container_name: str, container_id: str):
        """Start SLA-safe pulsed duty-cycle freeze (e.g. 400ms frozen / 100ms awake)."""
        with self._lock:
            if container_id in self._pulse_stops:
                return
            stop_ev = threading.Event()
            self._pulse_stops[container_id] = stop_ev
            self._state[container_id]["pulsing"] = True

        logger.info(
            "[PULSED-FREEZE] Started for %s (%dms frozen / %dms awake, duty=%.0f%%)",
            container_name, self._pulse_freeze_ms, self._pulse_thaw_ms,
            (self._pulse_freeze_ms / (self._pulse_freeze_ms + self._pulse_thaw_ms)) * 100.0,
        )
        t = threading.Thread(
            target=self._pulse_loop,
            args=(container_name, container_id, stop_ev),
            daemon=True,
            name=f"hecf-pulse-{container_id[:8]}",
        )
        t.start()

    def _pulse_loop(self, container_name: str, container_id: str, stop_ev: threading.Event):
        freeze_s = self._pulse_freeze_ms / 1000.0
        thaw_s = self._pulse_thaw_ms / 1000.0
        try:
            while not stop_ev.is_set():
                if not self._write_freeze_file(container_name, container_id, "1"):
                    break
                t_start = time.time()
                with self._lock:
                    if container_id in self._state:
                        self._state[container_id]["frozen"] = True
                        self._state[container_id]["frozen_at"] = t_start
                if self._watchdog:
                    self._watchdog.track_freeze(container_id)

                # Wait freeze window (interruptible in <1ms if stop_ev is set)
                interrupted = stop_ev.wait(freeze_s)

                # Thaw sub-cycle and accumulate exact frozen duration
                self._write_freeze_file(container_name, container_id, "0")
                elapsed = max(0.0, time.time() - t_start)
                with self._lock:
                    if container_id in self._state:
                        self._state[container_id]["frozen"] = False
                        self._state[container_id]["frozen_at"] = 0.0
                    self._cumulative_freeze_seconds[container_id] = (
                        self._cumulative_freeze_seconds.get(container_id, 0.0) + elapsed
                    )
                if self._watchdog:
                    self._watchdog.track_thaw(container_id)

                if interrupted or stop_ev.is_set():
                    break
                # Awake window so kernel TCP backlog drains within SLA;
                # measure cgroup CPU usage delta during awake window to self-thaw in <100ms on traffic!
                u0 = self._read_usage_usec(container_id)
                if stop_ev.wait(thaw_s):
                    break
                u1 = self._read_usage_usec(container_id)
                if u0 is not None and u1 is not None:
                    # >5% of 1 core active CPU during the awake window => real traffic arrived
                    active_threshold_usec = max(2000, int(thaw_s * 1_000_000 * 0.05))
                    if (u1 - u0) >= active_threshold_usec:
                        with self._lock:
                            if container_id in self._state:
                                self._state[container_id]["last_activity"] = time.time()
                        logger.info(
                            "[PULSED-FREEZE] Traffic detected in awake window for %s (du=%d us) — auto-thawing",
                            container_name, u1 - u0,
                        )
                        break
        finally:
            self._write_freeze_file(container_name, container_id, "0")
            with self._lock:
                self._pulse_stops.pop(container_id, None)
                if container_id in self._state:
                    self._state[container_id]["frozen"] = False
                    self._state[container_id]["frozen_at"] = 0.0
                    self._state[container_id]["pulsing"] = False
            if self._watchdog:
                self._watchdog.track_thaw(container_id)

    def _async_auto_thaw(self, container_id: str):
        if self.is_frozen(container_id):
            self._thaw(container_id, reason="async_max_duration_reached")

    def _cancel_timer_locked(self, container_id: str):
        timer = self._timers.pop(container_id, None)
        if timer is not None:
            timer.cancel()

    def _thaw(self, container_id: str, reason: str = ""):
        """Write 0 to cgroup.freeze and stop any active timer/pulse loop (sub-1ms)."""
        with self._lock:
            self._cancel_timer_locked(container_id)
            stop_ev = self._pulse_stops.pop(container_id, None)
            if stop_ev is not None:
                stop_ev.set()
            state = self._state.get(container_id)
            if not state:
                return
            was_frozen = bool(state.get("frozen"))
            was_pulsing = bool(state.get("pulsing"))
            if not was_frozen and not was_pulsing:
                return
            if was_frozen and state.get("frozen_at", 0) > 0:
                freeze_duration = max(0.0, time.time() - state["frozen_at"])
                self._cumulative_freeze_seconds[container_id] = (
                    self._cumulative_freeze_seconds.get(container_id, 0.0) + freeze_duration
                )
            state["frozen"] = False
            state["frozen_at"] = 0.0
            state["pulsing"] = False

        if self._watchdog:
            self._watchdog.track_thaw(container_id)

        freeze_path = self._get_freeze_path(container_id)
        if not freeze_path:
            logger.debug("No cgroup.freeze path for %s — state updated only", container_id[:12])
            return

        if self._dry_run:
            logger.info("[DRY-RUN] Would THAW %s (reason: %s)", container_id[:12], reason)
        else:
            try:
                with open(freeze_path, "w") as f:
                    f.write("0")
                logger.info("[THAWED] %s (reason: %s)", container_id[:12], reason)
            except OSError as e:
                logger.error("Failed to thaw %s: %s", container_id[:12], e)

    def _get_freeze_path(self, container_id: str) -> str:
        paths = [
            f"/sys/fs/cgroup/system.slice/docker-{container_id}.scope/cgroup.freeze",
            f"/sys/fs/cgroup/docker/{container_id}/cgroup.freeze",
            f"/sys/fs/cgroup/system.slice/docker.service/docker-{container_id}.scope/cgroup.freeze",
        ]
        for p in paths:
            if os.path.exists(p):
                if "docker" not in p:
                    logger.error("Security violation: attempt to freeze non-docker cgroup %s", p)
                    return None
                return p
        return None

    def is_frozen(self, container_id: str) -> bool:
        """Return True if container is currently frozen or actively duty-cycle pulsing."""
        with self._lock:
            state = self._state.get(container_id)
            return state is not None and bool(state.get("frozen") or state.get("pulsing"))

    def get_cumulative_freeze_seconds(self, container_id: str) -> float:
        with self._lock:
            total = self._cumulative_freeze_seconds.get(container_id, 0.0)
            state = self._state.get(container_id)
            if state and state.get("frozen") and state.get("frozen_at", 0) > 0:
                total += max(0.0, time.time() - state["frozen_at"])
            return round(total, 3)

    def thaw_all(self):
        with self._lock:
            cids = [cid for cid, st in self._state.items() if st.get("frozen") or st.get("pulsing")]
        for cid in cids:
            self._thaw(cid, reason="emergency_thaw_all")

    def cleanup(self, active_containers_ids: set):
        with self._lock:
            dead = [cid for cid in list(self._state.keys()) if cid not in active_containers_ids]
        for cid in dead:
            self._thaw(cid, reason="container_disappeared")
            with self._lock:
                self._cancel_timer_locked(cid)
                self._state.pop(cid, None)
                self._cumulative_freeze_seconds.pop(cid, None)

    def _check_populated(self, container_id: str):
        events_path = self._get_events_path(container_id)
        if not events_path:
            return None
        try:
            with open(events_path) as f:
                for line in f:
                    if line.startswith("populated"):
                        return int(line.split()[1]) == 1
        except (OSError, ValueError, IndexError):
            pass
        return None

    def _read_usage_usec(self, container_id: str) -> int | None:
        """Read cgroup cpu.stat usage_usec for sub-second awake-window traffic detection."""
        paths = [
            f"/sys/fs/cgroup/system.slice/docker-{container_id}.scope/cpu.stat",
            f"/sys/fs/cgroup/docker/{container_id}/cpu.stat",
            f"/sys/fs/cgroup/system.slice/docker.service/docker-{container_id}.scope/cpu.stat",
        ]
        for p in paths:
            if os.path.exists(p):
                try:
                    with open(p, "r") as f:
                        for line in f:
                            if line.startswith("usage_usec"):
                                return int(line.split()[1])
                except (OSError, ValueError, IndexError):
                    return None
        return None

    def _get_events_path(self, container_id: str) -> str:
        paths = [
            f"/sys/fs/cgroup/system.slice/docker-{container_id}.scope/cgroup.events",
            f"/sys/fs/cgroup/docker/{container_id}/cgroup.events",
            f"/sys/fs/cgroup/system.slice/docker.service/docker-{container_id}.scope/cgroup.events",
        ]
        for p in paths:
            if os.path.exists(p):
                if "docker" not in p:
                    logger.error("Security violation: attempt to read events of non-docker cgroup %s", p)
                    return None
                return p
        return None
