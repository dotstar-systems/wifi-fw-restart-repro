#!/bin/bash
# SPDX-License-Identifier: MIT
# Every run in the blog post, then the sweep. Results in <outroot>.
# Usage: sudo ./run_all.sh <outroot>
set -euo pipefail
D=$(cd "$(dirname "$0")" && pwd)
R=${1:?usage: run_all.sh <outroot>}
mkdir -p "$R"
run() { env "$@" "$D/scenario.sh" "$R"; }
run NAME=A_sn_ba        MODE=sn   AT=1500
run NAME=B_sn_ba_high   MODE=sn   AT=3000
run NAME=C_sn_noba      MODE=sn   AT=1500 NOHT=1
run NAME=D_pn           MODE=pn   AT=1500
run NAME=E_both_reconn  MODE=both AT=1500 DISCONNECT=1
run NAME=F_tcp_sn       MODE=sn   AT=1500 TRAFFIC=tcp SECS=60
run NAME=G_sn_addba_old MODE=sn   AT=1500 ADDBA_TOKEN=1
run NAME=H_sn_addba_new MODE=sn   AT=1500 ADDBA_TOKEN=2
run NAME=I_pn_addba_new MODE=pn   AT=1500 ADDBA_TOKEN=2
python3 -I "$D/analyze.py" --csv "$R"/[A-I]_* >"$R/scenarios.csv"
"$D/sweep.sh" "$R/sweep"
