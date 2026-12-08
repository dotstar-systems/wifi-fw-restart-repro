#!/bin/bash
# SPDX-License-Identifier: MIT
# One experiment. Traffic flows station -> AP; right after the station
# sends sequence number AT on TID 0, the medium emulates a firmware
# restart that loses MODE (sn | pn | both).
#
#   TRAFFIC=udp   RATE datagrams/s for SECS seconds (default)
#   TRAFFIC=tcp   one iperf TCP upload at TCP_RATE for SECS seconds
#   ADDBA_TOKEN=n inject an ADDBA Request with dialog token n,
#                 ADDBA_DELAY s after the restart (what a restarted
#                 firmware that renegotiates block-ack would send)
#   DISCONNECT=s  make the station reassociate s seconds after the
#                 restart (what hw_restart_disconnect causes)
#   NOHT=1        no HT, so no block-ack session
#
# Results go to <outroot>/<NAME>/.
# Usage: sudo NAME=A MODE=sn AT=1500 ./scenario.sh <outroot>
set -euo pipefail
D=$(cd "$(dirname "$0")" && pwd)
ROOT=${1:?usage: NAME=x MODE=sn|pn|both AT=n scenario.sh <outroot>}
NAME=${NAME:?NAME is required}
MODE=${MODE:?MODE is required: sn, pn or both}
AT=${AT:?AT is required: 1..4095}
TRAFFIC=${TRAFFIC:-udp}; RATE=${RATE:-500}; SECS=${SECS:-12}
case "$NAME" in *[!A-Za-z0-9_.-]* | . | ..) echo "bad NAME" >&2; exit 1 ;; esac
case "$MODE" in sn | pn | both) ;; *) echo "bad MODE" >&2; exit 1 ;; esac
case "$AT" in '' | *[!0-9]*) echo "bad AT" >&2; exit 1 ;; esac
[ "$AT" -ge 1 ] && [ "$AT" -le 4095 ] || { echo "AT must be 1..4095" >&2; exit 1; }
[ -d "$ROOT" ] || { echo "$ROOT is not a directory" >&2; exit 1; }
ROOT=$(cd "$ROOT" && pwd)
[ "$ROOT" != / ] || { echo "refusing to use / as outroot" >&2; exit 1; }
OUT=$ROOT/$NAME
if [ -e "$OUT" ]; then
	[ -f "$OUT/.fwrr-run" ] || { echo "$OUT exists and is not a previous run" >&2; exit 1; }
	rm -rf -- "$OUT"
fi
mkdir "$OUT"; touch "$OUT/.fwrr-run"

trap '"$D/teardown.sh" "$OUT"; chmod -R a+rX "$OUT"' EXIT
NOHT=${NOHT:-} "$D/setup.sh" "$OUT" >"$OUT/setup.out" 2>&1 || { cat "$OUT/setup.out" >&2; exit 1; }
# shellcheck disable=SC1091
. "$OUT/env"
DBG=/sys/kernel/debug/ieee80211
ctl() { python3 -I "$D/ctl.py" "$@"; }
# print the reset time from a status reply, or nothing if not fired yet
reset_time() { python3 -I -c 'import json,sys; a=json.load(sys.stdin)["armed"]; print(a["t"] if a else "")'; }
env | grep -E '^(NAME|MODE|AT|TRAFFIC|RATE|SECS|TCP_RATE|ADDBA_TOKEN|ADDBA_DELAY|DISCONNECT|NOHT)=' >"$OUT/params"

ctl "arm $MODE 0 $AT" >/dev/null
if [ "$TRAFFIC" = tcp ]; then
	timeout $((SECS + 10)) iperf -s -p 5001 -i 1 >"$OUT/iperf_server.txt" 2>&1 &
	RXP=$!
	sleep 0.3
	ip netns exec "$NS" iperf -c 10.77.0.1 -p 5001 -t "$SECS" -i 1 -b "${TCP_RATE:-1M}" \
		>"$OUT/iperf_client.txt" 2>&1 &
	TXP=$!
else
	python3 -I "$D/udp_rx.py" 9999 "$OUT/rx.csv" $((SECS + 3)) &
	RXP=$!
	sleep 0.3
	ip netns exec "$NS" python3 -I "$D/udp_tx.py" 10.77.0.1 9999 "$RATE" "$SECS" \
		2>"$OUT/tx.count" &
	TXP=$!
fi

# wait for the medium to fire the reset
deadline=$(( $(date +%s) + SECS ))
while :; do
	ctl status >"$OUT/reset.json"
	T_RESET=$(reset_time <"$OUT/reset.json")
	[ -n "$T_RESET" ] && break
	if [ "$(date +%s)" -ge "$deadline" ]; then
		echo "SN $AT never reached on TID 0 within ${SECS}s" >&2
		exit 1
	fi
	sleep 0.05
done

if [ -n "${ADDBA_TOKEN:-}" ]; then
	sleep "${ADDBA_DELAY:-0.2}"
	ctl "addba $ADDBA_TOKEN" >"$OUT/addba.json"
fi
sleep 0.5
ip netns exec "$NS" iw dev "$STA_IF" link >"$OUT/link_after_reset.txt"
cat "$DBG/$AP_PHY/netdev:$AP_IF/stations/$STA_MAC/agg_status" >"$OUT/ap_agg_after_reset.txt" 2>/dev/null || true
if [ -n "${DISCONNECT:-}" ]; then
	python3 -I -c "import time,sys; t=float(sys.argv[1])+float(sys.argv[2]); time.sleep(max(0, t-time.time()))" "$T_RESET" "$DISCONNECT"
	date +%s.%N >"$OUT/disconnect.t"
	ip netns exec "$NS" wpa_cli -p "$OUT/wpas-ctrl" -i "$STA_IF" reassociate >/dev/null
fi
wait $TXP || true
for k in "$DBG/$AP_PHY/keys/"*; do
	echo "$(basename "$k") $(cat "$k/cipher" 2>/dev/null) replays=$(cat "$k/replays" 2>/dev/null)"
done >"$OUT/ap_keys.txt"
ctl status >"$OUT/final.json"
wait $RXP || true
echo "done $NAME"
