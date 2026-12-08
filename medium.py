#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
Fault-injecting wireless medium for mac80211_hwsim.

A minimal wmediumd: registers with the MAC80211_HWSIM generic netlink
family, receives every frame the hwsim radios transmit, delivers each one
to the other radios and reports a TX status (ACKed, first rate, one
attempt) back to the sender.

On command it emulates what a Wi-Fi firmware restart does to the frames a
station puts on the air when the firmware, not the host, owns the
counters:

  sn     the 802.11 sequence number of the station's data frames restarts
         from 0 on every TID (ath10k commit 2c3fc50591ff).
  pn     the CCMP packet number of the station's data frames restarts
         from 1.
  both   both of the above.

The fault is cleared when the station sends an Authentication or
(Re)Association Request, i.e. reconnects, which is what
hw_restart_disconnect forces.

It can also inject an ADDBA Request from the station, as a restarted
firmware that renegotiates block-ack would send.

Only frames from the station (--sta, the hwsim radio's perm address) are
rewritten. Rewriting the SN does not break the CCMP MIC: the AAD masks the
sequence number (IEEE 802.11-2020 12.5.3.3.3). Rewriting the PN does
break the MIC, but mac80211 checks the PN for replay before it verifies
the MIC (net/mac80211/wpa.c, ccmp_decrypt()), so a lowered PN is dropped
as a replay exactly as a genuinely restarted counter would be. Once the
emulated PN would climb past the receiver's last PN, the original
(higher, MIC-valid) PN is passed instead, because from that point a real
restarted counter would be accepted.

Control: one-line UDP datagrams to 127.0.0.1:<--ctl-port>, answered
with a JSON status line.

  status                      report state
  arm <mode> <tid> <sn>       restart the counters right after the
                              station sends SN <sn> on TID <tid>
  reset <mode>                restart the counters now
  addba <token>               inject an ADDBA Request for TID 0, SSN =
                              the next on-air SN, dialog token <token>
  clear                       stop rewriting
"""
import argparse
import json
import select
import socket
import struct
import sys
import time

NETLINK_GENERIC = 16
GENL_ID_CTRL = 0x10
CTRL_CMD_GETFAMILY = 3
CTRL_ATTR_FAMILY_ID = 1
CTRL_ATTR_FAMILY_NAME = 2
NLM_F_REQUEST = 1
NLMSG_ERROR = 2

HWSIM_CMD_REGISTER = 1
HWSIM_CMD_FRAME = 2
HWSIM_CMD_TX_INFO_FRAME = 3

A_RECEIVER = 1
A_TRANSMITTER = 2
A_FRAME = 3
A_FLAGS = 4
A_RX_RATE = 5
A_SIGNAL = 6
A_TX_INFO = 7
A_COOKIE = 8
A_FREQ = 19

TX_CTL_NO_ACK = 1 << 1
TX_STAT_ACK = 1 << 2

MODES = ("sn", "pn", "both")


def nla(t, payload):
    hdr = struct.pack("HH", 4 + len(payload), t)
    return hdr + payload + b"\0" * ((-len(payload)) % 4)


def parse_attrs(buf):
    out = {}
    off = 0
    while off + 4 <= len(buf):
        ln, t = struct.unpack_from("HH", buf, off)
        if ln < 4:
            break
        out[t & 0x3FFF] = buf[off + 4:off + ln]
        off += (ln + 3) & ~3
    return out


class Genl:
    def __init__(self):
        self.s = socket.socket(socket.AF_NETLINK, socket.SOCK_RAW,
                               NETLINK_GENERIC)
        self.s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
        self.s.bind((0, 0))
        self.seq = 1

    def send(self, fam, cmd, attrs, ver=1):
        body = struct.pack("BBH", cmd, ver, 0) + b"".join(attrs)
        hdr = struct.pack("IHHII", 16 + len(body), fam, NLM_F_REQUEST,
                          self.seq, 0)
        self.seq += 1
        self.s.send(hdr + body)

    def recv(self):
        data = self.s.recv(1 << 16)
        msgs = []
        off = 0
        while off + 16 <= len(data):
            ln, typ = struct.unpack_from("IH", data, off)
            if ln < 16:
                break
            msgs.append((typ, data[off + 16:off + ln]))
            off += (ln + 3) & ~3
        return msgs

    def family(self, name):
        self.send(GENL_ID_CTRL, CTRL_CMD_GETFAMILY,
                  [nla(CTRL_ATTR_FAMILY_NAME, name.encode() + b"\0")])
        for typ, payload in self.recv():
            if typ == NLMSG_ERROR:
                err = struct.unpack_from("i", payload)[0]
                raise OSError(-err, f"genl family {name}")
            a = parse_attrs(payload[4:])
            return struct.unpack("H", a[CTRL_ATTR_FAMILY_ID][:2])[0]
        raise RuntimeError("no family reply")


def mac(s):
    return bytes(int(x, 16) for x in s.split(":"))


def hexmac(b):
    return ":".join(f"{x:02x}" for x in b)


class Fault:
    def __init__(self):
        self.mode = None          # None or one of MODES
        self.sn_off = {}          # tid -> offset
        self.pn_off = 0
        self.last_sn = {}         # tid -> last SN from the STA (pre-rewrite)
        self.last_air_sn = {}     # tid -> last SN put on the air
        self.last_pn = 0
        self.rewritten = 0
        self.pending = None       # (mode, tid, sn) for "arm"
        self.armed = None         # what the last reset saw
        self.cleared_by = None

    def reset(self, mode):
        """Restart the counters: next frame on each TID has SN 0, PN 1."""
        self.mode = mode
        self.cleared_by = None
        self.sn_off = {t: (sn + 1) & 0xFFF for t, sn in self.last_sn.items()}
        self.pn_off = self.last_pn
        self.armed = {"mode": mode, "t": time.time(),
                      "sn_at_reset": dict(self.last_sn),
                      "pn_at_reset": self.last_pn}

    def clear(self, why):
        if self.mode:
            self.cleared_by = why
        self.mode = None


def hdr_info(f):
    """Return (type, subtype, fc, hdrlen) for an 802.11 frame."""
    fc = f[0] | (f[1] << 8)
    ftype = (fc >> 2) & 3
    sub = (fc >> 4) & 0xF
    hl = 24
    if ftype == 2:
        if (fc & 0x0300) == 0x0300:
            hl += 6
        if sub & 0x8:
            hl += 2
            if fc & 0x8000:
                hl += 4
    return ftype, sub, fc, hl


def put_pn(f, hl, pn):
    f[hl + 0] = pn & 0xFF
    f[hl + 1] = (pn >> 8) & 0xFF
    for i, sh in ((4, 16), (5, 24), (6, 32), (7, 40)):
        f[hl + i] = (pn >> sh) & 0xFF


def rewrite(f, fault, sta_addr, log):
    if len(f) < 24 or f[10:16] != sta_addr:
        return f
    ftype, sub, fc, hl = hdr_info(f)
    if ftype == 0 and sub in (0, 2, 11):   # assoc req, reassoc req, auth
        fault.clear({0: "assoc", 2: "reassoc", 11: "auth"}[sub])
        return f
    if ftype != 2 or (sub & 0x4) or len(f) < hl:   # data with payload only
        return f
    qos = bool(sub & 0x8)
    if not qos:
        tid = "nq"
    elif fc & 0x8000:
        tid = f[hl - 6] & 0xF
    else:
        tid = f[hl - 2] & 0xF
    seq = f[22] | (f[23] << 8)
    sn = seq >> 4
    pn = None
    if fc & 0x4000 and len(f) >= hl + 8:
        p = f[hl:hl + 8]
        pn = p[0] | (p[1] << 8) | (p[4] << 16) | (p[5] << 24) | \
            (p[6] << 32) | (p[7] << 40)
    fault.last_sn[tid] = sn
    if pn is not None:
        fault.last_pn = max(fault.last_pn, pn)
    out_sn, out_pn = sn, pn
    if fault.mode:
        f = bytearray(f)
        if fault.mode in ("sn", "both"):
            off = fault.sn_off.setdefault(tid, sn)
            out_sn = (sn - off) & 0xFFF
            seq = (out_sn << 4) | (seq & 0xF)
            f[22] = seq & 0xFF
            f[23] = seq >> 8
        if fault.mode in ("pn", "both") and pn is not None \
                and pn - fault.pn_off <= fault.pn_off:
            out_pn = max(1, pn - fault.pn_off)
            put_pn(f, hl, out_pn)
        fault.rewritten += 1
        f = bytes(f)
    fault.last_air_sn[tid] = out_sn
    if log:
        log.write(f"{time.time():.6f},{tid},{sn},{out_sn},"
                  f"{'' if pn is None else pn},"
                  f"{'' if out_pn is None else out_pn},"
                  f"{fault.mode or ''}\n")
    # "arm": this frame went out unchanged; restart from the next one
    if fault.pending and fault.pending[1] == tid and fault.pending[2] == sn:
        fault.reset(fault.pending[0])
        fault.pending = None
    return f


def addba_req(sta, ap, tid, token, ssn, buf=64):
    """ADDBA Request (IEEE 802.11-2020 9.6.4.2) from sta to ap."""
    hdr = struct.pack("<HH", 0x00D0, 0) + ap + sta + ap + struct.pack("<H", 0)
    params = 0x2 | (tid << 2) | (buf << 6)        # immediate block-ack
    body = struct.pack("<BBBHHH", 3, 0, token, params, 0, ssn << 4)
    return hdr + body


def control(cmd, fault, inject_addba):
    w = cmd.split()
    rep = {}
    try:
        if w[0] == "arm" and len(w) == 4 and w[1] in MODES:
            fault.pending = (w[1], int(w[2]), int(w[3]) & 0xFFF)
            fault.armed = None
        elif w[0] == "reset" and len(w) == 2 and w[1] in MODES:
            fault.reset(w[1])
        elif w[0] == "addba" and len(w) == 2:
            rep["addba"] = inject_addba(int(w[1]) & 0xFF)
        elif w[0] == "clear":
            fault.clear("ctl")
            fault.pending = None
        elif w[0] != "status":
            rep["error"] = f"unknown command: {cmd}"
    except (ValueError, IndexError):
        rep["error"] = f"bad command: {cmd}"
    rep.update({"mode": fault.mode, "pending": fault.pending,
                "armed": fault.armed, "last_sn": fault.last_sn,
                "last_pn": fault.last_pn, "rewritten": fault.rewritten,
                "cleared_by": fault.cleared_by})
    return rep


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sta", required=True,
                    help="perm MAC of the station's hwsim radio")
    ap.add_argument("--ap", required=True,
                    help="perm MAC of the AP's hwsim radio")
    ap.add_argument("--ctl-port", type=int, default=7788)
    ap.add_argument("--log", help="CSV of every station data frame")
    args = ap.parse_args()

    # hwsim identifies radios on netlink by addresses[1] = perm | 0x40
    def hw(m):
        b = bytearray(mac(m))
        b[0] |= 0x40
        return bytes(b)

    sta_addr, ap_addr = mac(args.sta), mac(args.ap)
    sta_hw, ap_hw = hw(args.sta), hw(args.ap)
    radios = [ap_hw, sta_hw]

    g = Genl()
    fam = g.family("MAC80211_HWSIM")
    g.send(fam, HWSIM_CMD_REGISTER, [])

    ctl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    ctl.bind(("127.0.0.1", args.ctl_port))
    ctl.setblocking(False)

    log = open(args.log, "w", buffering=1) if args.log else None
    if log:
        log.write("t,tid,sn_orig,sn_air,pn_orig,pn_air,fault\n")

    fault = Fault()
    nl_errors = 0

    def inject_addba(token):
        ssn = (fault.last_air_sn.get(0, 0) + 1) & 0xFFF
        g.send(fam, HWSIM_CMD_FRAME,
               [nla(A_RECEIVER, ap_hw),
                nla(A_FRAME, addba_req(sta_addr, ap_addr, 0, token, ssn)),
                nla(A_RX_RATE, struct.pack("I", 1)),
                nla(A_SIGNAL, struct.pack("i", -40))])
        return {"token": token, "ssn": ssn, "t": time.time()}

    print(f"medium up: family {fam}, AP {args.ap}, STA {args.sta}",
          flush=True)
    while True:
        r, _, _ = select.select([g.s, ctl], [], [])
        if ctl in r:
            data, peer = ctl.recvfrom(256)
            rep = control(data.decode(errors="replace").strip() or "status",
                          fault, inject_addba)
            rep["nl_errors"] = nl_errors
            ctl.sendto((json.dumps(rep) + "\n").encode(), peer)
        if g.s not in r:
            continue
        for typ, payload in g.recv():
            if typ == NLMSG_ERROR:
                err = struct.unpack_from("i", payload)[0]
                # hwsim answers -EINVAL for every frame it discards:
                # off-channel (e.g. probes while the STA scans) or idle
                if err:
                    nl_errors += 1
                    if nl_errors <= 10:
                        print(f"netlink error {err}", flush=True)
                continue
            if typ != fam or payload[0] != HWSIM_CMD_FRAME:
                continue
            a = parse_attrs(payload[4:])
            tx = a.get(A_TRANSMITTER)
            frame = a.get(A_FRAME)
            if tx is None or frame is None:
                continue
            flags = struct.unpack("I", a[A_FLAGS][:4])[0]
            freq = a.get(A_FREQ)
            if tx == sta_hw:
                frame = rewrite(frame, fault, sta_addr, log)
            for rx in radios:
                if rx == tx:
                    continue
                attrs = [nla(A_RECEIVER, rx), nla(A_FRAME, frame),
                         nla(A_RX_RATE, struct.pack("I", 1)),
                         nla(A_SIGNAL, struct.pack("i", -40))]
                if freq is not None:
                    attrs.append(nla(A_FREQ, freq))
                g.send(fam, HWSIM_CMD_FRAME, attrs)
            # report: ACKed (unless no-ack) at the first rate, one attempt
            txinfo = bytearray(a.get(A_TX_INFO, b"\xff\x00" * 4))
            if len(txinfo) >= 2:
                txinfo[1] = 1
                for i in range(2, len(txinfo) - 1, 2):
                    txinfo[i] = 0xFF
                    txinfo[i + 1] = 0
            st = flags if flags & TX_CTL_NO_ACK else flags | TX_STAT_ACK
            g.send(fam, HWSIM_CMD_TX_INFO_FRAME,
                   [nla(A_TRANSMITTER, tx),
                    nla(A_FLAGS, struct.pack("I", st)),
                    nla(A_SIGNAL, struct.pack("i", -40)),
                    nla(A_TX_INFO, bytes(txinfo)),
                    nla(A_COOKIE, a[A_COOKIE])])


if __name__ == "__main__":
    sys.exit(main())
