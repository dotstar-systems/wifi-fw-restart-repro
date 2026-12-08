#!/usr/bin/env python3
# Send a command to medium.py and print its JSON reply.
import socket, sys
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(2)
s.sendto(sys.argv[1].encode(), ("127.0.0.1", int(sys.argv[2]) if len(sys.argv) > 2 else 7788))
print(s.recv(4096).decode().strip())
