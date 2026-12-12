# CS-740 Project: Congestion-Aware P2P GPU Model Warmup (`htsim`)

Packet-level datacenter simulation evaluating peer-to-peer GPU model weight warmup (`storage`, `single`, `k_peers`, and `relay`) with in-band **CSIG (Congestion Signaling)** core path selection and intra-rack **NVLink** locality.

## Repository Layout

- `htsim/` — Simulator source (`clang++`), testbeds, and analysis scripts:
  - `csig-queue.h` / `csig-queue.cpp` — `CsigQueue` (child class of `DreQueue`) tracking windowed available bandwidth and stamping departing packets.
  - `warmup-policy.h` — `CsigPeerPolicy` for CSIG-weighted round-robin (WRR) core selection and peer/NVLink routing.
  - `weight-transfer-pool.h` / `weight-transfer-pool.cpp` — Chunked weight-transfer orchestration (`single`, `k_peers`, `relay`).
  - `test_gpu_warmup_testbed.cpp` — **Experiment 5** (`--expt=5`), GPU autoscaling + weight-transfer testbed.
  - `test_autoscale_testbed.cpp` — **Experiment 4** (`--expt=4`), elastic autoscaling testbed with fixed `--bootdelay`.
  - `scripts/gpu_warmup_analyze.py` & `scripts/autoscale_analyze.py` — Post-processing scripts for FCT percentiles, degradation windows, and time-series CSVs.
- `experiments/` — Saved simulation logs (`logs/`), summary/time-series CSVs (`csv/`), and figures (`figs/`).
- `tables/` — Exported summary `.csv` and `.jpg` tables.

---

## Building the Simulator

```bash
cd htsim
make
```

This compiles all `*.cpp` files with `clang++` and produces the `./htsim` executable.

---

## Running the Main Scenarios

All commands below assume your working directory is `htsim/`.

### 1. Worst-Case Scheme Comparison (Spread Placement, Cross-Rack Only)

Disables intra-rack NVLink (`--cross_rack_only=1`) and spreads nodes across racks (`--placement=spread`), with storage read bandwidth matched to compute NICs (`--storage_read=10` Gbps):

```bash
BASE="--expt=5 --placement=spread --cross_rack_only=1 --statesize=50 --chunk_size=1000000 --transfer_path=csig"

# Storage baseline (10 Gbps)
./htsim $BASE --warmup=storage --storage_read=10 > storage_spread.log 2>&1

# Single-donor peer transfer
./htsim $BASE --warmup=peer --transfer_mode=single > single_spread.log 2>&1

# k-peers parallel transfer (k=16)
./htsim $BASE --warmup=peer --transfer_mode=k_peers --transfer_k=16 > k16_spread.log 2>&1

# Relay tree transfer (fanout=4)
./htsim $BASE --warmup=peer --transfer_mode=relay --transfer_fanout=4 > relay_spread.log 2>&1
```

### 2. `k`-Peers Donor Fan-In Sweep

Sweep `--transfer_k` under the worst-case spread configuration to find the topology saturation knee:

```bash
BASE="--expt=5 --placement=spread --cross_rack_only=1 --statesize=50 --chunk_size=1000000 --transfer_path=csig"

for k in 1 2 4 8 12 16 24 32; do
  ./htsim $BASE --warmup=peer --transfer_mode=k_peers --transfer_k=$k > k${k}_spread.log 2>&1
done
```

### 3. Packed Placement + Intra-Rack NVLink (`100 Gbps`)

Enables intra-rack `100 Gbps` NVLink (`--cross_rack_only=0`) with `--placement=packed`:

```bash
BASE_PK="--expt=5 --placement=packed --cross_rack_only=0 --statesize=50 --chunk_size=1000000 --transfer_path=csig"

./htsim $BASE_PK --warmup=storage --storage_read=10 > storage_packed.log 2>&1
./htsim $BASE_PK --warmup=peer --transfer_mode=single > single_packed.log 2>&1
./htsim $BASE_PK --warmup=peer --transfer_mode=k_peers --transfer_k=16 > k16_packed.log 2>&1
./htsim $BASE_PK --warmup=peer --transfer_mode=relay --transfer_fanout=4 > relay_packed.log 2>&1
```

### 4. Zero-Traffic Autoscaling Baseline (`--expt=4`)

Runs the matched 8-rack, 4-core topology in Experiment 4 with fixed `--bootdelay` (zero weight-transfer packets on the network) to isolate boot-lag effects from donor-egress queue contention:

```bash
BASE4="--expt=4 --leaves=8 --cores=4 --backends=8 --clients=8 --init_servers=6 --baseload=15.0 --peakload=45.0 --surgestart=0.10 --surgeend=0.25 --duration=0.40 --drain=0.10"

for bd in 6 10 20 40 53; do
  ./htsim $BASE4 --bootdelay=$bd > expt4_bd${bd}.log 2>&1
done
```

### 5. Additional Sensitivity & Ablation Scenarios

- **Faster storage (`40G` / `100G`):** add `--storage_read=40` or `--storage_read=100` to the `--warmup=storage` command.
- **Larger models (`100 MB` / `200 MB`):** change `--statesize=50` to `--statesize=100` or `--statesize=200`.
- **Cold-start donor scarcity:** add `--init_nodes=2` or `--init_nodes=4`.
- **2:1 oversubscribed fabric:** add `--cores=2` (reduces rack uplinks from `160 Gbps` to `80 Gbps`).
- **ECMP vs. CSIG routing:** change `--transfer_path=csig` to `--transfer_path=ecmp`.
- **Multi-seed runs:** pass `--rngseed=1` through `--rngseed=5`.

---

## Analyzing Simulation Output

Extract server boot statistics directly from any Experiment 5 log:

```bash
grep "WarmStats" k16_packed.log
```

Compute user request latency (`p50`/`p99` baseline and peak FCT, total degradation window) and export `2 ms` bucketed time-series CSVs (`<prefix>-latency.csv` and `<prefix>-fleet.csv`):

```bash
# For Experiment 5 logs
python3 scripts/gpu_warmup_analyze.py k16_packed.log --csv-prefix out_k16_packed

# For Experiment 4 logs
python3 scripts/autoscale_analyze.py expt4_bd6.log --csv-prefix out_expt4_bd6
```
