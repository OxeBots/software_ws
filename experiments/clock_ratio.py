#!/usr/bin/env python3
"""Mede k = tempo simulado / tempo de parede do grSim (t_capture da visão vs. relógio local).

Uso: python3 experiments/clock_ratio.py [segundos]
k ~= 1.0 (ou 0.98 com timer de 17 ms) é o esperado; k > 1 infla toda velocidade medida em tempo de parede.
"""
import socket, struct, time, sys

def parse(buf):
    i, out = 0, []
    while i < len(buf):
        key = 0; s = 0
        while True:
            b = buf[i]; i += 1; key |= (b & 0x7F) << s; s += 7
            if not b & 0x80: break
        f, wt = key >> 3, key & 7
        if wt == 0:
            v = 0; s = 0
            while True:
                b = buf[i]; i += 1; v |= (b & 0x7F) << s; s += 7
                if not b & 0x80: break
        elif wt == 1: v = struct.unpack_from('<d', buf, i)[0]; i += 8
        elif wt == 5: v = struct.unpack_from('<f', buf, i)[0]; i += 4
        elif wt == 2:
            l = 0; s = 0
            while True:
                b = buf[i]; i += 1; l |= (b & 0x7F) << s; s += 7
                if not b & 0x80: break
            v = buf[i:i + l]; i += l
        else: raise ValueError(wt)
        out.append((f, v))
    return out

s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(('', 10020))
s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, (socket.inet_aton('224.5.23.2') + socket.inet_aton(sys.argv[2] if len(sys.argv) > 2 else '0.0.0.0')))
s.settimeout(3.0)
first = {}; last = {}
t_end = time.monotonic() + float(sys.argv[1] if len(sys.argv) > 1 else 10)
try:
    while time.monotonic() < t_end:
        data, addr = s.recvfrom(65536); tw = time.monotonic()
        for f, v in parse(data):
            if f == 1:
                d = dict(parse(v)); key = (addr[0], d.get(4))
                first.setdefault(key, (d[2], tw)); last[key] = (d[2], tw)
except socket.timeout:
    print('sem pacotes de visão')
for k in sorted(first):
    (c0, w0), (c1, w1) = first[k], last[k]
    if w1 - w0 > 1: print(f'origem={k[0]} cam={k[1]}: Δsim={c1-c0:.3f}s Δparede={w1-w0:.3f}s  k=sim/parede={(c1-c0)/(w1-w0):.3f}')
