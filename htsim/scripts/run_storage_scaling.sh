#!/bin/bash
#
# Storage-server sweep for the GPU warm-up testbed (--expt=5).
#
# Question: is storage a fixed pool of bandwidth that becomes a bottleneck
# when many nodes boot at once, while peer transfer is not?
#
# Same settings as the worst-case comparison in experiments/ (spread
# placement, cross-rack only, 50 MB model, 10 Gbps storage read, 15 -> 45 Gbps
# surge, 6 warm nodes). Only the number of storage servers changes.
# k_peers never reads from storage here, so it runs once per seed.
#
# Usage (from the htsim directory):
#   ./scripts/run_storage_scaling.sh
#   python3 scripts/plot_storage_scaling.py
#
# Output: ../experiments/logs/a6_*.log
#         ../experiments/csv/storage_scaling_runs.csv   one row per run
#
set -u

HTSIM=./htsim
EXP=${EXP:-../experiments}
SEEDS=${SEEDS:-"1 2 3 4 5"}
NODES=${NODES:-"1 2 4 8"}
JOBS=${JOBS:-5}

BASE="--expt=5 --placement=spread --cross_rack_only=1 --statesize=50 \
--chunk_size=1000000 --transfer_path=csig"

mkdir -p "$EXP/logs" "$EXP/csv"
export HTSIM EXP BASE

run_one() {
    local tag="$1"; shift
    local log="$EXP/logs/$tag.log"
    if [ -s "$log" ] && grep -q '^WarmStats' "$log" && [ "${FORCE:-0}" != "1" ]; then
        echo "  [skip] $tag"
        return 0
    fi
    # stderr holds the argument echo and banner; keep it at the top of the
    # log, like the other logs in experiments/.
    $HTSIM $BASE "$@" > "$log.out" 2> "$log.err"
    local rc=$?
    cat "$log.err" "$log.out" > "$log"; rm -f "$log.out" "$log.err"
    rm -f data/htsim-log-$tag.trace data/htsim-log-$tag.id
    if [ $rc -ne 0 ]; then echo "  [FAIL] $tag (exit $rc)"; else echo "  [done] $tag"; fi
}
export -f run_one

jobs=""
for seed in $SEEDS; do
    for n in $NODES; do
        jobs+="a6_sto_n${n}_s${seed} --warmup=storage --storage_read=10 --storage_nodes=$n --rngseed=$seed --logfile=data/htsim-log-a6_sto_n${n}_s${seed}"$'\n'
    done
    jobs+="a6_k16_s${seed} --warmup=peer --transfer_mode=k_peers --transfer_k=16 --rngseed=$seed --logfile=data/htsim-log-a6_k16_s${seed}"$'\n'
done
printf "%s" "$jobs" | xargs -P "$JOBS" -L 1 bash -c 'run_one "$@"' _

# One row per run. Columns from gpu_warmup_analyze.py --row, plus the peak
# p99 user latency, which --row does not print.
OUT="$EXP/csv/storage_scaling_runs.csv"
echo "scheme,storage_nodes,seed,base_p99_us,peak_p99_us,degradation_ms,boot_p50_ms,boot_p99_ms,boot_max_ms,done,stuck,storage_mb,local_peer_mb,remote_peer_mb,last_ready_ms,peak_fleet,node_seconds" > "$OUT"
for seed in $SEEDS; do
    for n in $NODES k16; do
        if [ "$n" = "k16" ]; then tag="a6_k16_s${seed}"; scheme="k_peers"; nodes=""
        else tag="a6_sto_n${n}_s${seed}"; scheme="storage"; nodes="$n"; fi
        log="$EXP/logs/$tag.log"
        row=$(python3 -I scripts/gpu_warmup_analyze.py "$log" --row x --seed "$seed") || continue
        peak=$(python3 -I scripts/gpu_warmup_analyze.py "$log" | awk '/^p99_fct_peak_us/ {print $2}')
        echo "$row" | awk -F, -v s="$scheme" -v n="$nodes" -v p="$peak" \
            '{printf "%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s\n", s,n,$2,$3,p,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15}' >> "$OUT"
    done
done
echo "wrote $OUT ($(($(wc -l < "$OUT") - 1)) runs)"
