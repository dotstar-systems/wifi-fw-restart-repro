#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""
Fault-injecting wireless medium for mac80211_hwsim.

A minimal wmediumd: registers with the MAC80211_HWSIM generic netlink
family, receives every frame the hwsim radios transmit, delivers each one
to the other radios and reports a TX status (ACKed) back.

On command it emulates what a Wi-Fi firmware restart does to the frames a
station puts on the air when the firmware, not the host, owns the
counters:

  reset_sn   the 802.11 sequence number of the station's data frames
             restarts from 0 (per TID), as described in ath10k commit
             2c3fc50591ff.
  reset_pn   the CCMP packet number of the station's data frames restarts
             from 1.
  reset_both both of the above.
  clear      stop rewriting (also happens automatically when the station
             sends an Authentication or (Re)Association Request, i.e. on
             reconnect, which is what hw_restart_disconnect forces).

Only frames from the station (--sta, the hwsim radio's perm address) to
the AP are rewritten. Rewriting the SN does not break the CCMP MIC: the
AAD masks the sequence number (IEEE 802.11-2020 12.5.3.3.3). Rewriting the
PN does break the MIC, but the receiver checks the PN for replay before it
verifies the MIC (net/mac80211/wpa.c, ccmp_decrypt), so a lowered PN is
dropped as a replay exactly as a genuinely restarted counter would be.

Control: UDP datagrams to 127.0.0.1:<--ctl-port>; the reply is a JSON
status line.
"""
import argparse
import json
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


def nla(t, payload):
    hdr = struct.pack("HH", 4 + len(payload), t)
    pad = (-len(payload)) % 4
    return hdr + payload + b"\0" * pad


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
            ln, typ, flags, seq, pid = struct.unpack_from("IHHII", data, off)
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
        self.mode = None          # None | "sn" | "pn" | "both"
        self.sn_off = {}          # tid -> offset
        self.pn_off = None
        self.last_sn = {}         # tid -> last SN seen from STA (pre-rewrite)
        self.last_pn = 0
        self.rewritten = 0
        self.armed_at = None
        self.cleared_by = None

    def arm(self, mode):
        self.mode = mode
        self.armed_at = time.time()
        self.cleared_by = None
        # next frame on each TID carries SN 0; next PN is 1
        self.sn_off = {t: (sn + 1) & 0xFFF for t, sn in self.last_sn.items()}
        self.pn_off = self.last_pn
        return {"armed": mode, "sn_at_reset": dict(self.last_sn),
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


def rewrite(f, fault, sta_addr, log):
    ftype, sub, fc, hl = hdr_info(f)
    if f[10:16] != sta_addr:
        return f
    if ftype == 0 and sub in (0, 2, 11):   # assoc req, reassoc req, auth
        fault.clear({0: "assoc", 2: "reassoc", 11: "auth"}[sub])
        return f
    if ftype != 2 or (sub & 0x4):          # data frames only, skip null
        return f
    qos = bool(sub & 0x8)
    tid = (f[hl - 2] & 0xF) if qos else "nq"
    if fc & 0x8000 and qos:
        tid = f[hl - 6] & 0xF
    seq = f[22] | (f[23] << 8)
    sn = seq >> 4
    protected = bool(fc & 0x4000)
    pn = None
    if protected and len(f) >= hl + 8:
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
            # A restarted counter would climb back past the receiver's
            # last PN after pn_off frames; from then on the real firmware
            # would be accepted again. We cannot re-encrypt, so past that
            # point pass the original (higher, MIC-valid) PN instead.
            out_pn = max(1, pn - fault.pn_off)
            f[hl + 0] = out_pn & 0xFF
            f[hl + 1] = (out_pn >> 8) & 0xFF
            f[hl + 4] = (out_pn >> 16) & 0xFF
            f[hl + 5] = (out_pn >> 24) & 0xFF
            f[hl + 6] = (out_pn >> 32) & 0xFF
            f[hl + 7] = (out_pn >> 40) & 0xFF
        fault.rewritten += 1
        f = bytes(f)
    if log:
        log.write(f"{time.time():.6f},{tid},{sn},{out_sn},"
                  f"{'' if pn is None else pn},"
                  f"{'' if out_pn is None else out_pn},"
                  f"{fault.mode or ''}\n")
    return f


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sta", required=True,
                    help="perm MAC of the station's hwsim radio")
    ap.add_argument("--radios", required=True, nargs="+",
                    help="perm MACs of all hwsim radios")
    ap.add_argument("--ctl-port", type=int, default=7788)
    ap.add_argument("--log", help="CSV of every STA data frame")
    args = ap.parse_args()

    # hwsim identifies radios on netlink by addresses[1] = perm | 0x40
    def hw(m):
        b = bytearray(mac(m))
        b[0] |= 0x40
        return bytes(b)

    radios = [hw(m) for m in args.radios]
    sta_hw = hw(args.sta)
    sta_addr = mac(args.sta)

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
    import select
    print(f"medium up: family {fam}, radios {[hexmac(r) for r in radios]}",
          flush=True)
    while True:
        r, _, _ = select.select([g.s, ctl], [], [])
        if ctl in r:
            data, peer = ctl.recvfrom(256)
            cmd = data.decode().strip()
            rep: dict = {}
            if cmd in ("reset_sn", "reset_pn", "reset_both"):
                rep = fault.arm(cmd.split("_")[1])
            elif cmd == "clear":
                fault.clear("ctl")
                rep = {"cleared": True}
            rep.update({"mode": fault.mode, "last_sn": fault.last_sn,
                        "last_pn": fault.last_pn,
                        "rewritten": fault.rewritten,
                        "cleared_by": fault.cleared_by})
            ctl.sendto((json.dumps(rep) + "\n").encode(), peer)
        if g.s not in r:
            continue
        for typ, payload in g.recv():
            if typ != fam:
                continue
            cmd = payload[0]
            if cmd != HWSIM_CMD_FRAME:
                continue
            a = parse_attrs(payload[4:])
            tx = a.get(A_TRANSMITTER)
            frame = a.get(A_FRAME)
            if tx is None or frame is None:
                continue
            flags = struct.unpack("I", a[A_FLAGS][:4])[0]
            cookie = a[A_COOKIE]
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
            txinfo = bytearray(a.get(A_TX_INFO, b"\xff\x00" * 4))
            # one attempt at the first rate, the rest unused
            if len(txinfo) >= 2:
                txinfo[1] = 1
                for i in range(2, len(txinfo), 2):
                    txinfo[i] = 0xFF
                    txinfo[i + 1] = 0
            st = flags if flags & TX_CTL_NO_ACK else flags | TX_STAT_ACK
            g.send(fam, HWSIM_CMD_TX_INFO_FRAME,
                   [nla(A_TRANSMITTER, tx),
                    nla(A_FLAGS, struct.pack("I", st)),
                    nla(A_SIGNAL, struct.pack("i", -40)),
                    nla(A_TX_INFO, bytes(txinfo)),
                    nla(A_COOKIE, cookie)])


if __name__ == "__main__":
    sys.exit(main())
