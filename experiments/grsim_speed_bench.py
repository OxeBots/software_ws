#!/usr/bin/env python3
"""Bancada isolada: velocidade real vs. comandada no grSim (sem stack ROS).

Teleporta o robô azul 0 para (0,0) com heading THETA, comanda velocidade local
constante de módulo V na direção PHI (relativa ao corpo) via grSim_Packet (porta 20011)
e mede a velocidade de regime pela visão (224.5.23.2:10020) por regressão linear.
"""
import math, socket, struct, sys, time, threading, statistics as st

GRSIM_IP = sys.argv[1] if len(sys.argv) > 1 else '127.0.0.1'

# ---------------- protobuf mínimo ----------------
def varint(n):
    out = b''
    while True:
        b = n & 0x7F; n >>= 7
        if n: out += bytes([b | 0x80])
        else: return out + bytes([b])
def f_varint(f, v): return varint(f << 3 | 0) + varint(int(v))
def f_double(f, v): return varint(f << 3 | 1) + struct.pack('<d', v)
def f_float(f, v): return varint(f << 3 | 5) + struct.pack('<f', v)
def f_msg(f, b): return varint(f << 3 | 2) + varint(len(b)) + b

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

def cmd_packet(vt, vn, w=0.0):
    rc = (f_varint(1, 0) + f_float(2, 0) + f_float(3, 0) + f_float(4, vt) + f_float(5, vn)
          + f_float(6, w) + f_varint(7, 0) + f_varint(8, 0))
    cmds = f_double(1, 0.0) + f_varint(2, 0) + f_msg(3, rc)
    return f_msg(1, cmds)

def replace_packet(theta_deg):
    rob = lambda rid, x, y, d, yel: f_msg(2, f_double(1, x) + f_double(2, y) + f_double(3, d)
                                          + f_varint(4, rid) + f_varint(5, yel) + f_varint(6, 1))
    p = f_msg(1, f_double(1, 2.0) + f_double(2, 1.5) + f_double(3, 0) + f_double(4, 0))
    p += rob(0, 0.0, 0.0, theta_deg, 0)
    p += rob(1, -2.2, 1.5, 0, 0) + rob(2, -2.2, -1.5, 0, 0)
    for k, (x, y) in enumerate([(2.2, -1.5), (2.2, 0.0), (1.8, -1.5)]):
        p += rob(k, x, y, 0, 1)
    return f_msg(2, p)

# ---------------- visão ----------------
samples = []  # (t_capture, t_wall, x, y, orient, cam)
lock = threading.Lock()
def vision_thread():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(('', 10020))
    mreq = struct.pack('4sl', socket.inet_aton('224.5.23.2'), socket.INADDR_ANY)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
    while True:
        data = s.recv(65536); tw = time.monotonic()
        for f, v in parse(data):
            if f != 1: continue
            fr = dict(); blues = []
            for ff, vv in parse(v):
                if ff == 7: blues.append(dict(parse(vv)))
                else: fr[ff] = vv
            for r in blues:
                if r.get(2, 0) == 0:
                    with lock:
                        samples.append((fr[2], tw, r[3], r[4], r.get(5, 0.0), fr[4]))

threading.Thread(target=vision_thread, daemon=True).start()
tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)

def fit_speed(pts, key):
    # regressão linear de x(t) e y(t)
    ts = [p[key] for p in pts]; t0 = ts[0]; ts = [t - t0 for t in ts]
    mt = st.mean(ts)
    den = sum((t - mt) ** 2 for t in ts)
    vx = sum((t - mt) * (p[2] - st.mean(q[2] for q in pts)) for t, p in zip(ts, pts)) / den
    vy = sum((t - mt) * (p[3] - st.mean(q[3] for q in pts)) for t, p in zip(ts, pts)) / den
    return math.hypot(vx, vy) / 1000.0, math.degrees(math.atan2(vy, vx))

def trial(theta, phi, v, dur, w0, w1, w=0.0):
    tx.sendto(replace_packet(theta), (GRSIM_IP, 20011))
    t_end = time.monotonic() + 0.5
    while time.monotonic() < t_end:
        tx.sendto(cmd_packet(0, 0), (GRSIM_IP, 20011)); time.sleep(1 / 60)
    with lock: samples.clear()
    t0 = time.monotonic()
    vt, vn = v * math.cos(math.radians(phi)), v * math.sin(math.radians(phi))
    while time.monotonic() - t0 < dur:
        tx.sendto(cmd_packet(vt, vn, w), (GRSIM_IP, 20011)); time.sleep(1 / 60)
    tx.sendto(cmd_packet(0, 0), (GRSIM_IP, 20011))
    with lock: pts = list(samples)
    if not pts: return None
    cam = st.mode(p[5] for p in pts)
    pts = [p for p in pts if p[5] == cam and w0 <= p[1] - t0 <= w1]
    if len(pts) < 5: return None
    v_cap, hdg = fit_speed(pts, 0)
    v_wall, _ = fit_speed(pts, 1)
    orient = math.degrees(st.mean(p[4] for p in pts))
    return v_cap, v_wall, hdg, orient

time.sleep(1.0)
if not samples:
    print('sem visão: grSim está rodando?'); sys.exit(1)

print(f'{"V":>5} {"theta":>6} {"phi":>5} {"w":>4} | {"v_cap":>6} {"v_wall":>6} {"gain":>6} | heading_mov orient')
for v, dur, w0, w1 in [(0.75, 1.6, 0.6, 1.5), (1.5, 1.0, 0.55, 0.95), (0.3, 1.6, 0.6, 1.5)]:
    for theta in ([0, 37] if v == 0.75 else [0]):
        for phi in range(0, 360, 30):
            r = trial(theta, phi, v, dur, w0, w1)
            if r is None: print(v, theta, phi, 'sem dados'); continue
            vc, vw, hdg, ori = r
            print(f'{v:5.2f} {theta:6d} {phi:5d} {0:4.1f} | {vc:6.3f} {vw:6.3f} {vc / v:6.3f} | {hdg:7.1f} {ori:7.1f}')
# com rotação simultânea
for w in (1.0, 3.0):
    r = trial(0, 0, 0.75, 1.6, 0.6, 1.5, w)
    if r: print(f'{0.75:5.2f} {0:6d} {0:5d} {w:4.1f} | {r[0]:6.3f} {r[1]:6.3f} {r[0] / 0.75:6.3f} | {r[2]:7.1f} {r[3]:7.1f}')
