#!/bin/bash
OUT=${1:-/tmp/seqreset}
for f in hostapd wpas medium; do [ -f "$OUT/$f.pid" ] && kill "$(cat "$OUT/$f.pid")" 2>/dev/null; done
pkill -f "hostapd .*$(dirname "$OUT")/.*/hostapd.conf" 2>/dev/null
pkill -f "wpa_supplicant .*$(dirname "$OUT")/.*/wpas.conf" 2>/dev/null
pkill -f "medium.py --sta" 2>/dev/null
ip netns del sta 2>/dev/null
sleep 0.3
modprobe -r mac80211_hwsim 2>/dev/null
true
