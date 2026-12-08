#!/usr/bin/env python3
# Send numbered UDP datagrams at a fixed rate.
import socket, struct, sys, time
dst, port, pps, secs = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), float(sys.argv[4])
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
gap = 1.0 / pps
t0 = time.time()
n = 0
while True:
    now = time.time()
    if now - t0 > secs:
        break
    try:
        s.sendto(struct.pack("!Id", n, now) + b"x" * 64, (dst, port))
    except OSError:
        pass                      # e.g. no route while reconnecting
    n += 1
    nxt = t0 + n * gap
    d = nxt - time.time()
    if d > 0:
        time.sleep(d)
print(n, file=sys.stderr)
