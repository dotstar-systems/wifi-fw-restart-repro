#!/bin/bash
# One experiment: UDP uplink STA->AP at RATE pps for SECS seconds; when
# the station's TID 0 sequence number reaches AT, the medium emulates a
# firmware restart (MODE = reset_sn | reset_pn | reset_both). With
# DISCONNECT=<s>, the station disconnects that many seconds after the
# reset, which is what hw_restart_disconnect makes ath10k do.
# Usage: sudo NAME=x MODE=reset_sn AT=1500 [RATE=500] [SECS=12]
#        [DISCONNECT=0.5] [NOHT=1] ./scenario.sh <outroot>
set -e
D=$(cd "$(dirname "$0")" && pwd)
ROOT=$1; OUT=$ROOT/$NAME
RATE=${RATE:-500}; SECS=${SECS:-12}
rm -rf "$OUT"; mkdir -p "$OUT"
NOHT=$NOHT "$D/setup.sh" "$OUT" >"$OUT/setup.out"
. "$OUT/env"
DBG=/sys/kernel/debug/ieee80211
trap '"$D/teardown.sh" "$OUT"; chmod -R a+rX "$OUT"' EXIT
if [ "$TRAFFIC" = tcp ]; then
	# TCP uplink, rate-limited so the SN advances slowly enough to aim
	timeout $((SECS + 5)) iperf -s -p 5001 -i 1 >"$OUT/iperf_server.txt" 2>&1 &
	RXP=$!
	sleep 0.3
	ip netns exec sta iperf -c 10.77.0.1 -p 5001 -t "$SECS" -i 1 -b "${TCP_RATE:-1M}" \
		>"$OUT/iperf_client.txt" 2>&1 &
	TXP=$!
else
python3 -I "$D/udp_rx.py" 9999 "$OUT/rx.csv" $((SECS + 3)) &
RXP=$!
sleep 0.3
ip netns exec sta python3 -I "$D/udp_tx.py" 10.77.0.1 9999 "$RATE" "$SECS" 2>"$OUT/tx.count" &
TXP=$!
fi
while :; do
	sn=$(python3 -I "$D/ctl.py" status | python3 -c 'import json,sys;print(json.load(sys.stdin)["last_sn"].get("0",0))')
	[ "$sn" -ge "$AT" ] && break
	sleep 0.002
done
python3 -I "$D/ctl.py" "$MODE" >"$OUT/reset.json"
date +%s.%N >"$OUT/reset.t"
sleep 1
ip netns exec sta iw dev "$STA_IF" link >"$OUT/link_after_reset.txt"
cat $DBG/$AP_PHY/netdev:$AP_IF/stations/$STA_MAC/agg_status >"$OUT/ap_agg_after_reset.txt" 2>/dev/null || true
if [ -n "$DISCONNECT" ]; then
	sleep "$(python3 -c "print(max(0, $DISCONNECT - 1))")"
	date +%s.%N >"$OUT/disconnect.t"
	ip netns exec sta wpa_cli -p "$OUT/wpas-ctrl" -i "$STA_IF" reassociate >/dev/null
fi
wait $TXP || true
for k in $DBG/$AP_PHY/keys/*; do
	echo "$(basename $k) $(cat $k/cipher 2>/dev/null) replays=$(cat $k/replays 2>/dev/null)"
done >"$OUT/ap_keys.txt"
python3 -I "$D/ctl.py" status >"$OUT/final.json"
wait $RXP || true
"$D/teardown.sh" "$OUT"
chmod -R a+rX "$OUT"
echo "done $NAME"
