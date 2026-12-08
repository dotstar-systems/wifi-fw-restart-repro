#!/bin/bash
# SPDX-License-Identifier: MIT
# Bring up an AP (root netns) and a station (netns $NS) on two
# mac80211_hwsim radios whose frames go through medium.py.
# Everything created is recorded in <outdir>/state so teardown.sh
# undoes only that.
# Usage: sudo [NOHT=1] ./setup.sh <outdir>
set -euo pipefail
D=$(cd "$(dirname "$0")" && pwd)
OUT=${1:?usage: setup.sh <outdir>}
NS=fwrr-sta
mkdir -p "$OUT"
: >"$OUT/state"
rec() { echo "$1" >>"$OUT/state"; }

if lsmod | grep -q '^mac80211_hwsim '; then
	echo "mac80211_hwsim is already loaded; unload it first (modprobe -r mac80211_hwsim)" >&2
	exit 1
fi
if ip netns list | grep -qw "$NS"; then
	echo "network namespace $NS already exists; delete it first (ip netns del $NS)" >&2
	exit 1
fi
if [ ! -d /sys/kernel/debug/ieee80211 ]; then
	echo "debugfs not mounted at /sys/kernel/debug" >&2
	exit 1
fi

modprobe mac80211_hwsim radios=2
rec HWSIM=1
for _ in $(seq 20); do
	PHYS=()
	for p in /sys/class/ieee80211/*; do
		readlink -f "$p/device" | grep -q mac80211_hwsim && PHYS+=("$(basename "$p")")
	done
	[ ${#PHYS[@]} -eq 2 ] && break
	sleep 0.1
done
[ ${#PHYS[@]} -eq 2 ] || { echo "expected 2 hwsim phys, got ${PHYS[*]}" >&2; exit 1; }
AP_PHY=${PHYS[0]}; STA_PHY=${PHYS[1]}
AP_IF=$(ls "/sys/class/ieee80211/$AP_PHY/device/net/" | head -1)
STA_IF=$(ls "/sys/class/ieee80211/$STA_PHY/device/net/" | head -1)
AP_MAC=$(cat "/sys/class/ieee80211/$AP_PHY/macaddress")
STA_MAC=$(cat "/sys/class/ieee80211/$STA_PHY/macaddress")
cat >"$OUT/env" <<C
NS=$NS
AP_PHY=$AP_PHY
STA_PHY=$STA_PHY
AP_IF=$AP_IF
STA_IF=$STA_IF
AP_MAC=$AP_MAC
STA_MAC=$STA_MAC
C

# keep NetworkManager's wpa_supplicant off the test radios
if command -v nmcli >/dev/null; then
	nmcli device set "$AP_IF" managed no 2>/dev/null || true
	nmcli device set "$STA_IF" managed no 2>/dev/null || true
fi

python3 -I "$D/medium.py" --sta "$STA_MAC" --ap "$AP_MAC" \
	--log "$OUT/frames.csv" >"$OUT/medium.log" 2>&1 &
rec "MEDIUM=$!"
for _ in $(seq 20); do
	grep -q "medium up" "$OUT/medium.log" && break
	sleep 0.1
done
grep -q "medium up" "$OUT/medium.log" || { cat "$OUT/medium.log" >&2; exit 1; }

ip netns add "$NS"
rec NETNS=1
iw phy "$STA_PHY" set netns name "$NS"

cat >"$OUT/hostapd.conf" <<C
interface=$AP_IF
driver=nl80211
ssid=fwrr
hw_mode=g
channel=1
ieee80211n=1
wmm_enabled=1
wpa=2
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
wpa_passphrase=fwrr-demo-only
ctrl_interface=$OUT/hostapd-ctrl
C
cat >"$OUT/wpas.conf" <<C
ctrl_interface=$OUT/wpas-ctrl
network={
	ssid="fwrr"
	psk="fwrr-demo-only"
	key_mgmt=WPA-PSK
	pairwise=CCMP
${NOHT:+	disable_ht=1}
}
C

# NetworkManager can still hold the AP interface for a moment after it
# is marked unmanaged ("Match already configured"); retry until enabled.
ok=
for _ in 1 2 3 4 5; do
	rm -f "$OUT/hostapd.pid"
	hostapd -B -t -f "$OUT/hostapd.log" -P "$OUT/hostapd.pid" "$OUT/hostapd.conf" || true
	for _ in $(seq 30); do
		grep -q "AP-ENABLED" "$OUT/hostapd.log" 2>/dev/null && { ok=1; break; }
		[ -f "$OUT/hostapd.pid" ] && kill -0 "$(cat "$OUT/hostapd.pid")" 2>/dev/null || break
		sleep 0.1
	done
	[ -n "$ok" ] && break
	[ -f "$OUT/hostapd.pid" ] && kill "$(cat "$OUT/hostapd.pid")" 2>/dev/null || true
	sleep 1
done
[ -n "$ok" ] || { echo "hostapd did not start, see $OUT/hostapd.log" >&2; exit 1; }
rec "HOSTAPD=$(cat "$OUT/hostapd.pid")"
ip addr add 10.77.0.1/24 dev "$AP_IF"
rec "APADDR=$AP_IF"

ip netns exec "$NS" ip link set lo up
ip netns exec "$NS" wpa_supplicant -B -t -i "$STA_IF" -c "$OUT/wpas.conf" \
	-f "$OUT/wpas.log" -P "$OUT/wpas.pid"
rec "WPAS=$(cat "$OUT/wpas.pid")"
ip netns exec "$NS" ip addr add 10.77.0.2/24 dev "$STA_IF"

for _ in $(seq 50); do
	ip netns exec "$NS" iw dev "$STA_IF" link | grep -q Connected && break
	sleep 0.2
done
ip netns exec "$NS" iw dev "$STA_IF" link | grep -q Connected || { echo "station did not connect" >&2; exit 1; }
echo "up: AP $AP_IF ($AP_MAC), STA $NS/$STA_IF ($STA_MAC)"
