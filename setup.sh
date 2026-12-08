#!/bin/bash
# Bring up an AP (root netns) and a station (netns "sta") on two
# mac80211_hwsim radios whose frames go through medium.py.
# Usage: sudo ./setup.sh <outdir>
set -e
D=$(cd "$(dirname "$0")" && pwd)
OUT=${1:-/tmp/seqreset}
mkdir -p "$OUT"
"$D/teardown.sh" >/dev/null 2>&1 || true

modprobe mac80211_hwsim radios=2
sleep 0.5
PHYS=()
for p in /sys/class/ieee80211/*; do
	readlink -f "$p/device" | grep -q mac80211_hwsim && PHYS+=("$(basename "$p")")
done
[ ${#PHYS[@]} -eq 2 ] || { echo "expected 2 hwsim phys, got ${PHYS[*]}"; exit 1; }
AP_PHY=${PHYS[0]}; STA_PHY=${PHYS[1]}
AP_IF=$(ls /sys/class/ieee80211/$AP_PHY/device/net/ | head -1)
STA_IF=$(ls /sys/class/ieee80211/$STA_PHY/device/net/ | head -1)
AP_MAC=$(cat /sys/class/ieee80211/$AP_PHY/macaddress)
STA_MAC=$(cat /sys/class/ieee80211/$STA_PHY/macaddress)
# keep NetworkManager's wpa_supplicant off the test radios
if command -v nmcli >/dev/null; then
	nmcli device set "$AP_IF" managed no 2>/dev/null || true
	nmcli device set "$STA_IF" managed no 2>/dev/null || true
	sleep 1
fi

python3 -I "$D/medium.py" --sta "$STA_MAC" --radios "$AP_MAC" "$STA_MAC" \
	--log "$OUT/frames.csv" >"$OUT/medium.log" 2>&1 &
echo $! >"$OUT/medium.pid"
sleep 0.5

ip netns add sta
iw phy "$STA_PHY" set netns name sta

cat >"$OUT/hostapd.conf" <<C
interface=$AP_IF
driver=nl80211
ssid=seqreset
hw_mode=g
channel=1
ieee80211n=1
wmm_enabled=1
wpa=2
wpa_key_mgmt=WPA-PSK
rsn_pairwise=CCMP
wpa_passphrase=seqreset-demo
ctrl_interface=$OUT/hostapd-ctrl
C
cat >"$OUT/wpas.conf" <<C
ctrl_interface=$OUT/wpas-ctrl
network={
	ssid="seqreset"
	psk="seqreset-demo"
	key_mgmt=WPA-PSK
	pairwise=CCMP
${NOHT:+	disable_ht=1}
}
C
command -v nmcli >/dev/null && nmcli device set "$AP_IF" managed no 2>/dev/null || true
hostapd -B -t -f "$OUT/hostapd.log" -P "$OUT/hostapd.pid" "$OUT/hostapd.conf"
command -v nmcli >/dev/null && nmcli device set "$AP_IF" managed no 2>/dev/null || true
ip addr add 10.77.0.1/24 dev "$AP_IF"
ip netns exec sta ip link set lo up
ip netns exec sta wpa_supplicant -B -t -i "$STA_IF" -c "$OUT/wpas.conf" \
	-f "$OUT/wpas.log" -P "$OUT/wpas.pid"
ip netns exec sta ip addr add 10.77.0.2/24 dev "$STA_IF"

for i in $(seq 50); do
	ip netns exec sta iw dev "$STA_IF" link | grep -q "Connected" && break
	sleep 0.2
done
ip netns exec sta iw dev "$STA_IF" link | grep -q Connected || { echo "not connected"; exit 1; }
cat >"$OUT/env" <<C
AP_PHY=$AP_PHY
STA_PHY=$STA_PHY
AP_IF=$AP_IF
STA_IF=$STA_IF
AP_MAC=$AP_MAC
STA_MAC=$STA_MAC
OUT=$OUT
C
echo "up: AP $AP_IF($AP_MAC) STA sta/$STA_IF($STA_MAC)"
