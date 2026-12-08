#!/usr/bin/env python3
# Summarise one or more scenario directories.
import csv, json, os, sys
for d in sys.argv[1:]:
    rows = list(csv.DictReader(open(os.path.join(d, "rx.csv"))))
    sent = int(open(os.path.join(d, "tx.count")).read().split()[0])
    tr = float(open(os.path.join(d, "reset.t")).read())
    rs = json.load(open(os.path.join(d, "reset.json")))
    td = None
    if os.path.exists(os.path.join(d, "disconnect.t")):
        td = float(open(os.path.join(d, "disconnect.t")).read())
    got = {int(r["seq"]): (float(r["t_sent"]), float(r["t_rx"])) for r in rows}
    after = sorted((ts, n) for n, (ts, _) in got.items() if ts >= tr)
    sent_after = [n for n in range(sent)]
    # first datagram sent after the reset that arrived
    lost_after = [n for n in range(sent) if n not in got]
    first_ok = after[0] if after else None
    tx_rate = None
    outage = (first_ok[0] - tr) if first_ok else None
    keys = open(os.path.join(d, "ap_keys.txt")).read().strip().replace("\n", "; ")
    link = open(os.path.join(d, "link_after_reset.txt")).read().splitlines()
    print(f"== {os.path.basename(d)}")
    print(f"  reset at TID0 SN {rs['sn_at_reset'].get('0')}, PN {rs['pn_at_reset']}")
    print(f"  sent {sent}, received {len(got)}, lost {len(lost_after)}")
    if lost_after:
        print(f"  lost seq range {lost_after[0]}..{lost_after[-1]}")
    print(f"  uplink outage after reset: "
          f"{'never recovered' if outage is None else f'{outage*1000:.0f} ms'}"
          + (f" (disconnect issued {(td-tr)*1000:.0f} ms after reset)" if td else ""))
    print(f"  STA 'iw link' 1 s after reset: {link[0] if link else '?'}")
    print(f"  AP keys: {keys}")
