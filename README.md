# wifi-fw-restart-repro

A fault-injecting wireless medium for Linux `mac80211_hwsim`, for
testing what a Wi-Fi station's firmware restart does to its uplink when
the firmware, not the host, owns the 802.11 sequence number (SN) and the
CCMP packet number (PN). No Wi-Fi hardware needed.

Written for Linux commit
[`13781efe819f`](https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git/commit/?id=13781efe819f)
("ath10: set 'hw_restart_disconnect' for qca6174 hw3.2") and the
Dotstar Systems post
[Connected, Zero Traffic: What Linus's One-Line ath10k Fix Is Actually Fixing](https://dotstarsystems.com/blog/ath10k-firmware-restart-sequence-number/).

## What it models, and what it doesn't

Both ends are `mac80211_hwsim` radios: hostapd (WPA2-PSK, CCMP, HT,
WMM) in the root network namespace, wpa_supplicant in namespace
`fwrr-sta`. Every frame between them goes through `medium.py`, a
minimal wmediumd-style medium on the `MAC80211_HWSIM` generic netlink
family. On command it rewrites the station's data frames the way a
restarted firmware would put them on the air:

| Mode | Effect on the station's data frames |
|---|---|
| `sn` | SN restarts at 0 on every TID |
| `pn` | CCMP PN restarts at 1 |
| `both` | both |

It can also inject an ADDBA Request from the station, as a restarted
firmware that renegotiates block-ack would send, with a chosen dialog
token. The fault ends when the station sends an Authentication or
(Re)Association Request, i.e. reconnects, which is what
`hw_restart_disconnect` makes the driver do.

Why the rewrite is faithful:

- The SN isn't covered by the CCMP MIC (the AAD masks it), so a
  rewritten SN is exactly what a restarted counter would send.
- A rewritten PN breaks the MIC, but `mac80211` checks for replay
  before the MIC (`net/mac80211/wpa.c`, `ccmp_decrypt()`), so a
  lowered PN is dropped as a replay exactly as a restarted counter
  would be. Once the emulated PN would climb past the receiver's last
  PN, the medium passes the original PN, because a real counter would
  be accepted from that point.

What it does **not** tell you: what any particular firmware does on
restart (which counters it loses, whether and how it renegotiates
block-ack). It shows what a `mac80211` AP does with the frames in each
case. Other AP stacks implement the same IEEE 802.11 rules, but may
differ in detail, for example in how they treat an ADDBA Request that
reuses the dialog token of an existing session.

## Requirements

Linux with `mac80211_hwsim` (not already loaded), root, debugfs at
`/sys/kernel/debug`, `hostapd`, `wpa_supplicant` and `wpa_cli`, `iw`,
`iperf` 2.x, Python 3 (standard library only). If NetworkManager runs,
the hwsim interfaces are set unmanaged. Tested on a 7.0 kernel with
hostapd/wpa_supplicant 2.10.

The scripts load and unload `mac80211_hwsim`, create and delete network
namespace `fwrr-sta`, and use 10.77.0.0/24, UDP port 9999, TCP port 5001
and UDP 127.0.0.1:7788 (medium control). They refuse to start if
`mac80211_hwsim` is already loaded or `fwrr-sta` exists, and teardown
only undoes what the run created.

## Running

```sh
mkdir -p /tmp/runs

# UDP uplink at 500 pps; restart right after the station sends SN 1500
# on TID 0
sudo NAME=A MODE=sn AT=1500 ./scenario.sh /tmp/runs
python3 analyze.py /tmp/runs/A

# restart, then the firmware renegotiates block-ack 0.2 s later
sudo NAME=G MODE=sn AT=1500 ADDBA_TOKEN=1 ./scenario.sh /tmp/runs

# both counters, and the station reconnects 1 s later
sudo NAME=E MODE=both AT=1500 DISCONNECT=1 ./scenario.sh /tmp/runs

# every run below, then the sweep
sudo ./run_all.sh /tmp/runs
```

`scenario.sh` documents its other knobs (`TRAFFIC=tcp`, `NOHT=1`,
`RATE`, `SECS`, ...). Each run directory holds the hostapd and
wpa_supplicant logs, `frames.csv` (every station data frame, original
and on-air SN/PN), the AP's block-ack state and per-key replay
counters from debugfs, and `iw link` on the station after the restart.

## Results

From `run_all.sh` on the setup above (`results/`):

| Run | Emulated restart | Datagrams lost | Uplink back after | AP replays | AP block-ack TID 0 after |
|---|---|---|---|---|---|
| A | SN restart after SN 1500 | 1500 | 3002 ms | 0 | rx=1 token=0x01 ssn=0x000 |
| B | SN restart after SN 3000 | 0 | 2 ms | 0 | rx=1 token=0x01 ssn=0x000 |
| C | SN restart after SN 1500, HT off (no block-ack) | 0 | 2 ms | 0 | rx=0 token=0x00 ssn=0x000 |
| D | PN restart after PN 1501 | 1500 | 3002 ms | 1501 | rx=1 token=0x01 ssn=0x000 |
| E | SN + PN restart, station reconnects 1 s later | 838 | 1679 ms | 0 | rx=1 token=0x01 ssn=0x001 |
| F | SN restart after SN 1500, TCP upload at 1 Mbit/s | 0 bytes/s from 17.0 s to end; 47 frames on TID 0 in the following 43 s | never (60 s run) | 0 | rx=1 token=0x01 ssn=0x001 |
| G | SN restart, then ADDBA with the existing dialog token (1) | 1499 | 3000 ms | 0 | rx=1 token=0x01 ssn=0x001 |
| H | SN restart, then ADDBA with a new dialog token (2) | 131 | 264 ms | 0 | rx=1 token=0x02 ssn=0x083 |
| I | PN restart, then ADDBA with a new dialog token (2) | 1500 | 3002 ms | 1501 | rx=1 token=0x02 ssn=0x67b |

UDP at 500 pps, 12 s. "Uplink back after" counts from the restart to
the first datagram that arrives. The station shows as connected in every
run. `results/runs/` has the per-run state.

`results/sweep.csv`: with block-ack and no renegotiation, a restart
right after the station sent SN *s* makes the AP drop SN 0..*s*
(*s* + 1 frames, fewer datagrams if other frames on TID 0 use up
sequence numbers meanwhile) when *s* is 0..2046, and nothing when *s*
is 2047..4095. That is `ieee80211_sn_less()` in
`include/linux/ieee80211.h` applied to the reorder-window head.

`sweep_svg.py` draws that chart for the blog post.

## License

MIT
