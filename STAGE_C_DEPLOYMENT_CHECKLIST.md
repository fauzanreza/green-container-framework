# Stage C — Scenario 2 (2 vCPU / 2 GB RAM) & Multi-Platform Deployment Checklist

## 1. Konfigurasi RCBD Scenario 2 (`2 vCPU / 2 GB RAM`, `>= 12` Blok)
- **Script Runner:** `scripts/run_stage_c_experiment.sh`
- **Target Envelope:** `--cpus="2.0" --memory="2g" --memory-swap="2g"` (diterapkan otomatis via `SCENARIO_PROFILE=scenario2_2vcpu_2gb`).
- **Jumlah Blok:** `BLOCKS=12` (meningkatkan daya uji Wilcoxon exact hingga $p_{\min} = 2 / 2^{12} \approx 0.00049$ sehingga koreksi Holm-Bonferroni untuk 5 perbandingan tetap signifikan pada $\alpha = 0.05$).
- **Load Generator Mode:** `LOAD_MODE=open_loop` (`TARGET_RPS=200` atau disesuaikan kapasitas host) menggunakan Locust `constant_throughput()` agar RPS seragam lintas mode dan `E_req (mJ/req)` bebas confounding throughput ($r = 0.98$).
- **Multi-Workload HttpArena:** `WORKLOAD_TYPE=all` (JSON Processing `/` + Static Files `/static/dummy.txt` + Async DB `/db`) dengan fase *Sharp Burst* (`spawn_rate = 120/s`).
- **Sweep `static_cap`:** `STATIC_CAP_SWEEP="50 60 80"` (membandingkan cap 50%, 60%, dan 80% terhadap `full_hecf`, `reactive_only`, dan `default_docker`).

### Cara Menjalankan Stage C
```bash
# 1. Validasi accept-queue listen(2) saat container di-MICRO_FREEZE
python3 scripts/test_accept_queue_freeze.py \
  --url http://127.0.0.1:8000/ \
  --freeze-path /sys/fs/cgroup/system.slice/docker-$(docker inspect -f '{{.Id}}' bench-json).scope/cgroup.freeze \
  --freeze-ms 800 --concurrency 64

# 2. Jalankan Stage C penuh di tmux (12 blok, open-loop fixed RPS, static_cap 50/60/80%)
BLOCKS=12 LOAD_MODE=open_loop TARGET_RPS=200 WORKLOAD_TYPE=all STATIC_CAP_SWEEP="50 60 80" \
  bash ./scripts/run_stage_c_experiment.sh
```

---

## 2. Checklist Deployment Validasi — VPS Modern (Ubuntu 22.04/24.04 / Rocky 9)
- [ ] **Kernel & cgroups v2:** `stat -fc %T /sys/fs/cgroup` menghasilkan `cgroup2fs` (kernel $\ge 5.10$).
- [ ] **Docker systemd driver:** `docker info | grep -E "Cgroup Driver|Cgroup Version"` menampilkan `systemd` dan `2`.
- [ ] **Least-Privilege HECF (CIS Docker v1.8.0):** Pastikan `privileged: true` **tidak dipakai**; gunakan `cap_drop: [ALL]`, `cap_add: [DAC_OVERRIDE, SYS_RESOURCE, SYS_PTRACE]`, dan `security_opt: [no-new-privileges:true]`.
- [ ] **Kernel TCP Backlog & Conntrack:**
  ```bash
  sudo sysctl -w net.core.somaxconn=4096
  sudo sysctl -w net.netfilter.nf_conntrack_max=262144
  ```
- [ ] **Sensor Energi:** Cek `/sys/class/powercap/intel-rapl:0/energy_uj` (bare-metal/dedicated) atau verifikasi fallback Software Additive Model + DRAM jika hypervisor VPS memblokir MSR RAPL.
- [ ] **Dashboard Security (OWASP):**
  - [ ] Port `8092` terikat pada `127.0.0.1:8092:8092` di belakang reverse proxy TLS (Nginx/Caddy/Cloudflare Tunnel) atau VPN (WireGuard/Tailscale).
  - [ ] Ganti `HECF_ADMIN_PASSWORD`, `HECF_ADMIN_TOTP_SECRET`, dan `HECF_AUTH_SECRET_KEY` di environment sebelum deployment.
  - [ ] Verifikasi `dashboard_audit.log` mencatat setiap mutasi whitelist/mode.

---

## 3. Checklist Deployment Validasi — Raspberry Pi (ARM64, Pi 4 / Pi 5)
- [ ] **Aktifkan cgroup memory controller di kernel cmdline** (`/boot/firmware/cmdline.txt` atau `/boot/cmdline.txt`):
  Tambahkan `cgroup_enable=cpuset cgroup_enable=memory cgroup_memory=1 systemd.unified_cgroup_hierarchy=1` lalu reboot.
- [ ] **Verifikasi cgroup v2 controllers:** `cat /sys/fs/cgroup/cgroup.controllers` memuat `cpuset cpu io memory pids`.
- [ ] **Pengukuran Daya ARM64:** Raspberry Pi tidak memiliki Intel RAPL; gunakan **Software Additive Model** di `energy.py` terkalibrasi dengan *smart plug* / USB-C INA219 power meter eksternal (sesuaikan `HECF_P_IDLE_WATTS=2.7` dan `HECF_P_MAX_WATTS=7.5` untuk Pi 4, atau `3.0` / `12.0` untuk Pi 5).
- [ ] **zRAM Swap (opsional):** Aktifkan `zram` agar `shaper.py` otomatis mengatur `memory.swap.max` ke compressed swap tanpa merusak SD card.
- [ ] **Build Image Multi-Arch:** `docker compose build` di Pi secara native (Python `3.10-slim` mendukung `linux/arm64`).
