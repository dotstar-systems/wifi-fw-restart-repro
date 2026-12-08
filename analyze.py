#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Summarise scenario.sh run directories.

Usage: analyze.py [--csv] <rundir>...
"""
import csv
import json
import os
import re
import sys


def load(d, name):
    p = os.path.join(d, name)
    return open(p).read() if os.path.exists(p) else None


def summarise(d):
    reset = json.loads(load(d, "reset.json"))["armed"]
    params = dict(l.split("=", 1) for l in (load(d, "params") or "").split())
    out = {"run": os.path.basename(d.rstrip("/")),
           "mode": reset["mode"],
           "sn_at_reset": reset["sn_at_reset"].get("0"),
           "pn_at_reset": reset["pn_at_reset"],
           "addba_token": params.get("ADDBA_TOKEN", ""),
           "disconnect_s": params.get("DISCONNECT", ""),
           "ht": "no" if params.get("NOHT") else "yes"}
    t_reset = reset["t"]
    if load(d, "rx.csv") is not None:
        rows = list(csv.DictReader(open(os.path.join(d, "rx.csv"))))
        sent = int(load(d, "tx.count").split()[0])
        got = {int(r["seq"]): float(r["t_sent"]) for r in rows}
        after = sorted(ts for ts in got.values() if ts >= t_reset)
        out.update(traffic="udp", sent=sent, lost=sent - len(got),
                   outage_ms=round((after[0] - t_reset) * 1000)
                   if after else "never")
    else:
        txt = load(d, "iperf_client.txt") or ""
        iv = re.findall(r"(\d+\.\d+)-(\d+\.\d+) sec\s+([\d.]+) (\w?Bytes)", txt)
        zero_after = [float(a) for a, b, n, u in iv
                      if float(n) == 0 and float(b) - float(a) <= 1.01]
        out.update(traffic="tcp",
                   zero_intervals=len(zero_after),
                   first_zero_s=min(zero_after) if zero_after else "")
        fin = json.loads(load(d, "final.json"))
        out["frames_tid0_after_reset"] = \
            (fin["last_sn"].get("0", 0) - out["sn_at_reset"]) & 0xFFF
    # hwsim answers -EINVAL for every frame it discards (off-channel,
    # idle radio), which is normal during scanning; none should happen
    # while traffic is measured
    out["nl_errors_after_reset"] = \
        json.loads(load(d, "final.json"))["nl_errors"] - \
        json.loads(load(d, "reset.json"))["nl_errors"]
    keys = load(d, "ap_keys.txt") or ""
    out["ap_replays"] = sum(int(x) for x in re.findall(r"replays=(\d+)", keys))
    link = (load(d, "link_after_reset.txt") or "").splitlines()
    out["sta_link"] = "connected" if link and link[0].startswith("Connected") \
        else "not connected"
    agg = load(d, "ap_agg_after_reset.txt") or ""
    m = re.search(r"^00\s+(\d)\s+(0x\w+)\s+(0x\w+)", agg, re.M)
    out["ap_ba_tid0"] = f"rx={m.group(1)} token={m.group(2)} ssn={m.group(3)}" \
        if m else ""
    return out


def main():
    args = sys.argv[1:]
    as_csv = "--csv" in args
    dirs = [a for a in args if a != "--csv"]
    res = [summarise(d) for d in dirs]
    if as_csv:
        keys = []
        for r in res:
            keys += [k for k in r if k not in keys]
        w = csv.DictWriter(sys.stdout, keys)
        w.writeheader()
        w.writerows(res)
    else:
        for r in res:
            print(json.dumps(r))


if __name__ == "__main__":
    main()
