#!/usr/bin/env python3
# Log arrival time of numbered UDP datagrams as CSV: seq,t_sent,t_rx
import socket, struct, sys
port, out, secs = int(sys.argv[1]), sys.argv[2], float(sys.argv[3])
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.bind(("0.0.0.0", port))
s.settimeout(secs)
with open(out, "w", buffering=1) as f:
    f.write("seq,t_sent,t_rx\n")
    import time
    end = time.time() + secs
    while time.time() < end:
        try:
            d, _ = s.recvfrom(2048)
        except socket.timeout:
            break
        n, ts = struct.unpack_from("!Id", d)
        f.write(f"{n},{ts:.6f},{time.time():.6f}\n")
