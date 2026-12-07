# locustfiles/locustfile.py
# Load Generator untuk eksperimen HECF (Stage A / B / B+ / Stage C)
# Mendukung 2 mode generator beban:
#   1. closed_loop (default): wait_time = between(0.1, 1.0)
#   2. open_loop (Stage C):   constant_throughput(rps_per_user) agar total arrival rate (RPS)
#                             konstan lintas mode dan E_req dapat dibandingkan tanpa confounding RPS.
#
# Environment Variables:
#   WORKLOAD_TYPE   : "json" | "static" | "db" | "all" (default: "all")
#   LOAD_MODE       : "closed_loop" | "open_loop" (default: "closed_loop")
#   TARGET_RPS      : Target total requests/sec pada mode open_loop (default: 200)
#   LOCUST_USERS    : Jumlah user aktif (digunakan untuk menghitung rps_per_user = TARGET_RPS / USERS)

import os
from locust import HttpUser, task, between, constant_throughput

WORKLOAD = os.environ.get("WORKLOAD_TYPE", "all").lower()
LOAD_MODE = os.environ.get("LOAD_MODE", "closed_loop").lower()
TARGET_RPS = float(os.environ.get("TARGET_RPS", "200"))
PLANNED_USERS = max(1, int(os.environ.get("LOCUST_USERS", "100")))


class BenchUser(HttpUser):
    """
    Simulasi user yang mengakses tiga tipe endpoint HttpArena secara terisolasi atau gabungan:
    - JSON Processing (/)
    - Static Files (/static/dummy.txt)
    - Async DB (/db)
    """
    if LOAD_MODE == "open_loop":
        # Open-loop constant arrival rate: total RPS ≈ PLANNED_USERS * (TARGET_RPS / PLANNED_USERS)
        wait_time = constant_throughput(TARGET_RPS / float(PLANNED_USERS))
    else:
        wait_time = between(0.1, 1.0)

    @task(3 if WORKLOAD in ["json", "all"] else 0)
    def json_endpoint(self):
        """JSON Processing — workload API modern."""
        if WORKLOAD not in ["json", "all"]:
            return
        with self.client.get("/", name="JSON-Processing", catch_response=True) as resp:
            if resp.status_code == 200:
                resp.success()
            else:
                resp.failure(f"HTTP {resp.status_code}")

    @task(2 if WORKLOAD in ["static", "all"] else 0)
    def static_endpoint(self):
        """Static Files — throughput murni."""
        if WORKLOAD not in ["static", "all"]:
            return
        with self.client.get("/static/dummy.txt", name="Static-Files", catch_response=True) as resp:
            if resp.status_code == 200:
                resp.success()
            else:
                resp.failure(f"HTTP {resp.status_code}")

    @task(2 if WORKLOAD in ["db", "all"] else 0)
    def db_endpoint(self):
        """Async DB — operasi database asinkron."""
        if WORKLOAD not in ["db", "all"]:
            return
        with self.client.get("/db", name="Async-DB", catch_response=True) as resp:
            if resp.status_code == 200:
                resp.success()
            else:
                resp.failure(f"HTTP {resp.status_code}")
