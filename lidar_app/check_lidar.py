#!/usr/bin/env python3
"""Check WLR-722 packets against SDK v2.0.7's checks. Listens only; sends nothing.
Stop the driver first, then run: python3 check_lidar.py [host_ip] [port]"""
import socket, struct, sys, time
from collections import Counter
from datetime import date

SIZE, FOOT, VER = 1365, 1305, 1348  # 32-channel packet size, footer start, version byte

def old_time(p):  # how v2.0.7 reads the timestamp, whatever the packet version
    s, mi, h, d, mo, y = p[FOOT + 4:FOOT + 10]
    n = p[FOOT + 10] | p[FOOT + 11] << 8 | p[FOOT + 12] << 16 | (p[FOOT + 13] & 15) << 24
    m = mo - 1
    days = date(2000 + y + m // 12, m % 12 + 1, 1).toordinal() - 719163 + d - 1
    return days * 86400 + h * 3600 + mi * 60 + s + n * 1e-8

def analyze(pkts):
    out = ["Packets: %d" % len(pkts)]
    kinds = Counter((len(p), p[:2].hex()) for p in pkts)
    out += ["  %d bytes, header %s: %d" % (n, h, c) for (n, h), c in kinds.most_common()]
    good = [p for p in pkts if len(p) == SIZE and p[:2] in (b"\xff\xee", b"\xff\xdd")]
    if not good:
        return out + ["RESULT: NO_SUPPORTED_PACKETS"]
    steps, locked, pa, pt, prev = Counter(), 0, -1, -1.0, None
    for p in good:
        a = [struct.unpack_from("<H", p, 5 + 130 * i)[0] for i in range(10)]
        step = ((a[2] if a[1] == a[0] else a[1]) - a[0] + 36000) % 36000
        steps[step] += 1
        if step != prev:
            locked, pa, pt, prev = 0, -1, -1.0, step
        if not locked:
            t = old_time(p)
            if pa > 0 and (a[0] + 36000 - pa) % 36000 == step * p[4] and pt > 0 and abs(t - pt) > 0.001:
                locked = 1
            else:
                pa, pt = a[0], t
    out.append("Protocol version: %s" % dict(Counter(p[VER] for p in good)))
    out.append("Channels, returns, blocks: %s" % dict(Counter(tuple(p[2:5]) for p in good)))
    out.append("Angle step (60 = 0.6 deg): %s" % dict(steps.most_common(6)))
    out.append("Timing check passed: %s" % ("yes" if locked else "NO"))
    for p in good[:2] + good[-1:]:
        out.append("Footer: " + p[FOOT:].hex())
    step = steps.most_common(1)[0][0]
    if step != 60:
        out.append("RESULT: STEP_REJECTED (%d, v2.0.7 needs 60)" % step)
    elif not locked:
        out.append("RESULT: TIMING_REJECTED")
    else:
        out.append("RESULT: CHECKS_PASSED")
    return out

def main():
    host = sys.argv[1] if len(sys.argv) > 1 else "172.31.255.1"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 2369
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.bind((host, port))
    except OSError as e:
        sys.exit("Can't listen on %s:%d (%s). Stop the driver and check eth0's address." % (host, port, e))
    sock.settimeout(1)
    print("Listening on %s:%d for 5 seconds..." % (host, port))
    pkts, end = [], time.monotonic() + 5
    while time.monotonic() < end:
        try:
            pkts.append(sock.recv(2048))
        except socket.timeout:
            pass
    print("\n".join(analyze(pkts)) if pkts else "RESULT: NO_DATA")

if __name__ == "__main__":
    main()
