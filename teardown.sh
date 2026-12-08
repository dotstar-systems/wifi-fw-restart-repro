#!/bin/bash
# SPDX-License-Identifier: MIT
# Undo what setup.sh recorded in <outdir>/state, and nothing else.
# Usage: sudo ./teardown.sh <outdir>
OUT=${1:?usage: teardown.sh <outdir>}
[ -f "$OUT/state" ] || exit 0
# shellcheck disable=SC1091
. "$OUT/state"
[ -n "${WPAS:-}" ] && kill "$WPAS" 2>/dev/null
[ -n "${HOSTAPD:-}" ] && kill "$HOSTAPD" 2>/dev/null
[ -n "${MEDIUM:-}" ] && kill "$MEDIUM" 2>/dev/null
# a hostapd that never enabled may still be around under this config
pkill -f "hostapd .*$OUT/hostapd.conf" 2>/dev/null
[ -n "${NETNS:-}" ] && ip netns del fwrr-sta 2>/dev/null
sleep 0.3
[ -n "${HWSIM:-}" ] && modprobe -r mac80211_hwsim 2>/dev/null
rm -f "$OUT/state"
true
