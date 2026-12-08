#!/bin/bash
# Repeat the SN-reset run at a range of sequence numbers and write
# <outroot>/summary.csv (sn_at_reset,datagrams_lost).
# Usage: sudo ./sweep.sh <outroot>
D=$(cd "$(dirname "$0")" && pwd)
R=$1; mkdir -p "$R"
for at in 256 512 768 1024 1280 1536 1792 1984 2112 2304 2560 3072 3584 3840; do
	NAME=sn_$at MODE=reset_sn AT=$at SECS=13 "$D/scenario.sh" "$R" >/dev/null 2>&1
done
echo "sn_at_reset,datagrams_lost" >"$R/summary.csv"
for d in "$R"/sn_*; do
	python3 -I - "$d" <<'P'
import json, sys
d = sys.argv[1]
rs = json.load(open(d + "/reset.json"))
sent = int(open(d + "/tx.count").read().split()[0])
got = sum(1 for _ in open(d + "/rx.csv")) - 1
print(f"{rs['sn_at_reset']['0']},{sent - got}")
P
done | sort -n >>"$R/summary.csv"
cat "$R/summary.csv"
