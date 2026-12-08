#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Send one command to medium.py and print its JSON reply.
# Usage: ctl.py <command...> (see medium.py for the commands)
import os
import socket
import sys

port = int(os.environ.get("FWRR_CTL_PORT", "7788"))
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.settimeout(2)
s.sendto(" ".join(sys.argv[1:]).encode(), ("127.0.0.1", port))
print(s.recv(65536).decode().strip())
