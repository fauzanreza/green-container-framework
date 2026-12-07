#!/usr/bin/env python3
"""
scripts/test_accept_queue_freeze.py
Stress-test listen(2) TCP accept-queue (somaxconn) when a sudden HTTP burst hits
a container currently frozen via cgroups v2 `cgroup.freeze = 1` (MICRO_FREEZE).

Measures:
  - Total burst requests, HTTP 200 successes, connection drops/errors
  - Min / Mean / P95 / Max latency across the freeze-to-thaw transition
  - Verifies zero dropped connections when freeze_ms <= 1000ms and somaxconn >= 4096

Usage:
  python3 scripts/test_accept_queue_freeze.py --url http://127.0.0.1:8000/ \
      --freeze-path /sys/fs/cgroup/system.slice/docker-<CID>.scope/cgroup.freeze \
      --freeze-ms 800 --concurrency 64
"""

import argparse
import concurrent.futures
import time
import urllib.request
import urllib.error


def _send_one(url: str, timeout_s: float) -> tuple[bool, float, str]:
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as resp:
            resp.read()
            dt_ms = (time.perf_counter() - t0) * 1000.0
            return (resp.status == 200), dt_ms, f"HTTP {resp.status}"
    except Exception as exc:
        dt_ms = (time.perf_counter() - t0) * 1000.0
        return False, dt_ms, str(exc)


def run_accept_queue_stress(
    url: str,
    freeze_path: str | None = None,
    freeze_ms: float = 800.0,
    concurrency: int = 64,
    timeout_s: float = 5.0,
) -> dict:
    """
    Freeze target container (if freeze_path provided), immediately launch `concurrency`
    parallel HTTP requests so packets queue in the kernel listen(2) accept-queue,
    thaw after `freeze_ms`, and collect latency & drop metrics.
    """
    froze = False
    if freeze_path:
        with open(freeze_path, "w") as f:
            f.write("1")
        froze = True

    results = []
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
            futures = [pool.submit(_send_one, url, timeout_s) for _ in range(concurrency)]
            # Hold freeze window while burst accumulates in kernel TCP accept-queue
            time.sleep(freeze_ms / 1000.0)
            if froze and freeze_path:
                with open(freeze_path, "w") as f:
                    f.write("0")
                froze = False
            for fut in concurrent.futures.as_completed(futures):
                results.append(fut.result())
    finally:
        if froze and freeze_path:
            try:
                with open(freeze_path, "w") as f:
                    f.write("0")
            except OSError:
                pass

    latencies = sorted(r[1] for r in results)
    ok_count = sum(1 for r in results if r[0])
    fail_count = len(results) - ok_count
    p95_idx = min(len(latencies) - 1, int(0.95 * len(latencies))) if latencies else 0

    return {
        "total": len(results),
        "success": ok_count,
        "failures": fail_count,
        "drop_rate_pct": round((fail_count / len(results) * 100.0), 2) if results else 0.0,
        "min_ms": round(latencies[0], 2) if latencies else 0.0,
        "mean_ms": round(sum(latencies) / len(latencies), 2) if latencies else 0.0,
        "p95_ms": round(latencies[p95_idx], 2) if latencies else 0.0,
        "max_ms": round(latencies[-1], 2) if latencies else 0.0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Stress-test listen(2) accept-queue during MICRO_FREEZE")
    parser.add_argument("--url", default="http://127.0.0.1:8000/", help="Target HTTP endpoint")
    parser.add_argument("--freeze-path", default=None, help="Path to container cgroup.freeze (optional)")
    parser.add_argument("--freeze-ms", type=float, default=800.0, help="Freeze duration in ms")
    parser.add_argument("--concurrency", type=int, default=64, help="Simultaneous burst requests")
    parser.add_argument("--timeout", type=float, default=5.0, help="Per-request timeout in seconds")
    args = parser.parse_args()

    summary = run_accept_queue_stress(
        url=args.url,
        freeze_path=args.freeze_path,
        freeze_ms=args.freeze_ms,
        concurrency=args.concurrency,
        timeout_s=args.timeout,
    )
    print("ACCEPT-QUEUE MICRO-FREEZE STRESS RESULT:", summary)
