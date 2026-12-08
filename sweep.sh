#!/bin/bash
# SPDX-License-Identifier: MIT
# Repeat the SN-reset run across the SN space and write
# <outroot>/summary.csv (sn_at_reset,datagrams_lost).
# Usage: sudo ./sweep.sh <outroot>
set -euo pipefail
D=$(cd "$(dirname "$0")" && pwd)
R=${1:?usage: sweep.sh <outroot>}
mkdir -p "$R"
for at in 256 512 768 1024 1280 1536 1792 2000 2047 2048 2100 2304 2560 3072 3584 3840 4095; do
	NAME=sn_$at MODE=sn AT=$at SECS=14 "$D/scenario.sh" "$R" >/dev/null
done
python3 -I "$D/analyze.py" --csv "$R"/sn_* |
	python3 -I -c '
import csv, sys
rows = sorted(csv.DictReader(sys.stdin), key=lambda r: int(r["sn_at_reset"]))
print("sn_at_reset,datagrams_lost")
for r in rows:
    print(r["sn_at_reset"] + "," + r["lost"])' >"$R/summary.csv"
cat "$R/summary.csv"
