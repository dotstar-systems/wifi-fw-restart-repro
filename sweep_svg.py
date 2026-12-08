#!/usr/bin/env python3
# Render results/sweep.csv as an SVG chart (Dotstar blog style).
import csv, sys
rows = [(int(r["sn_at_reset"]), int(r["datagrams_lost"]))
        for r in csv.DictReader(open(sys.argv[1]))]
W, H = 1200, 640
L, R, T, B = 130, 60, 110, 110
pw, ph = W - L - R, H - T - B
X = lambda v: L + v / 4096 * pw
Y = lambda v: T + ph - v / 2200 * ph
F = "font-family=\"'Courier New', Courier, monospace\""
o = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
     f'<rect width="{W}" height="{H}" fill="#050505"/>',
     f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" fill="none" stroke="#4af626" stroke-opacity="0.18"/>',
     f'<text x="{L}" y="52" {F} font-size="20" fill="#4af626" font-weight="bold" letter-spacing="2">FRAMES THE AP DROPS AFTER A SEQUENCE-NUMBER RESET</text>',
     f'<text x="{L}" y="80" {F} font-size="15" fill="#6e6e6e">mac80211 AP, block-ack on TID 0, station SN restarts at 0, UDP at 500 pps. One run per point.</text>',
     # stall half shading
     f'<rect x="{X(0)}" y="{T}" width="{X(2047)-X(0)}" height="{ph}" fill="#d9584b" fill-opacity="0.06"/>',
     f'<rect x="{X(2047)}" y="{T}" width="{X(4096)-X(2047)}" height="{ph}" fill="#4af626" fill-opacity="0.04"/>',
     f'<text x="{X(1023)}" y="{T+28}" {F} font-size="15" fill="#d9584b" text-anchor="middle" font-weight="bold">last SN 0..2046: stall, loss = SN+1</text>',
     f'<text x="{X(3071)}" y="{T+28}" {F} font-size="15" fill="#4af626" text-anchor="middle" font-weight="bold">last SN 2047..4095: no loss</text>']
for v in (0, 500, 1000, 1500, 2000):
    o.append(f'<line x1="{L}" y1="{Y(v)}" x2="{L+pw}" y2="{Y(v)}" stroke="#e6e6e6" stroke-opacity="0.08"/>')
    o.append(f'<text x="{L-14}" y="{Y(v)+5}" {F} font-size="14" fill="#6e6e6e" text-anchor="end">{v}</text>')
for v in (0, 1024, 2048, 3072, 4095):
    o.append(f'<text x="{X(v)}" y="{T+ph+28}" {F} font-size="14" fill="#6e6e6e" text-anchor="middle">{v}</text>')
o.append(f'<line x1="{L}" y1="{T+ph}" x2="{L+pw}" y2="{T+ph}" stroke="#6e6e6e"/>')
o.append(f'<line x1="{L}" y1="{T}" x2="{L}" y2="{T+ph}" stroke="#6e6e6e"/>')
# prediction
o.append(f'<polyline points="{X(0)},{Y(1)} {X(2046)},{Y(2047)} {X(2047)},{Y(0)} {X(4095)},{Y(0)}" fill="none" stroke="#e6e6e6" stroke-opacity="0.5" stroke-dasharray="6 6" stroke-width="1.5"/>')
for sn, lost in rows:
    c = "#d9584b" if lost else "#4af626"
    o.append(f'<circle cx="{X(sn):.1f}" cy="{Y(lost):.1f}" r="7" fill="{c}"/>')
o.append(f'<text x="{L+pw/2}" y="{H-36}" {F} font-size="15" fill="#e6e6e6" text-anchor="middle">last TID 0 sequence number the station sent before the "restart"</text>')
o.append(f'<text x="34" y="{T+ph/2}" {F} font-size="15" fill="#e6e6e6" text-anchor="middle" transform="rotate(-90 34 {T+ph/2})">datagrams lost</text>')
o.append(f'<line x1="{L+pw-300}" y1="{T-14}" x2="{L+pw-262}" y2="{T-14}" stroke="#e6e6e6" stroke-opacity="0.5" stroke-dasharray="6 6" stroke-width="1.5"/>')
o.append(f'<text x="{L+pw-252}" y="{T-9}" {F} font-size="13" fill="#6e6e6e">predicted from ieee80211_sn_less()</text>')
o.append('</svg>')
print("\n".join(o))
