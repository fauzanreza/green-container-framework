# framework/shaper.py
# Layer 4: Adaptive Resource Shaping
# Writes directly to cgroupfs v2 (cpu.max, memory.max).
# Priority containers are shielded.
#
# Hardening:
#   - Memory shaping (PRD §4.1 lists --memory as a shaping target)
#   - Write-back validation (read after write to catch kernel rejections)

import os
import logging
from .config import (
    CPU_PERIOD, DRY_RUN,
    MEM_CAP_GUARDRAIL_RATIO, MEM_CAP_AGGRESSIVE_RATIO,
    MEMORY_HIGH_RATIO,
)

logger = logging.getLogger("hecf.shaper")


def get_cgroup_path(container_id: str) -> str:
    paths = [
        f"/sys/fs/cgroup/system.slice/docker-{container_id}.scope",
        f"/sys/fs/cgroup/docker/{container_id}",
        f"/sys/fs/cgroup/system.slice/docker.service/docker-{container_id}.scope"
    ]
    for p in paths:
        if os.path.exists(p):
            if "docker" not in p:
                logger.error("Security violation: attempt to shape non-docker cgroup %s", p)
                return None
            return p
    return None


def shape_container(
    container_name: str,
    container_id: str,
    priority: bool,
    cpu_quota: int,
    cpu_period: int = CPU_PERIOD,
    dry_run: bool = DRY_RUN,
    mem_ratio: float = None,
    host_mem_bytes: int = 0,
) -> bool:
    """
    Apply CPU and memory limits via cgroups v2.

    Args:
        mem_ratio: If set, apply memory cap as ratio of host_mem_bytes
                   (e.g. 0.70 = 70% of host RAM). Only for non-priority.
        host_mem_bytes: Total host RAM in bytes (needed when mem_ratio is set).
    """
    # Priority containers are shielded from hard caps (except if unlimited/soft)
    if priority and cpu_quota > 0:
        logger.info("[SHIELD] %s is priority container, skipping hard cap.", container_name)
        return True

    if dry_run:
        if cpu_quota <= 0:
            logger.info("[DRY-RUN] %s: remove CPU limit", container_name)
        else:
            cores = cpu_quota / cpu_period
            logger.info("[DRY-RUN] %s: set CPU=%.2f core (quota=%d)", container_name, cores, cpu_quota)
        if mem_ratio and not priority:
            mem_bytes = int(host_mem_bytes * mem_ratio) if host_mem_bytes > 0 else 0
            logger.info("[DRY-RUN] %s: set MEM=%d MB (ratio=%.0f%%)",
                        container_name, mem_bytes // (1024*1024), mem_ratio * 100)
        return True

    cgroup_path = get_cgroup_path(container_id)
    if not cgroup_path:
        logger.warning("cgroup path not found for %s, skip shaping", container_name)
        return False

    # === CPU Shaping ===
    cpu_ok = _write_cpu(cgroup_path, container_name, cpu_quota, cpu_period)

    # === Memory Shaping (non-priority only, under Guardrail/Aggressive) ===
    mem_ok = True
    if mem_ratio and not priority and host_mem_bytes > 0:
        mem_ok = _write_memory(cgroup_path, container_name, mem_ratio, host_mem_bytes)

    return cpu_ok and mem_ok


def _write_cpu(cgroup_path: str, container_name: str,
               cpu_quota: int, cpu_period: int) -> bool:
    """Write CPU limits to cpu.max with read-back validation."""
    cpu_max_path = os.path.join(cgroup_path, "cpu.max")

    # Buffer Minimum / Guardrail
    # Minimum 0.2 CPU Core so it doesn't throttle down to 0 and get stuck during spikes
    MIN_CPU_CORE = 0.2
    if 0 < cpu_quota < int(cpu_period * MIN_CPU_CORE):
        cpu_quota = int(cpu_period * MIN_CPU_CORE)

    try:
        if cpu_quota <= 0:
            expected = "max"
            with open(cpu_max_path, "w") as f:
                f.write("max")
        else:
            expected = f"{int(cpu_quota)} {int(cpu_period)}"
            with open(cpu_max_path, "w") as f:
                f.write(expected)

        # Read-back validation — catch silent kernel rejections
        if not _validate_write(cpu_max_path, expected, container_name, "cpu.max"):
            # Retry once
            logger.warning("Retrying cpu.max write for %s...", container_name)
            with open(cpu_max_path, "w") as f:
                f.write(expected)

        if cpu_quota <= 0:
            logger.info("Shaped %s: CPU limit REMOVED", container_name)
        else:
            cores = cpu_quota / cpu_period
            logger.info("Shaped %s: CPU=%.2f core (quota=%d, period=%d)",
                        container_name, cores, cpu_quota, cpu_period)
        return True

    except OSError as e:
        logger.error("Failed to shape CPU for '%s': %s", container_name, str(e))
        return False


def _write_memory(cgroup_path: str, container_name: str,
                  mem_ratio: float, host_mem_bytes: int) -> bool:
    """Write memory limits to memory.max, memory.high (soft-brake), and memory.swap.max."""
    mem_bytes = int(host_mem_bytes * mem_ratio)

    # === memory.max (hard limit) ===
    mem_max_path = os.path.join(cgroup_path, "memory.max")
    try:
        with open(mem_max_path, "w") as f:
            f.write(str(mem_bytes))
        logger.info("Shaped %s: MEM=%d MB (ratio=%.0f%%)",
                    container_name, mem_bytes // (1024*1024), mem_ratio * 100)
    except OSError as e:
        logger.error("Failed to shape memory.max for '%s': %s", container_name, e)
        return False

    # === memory.high soft-brake (Gap #9) ===
    mem_high_path = os.path.join(cgroup_path, "memory.high")
    mem_high_bytes = int(mem_bytes * MEMORY_HIGH_RATIO)
    try:
        with open(mem_high_path, "w") as f:
            f.write(str(mem_high_bytes))
        logger.debug("Shaped %s: memory.high=%d MB (%.0f%% of max)",
                     container_name, mem_high_bytes // (1024*1024),
                     MEMORY_HIGH_RATIO * 100)
    except OSError as e:
        logger.debug("memory.high not writable for %s: %s", container_name, e)

    # === memory.swap.max (Gap #8) ===
    _write_swap_max(cgroup_path, container_name, mem_bytes)

    return True


def _validate_write(path: str, expected: str, container_name: str, label: str) -> bool:
    """Read back a cgroup file and check it matches what was written."""
    try:
        with open(path, "r") as f:
            actual = f.read().strip()
        # Kernel may normalize whitespace or format slightly differently
        if expected == "max":
            return "max" in actual
        # For quota values like "50000 100000", check the quota part
        return actual.startswith(expected.split()[0])
    except OSError:
        logger.debug("Could not validate %s write for %s", label, container_name)
        return True  # Don't block on validation read failure


def _write_swap_max(cgroup_path: str, container_name: str,
                    mem_limit_bytes: int):
    """Write memory.swap.max based on zram availability (Gap #8)."""
    swap_max_path = os.path.join(cgroup_path, "memory.swap.max")
    if not os.path.exists(swap_max_path):
        return

    zram_size = _get_zram_size()
    if zram_size > 0:
        # zram available — allow compressed swap up to min(mem_limit, zram_size)
        swap_limit = min(mem_limit_bytes, zram_size)
        logger.debug("zram detected (%d MB) — setting swap.max=%d MB for %s",
                     zram_size // (1024*1024), swap_limit // (1024*1024),
                     container_name)
    else:
        # No zram — disable swap to prevent disk thrashing
        swap_limit = 0
        logger.debug("No zram — disabling swap for %s", container_name)

    try:
        with open(swap_max_path, "w") as f:
            f.write(str(swap_limit))
    except OSError as e:
        logger.debug("memory.swap.max not writable for %s: %s", container_name, e)


def _get_zram_size() -> int:
    """Check if host has zram-backed swap and return its size in bytes."""
    try:
        import glob
        for disksize_path in glob.glob("/sys/block/zram*/disksize"):
            with open(disksize_path) as f:
                size = int(f.read().strip())
                if size > 0:
                    return size
    except (OSError, ValueError):
        pass
    return 0


def consolidate_cores(
    container_name: str,
    container_id: str,
    priority: bool,
    consolidate: bool,
    cpu_count: int = 4,
    pin_cpus: str = "0",
    dry_run: bool = DRY_RUN,
) -> bool:
    """
    Dynamic Core Consolidation via cgroups v2 `cpuset.cpus`.
    When a non-priority container has low/moderate load (EMA < threshold),
    pinning it to a single physical core (e.g. "0") lets the other physical core(s)
    enter deep Intel C6/C7 sleep states, directly lowering RAPL package Watts.
    When load rises or under Guardrail/Preemptive Scale-Up, restores all host CPUs ("0-{N-1}").
    """
    if priority and consolidate:
        return True

    target_cpus = str(pin_cpus) if consolidate else (f"0-{max(0, int(cpu_count) - 1)}" if cpu_count > 1 else "0")
    if dry_run:
        logger.debug("[DRY-RUN] %s: cpuset.cpus=%s", container_name, target_cpus)
        return True

    cgroup_path = get_cgroup_path(container_id)
    if not cgroup_path:
        return False

    cpuset_path = os.path.join(cgroup_path, "cpuset.cpus")
    if not os.path.exists(cpuset_path):
        return False

    try:
        with open(cpuset_path, "r") as f:
            current = f.read().strip()
        if current == target_cpus:
            return True
        with open(cpuset_path, "w") as f:
            f.write(target_cpus)
        logger.info("Core consolidation %s: cpuset.cpus=%s", container_name, target_cpus)
        return True
    except OSError as e:
        logger.debug("cpuset.cpus not writable for %s: %s", container_name, e)
        return False


def reclaim_memory(container_id: str, container_name: str) -> bool:
    """
    C7: Proactive memory reclaim via cgroups v2 memory.reclaim (kernel ≥ 6.1).

    Triggers the kernel to reclaim reclaimable page cache from a container,
    reducing its RAM footprint while it is idle/frozen. This frees physical
    memory for active containers without evicting anonymous pages.

    Returns True if reclaim was triggered, False if not available.
    Gracefully degrades on kernel < 6.1 where memory.reclaim doesn't exist.
    """
    cgroup_path = get_cgroup_path(container_id)
    if not cgroup_path:
        return False

    reclaim_path = os.path.join(cgroup_path, "memory.reclaim")
    if not os.path.exists(reclaim_path):
        # kernel < 6.1 — memory.reclaim not available
        return False

    try:
        # Write number of bytes to reclaim; "0" means reclaim as much as possible
        # The kernel will reclaim reclaimable pages (file-backed, clean pages)
        with open(reclaim_path, "w") as f:
            f.write("0")
        logger.debug("Memory reclaim triggered for %s", container_name)
        return True
    except OSError as e:
        logger.debug("memory.reclaim failed for %s: %s", container_name, e)
        return False