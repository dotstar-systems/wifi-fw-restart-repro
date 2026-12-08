# wifi-fw-restart-repro

Reproduce, without the hardware, what happens to a Wi-Fi station's
uplink when its firmware restarts and loses the 802.11 sequence number
or the CCMP packet number. Written for the Dotstar Systems post
[Connected, Zero Traffic: What Linus's One-Line ath10k Fix Is Actually Fixing](https://dotstarsystems.com/blog/ath10k-firmware-restart-sequence-number/),
about Linux commit
[`13781efe819f`](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/commit/?id=13781efe819f)
("ath10: set 'hw_restart_disconnect' for qca6174 hw3.2").

Both ends are `mac80211_hwsim` radios: hostapd (WPA2-PSK, CCMP, HT,
WMM) in the root network namespace, wpa_supplicant in namespace `sta`.
Every frame between them goes through `medium.py`, a minimal
wmediumd-style medium over the `MAC80211_HWSIM` generic netlink family
that can, on command, rewrite the station's data frames the way a
restarted firmware would:

| Command | Effect on the station's data frames |
|---|---|
| `reset_sn` | 802.11 sequence number restarts at 0, per TID |
| `reset_pn` | CCMP packet number restarts at 1 |
| `reset_both` | both |
| `clear` | stop rewriting (also automatic when the station sends Authentication or (Re)Association Request, i.e. reconnects) |

Why the rewrite is faithful:

- The SN is not covered by the CCMP MIC (the AAD masks it), so a
  rewritten SN is byte-for-byte what a restarted counter would send.
- A rewritten PN breaks the MIC, but `mac80211` checks for replay
  before the MIC (`net/mac80211/wpa.c`, `ccmp_decrypt()`), so a lowered
  PN is dropped as a replay exactly as a restarted counter would be.
  Once the emulated PN would climb past the old one, the medium passes
  the original PN instead, since a real counter would be accepted from
  that point.

## Requirements

Linux with `mac80211_hwsim`, root, `hostapd`, `wpa_supplicant`, `iw`,
`iperf` (2.x), Python 3 (standard library only). The scripts load and
unload `mac80211_hwsim` and create/delete network namespace `sta`. If
NetworkManager is running, the hwsim interfaces are set unmanaged.
Tested on a 7.0 kernel with hostapd/wpa_supplicant 2.10.

## Running

```sh
# UDP uplink at 500 pps; emulate the restart when TID 0 SN reaches 1500
sudo NAME=A MODE=reset_sn AT=1500 ./scenario.sh /tmp/runs
python3 analyze.py /tmp/runs/A

# same, PN instead of SN
sudo NAME=D MODE=reset_pn AT=1500 ./scenario.sh /tmp/runs

# both counters, and reconnect 1 s later (what hw_restart_disconnect does)
sudo NAME=E MODE=reset_both AT=1500 DISCONNECT=1 ./scenario.sh /tmp/runs

# no HT, so no block-ack session
sudo NAME=C MODE=reset_sn AT=1500 NOHT=1 ./scenario.sh /tmp/runs

# TCP upload at 1 Mbit/s for 60 s
sudo NAME=F MODE=reset_sn AT=1500 SECS=60 TRAFFIC=tcp ./scenario.sh /tmp/runs

# sweep the reset point across the SN space, then chart it
sudo ./sweep.sh /tmp/sweep
python3 sweep_svg.py /tmp/sweep/summary.csv > sweep.svg
```

Each run directory holds the hostapd/wpa_supplicant logs, `frames.csv`
(every station data frame: original and on-air SN/PN), the AP's
block-ack state and per-key replay counters from debugfs, and `iw link`
on the station one second after the restart.

## Results

From the runs in the post (`results/`):

| Run | Emulated restart | Block-ack | Lost | AP replays |
|---|---|---|---|---|
| A | SN reset at 1523 | yes | 1523 | 0 |
| B | SN reset at 3027 | yes | 0 | 0 |
| C | SN reset at 1514 | no | 0 | 0 |
| D | PN reset at 1522 | yes | 1522 | 1522 |
| E | SN + PN reset, reconnect after 1.03 s | yes | 825 (1.65 s) | 0 |

`results/sweep.csv`: with block-ack, an SN restart at 1..2047 loses
exactly that many frames; at 2048..4095 it loses none
(`ieee80211_sn_less()` in `include/linux/ieee80211.h`).

## Limits

This models a mac80211 AP. Other AP stacks implement the same
block-ack and replay rules from IEEE 802.11 but may differ in detail.
It doesn't model what any particular firmware does on restart, only
what the AP does with the frames.

## License

MIT
