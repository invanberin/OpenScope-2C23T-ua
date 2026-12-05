"""Simulated OpenScope device on a pseudo-terminal, for testing the client."""
import os, pty, threading, struct, math
MUTE = threading.Event()   # while set the simulated device stays silent

TB_NS = [50, 100, 200, 500, 1e3, 2e3, 5e3, 1e4, 2e4, 5e4, 1e5, 2e5, 5e5, 1e6, 2e6, 5e6, 1e7, 2e7, 5e7,
         1e8, 2e8, 5e8, 1e9, 2e9, 5e9, 1e10]
VDIV_MV = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000]


RC_FC = 1 / (2 * math.pi * 1e3 * 100e-9)   # RC між CH1 і CH2 у симуляторі: 1 кОм і 100 нФ, як у кроці П18 (~1,59 кГц)


def gen_capture(state):
    """SCOPE:ALL? з виходом генератора на CH1: прямокутник (форма 1) або синус, 0...амплітуда,
    фронт ~3 % періоду; розгортка й В/под - з налаштувань осцилографа."""
    run, wave, freq, duty, amp10 = state["gen"]
    cfg = state["cfg"]
    period_ns = int(TB_NS[cfg[0]] / 25)
    vdiv = VDIV_MV[cfg[8]]
    amp = amp10 / 10.0
    per = 1e9 / max(freq, 1)
    edge = per * 0.03
    v1 = []
    for i in range(2048):
        t = (i * period_ns) % per
        if wave == 1:
            hi = per * duty / 100.0
            if t < edge:
                v = amp * t / edge
            elif t < hi:
                v = amp
            elif t < hi + edge:
                v = amp * (1 - (t - hi) / edge)
            else:
                v = 0.0
        else:
            v = amp / 2 * (1 + math.sin(2 * math.pi * t / per))
        v1.append(v)
    # CH2 - вихід RC-фільтра нижніх частот (зріз RC_FC) на виході генератора: для перевірки АЧХ (синус)
    vdiv2 = VDIV_MV[cfg[13]]
    g = 1 / math.sqrt(1 + (freq / RC_FC) ** 2)
    ph = -math.atan(freq / RC_FC)
    v2 = [amp / 2 * (1 + g * math.sin(2 * math.pi * ((i * period_ns) % per) / per + ph)) if wave != 1 else 0.0
          for i in range(2048)]

    def counts(vals, vd, dc):
        if not dc:                                   # AC: без постійної складової (до обмеження АЦП)
            m = sum(vals) / len(vals)
            vals = [x - m for x in vals]
        kk = 20000.0 / 754.0 / vd * 1000.0           # відліків на вольт
        return bytearray(max(0, min(255, int(round(128 + x * kk)))) for x in vals)

    c1, c2 = counts(v1, vdiv, cfg[9]), counts(v2, vdiv2, cfg[14])
    head = "BIN,SCOPEALL,4096,1,0,2048,%d,7,1,%d,%d,1,%d,%d,%d,%d,%d,%d,874,300,1024\n" % (
        period_ns, vdiv, cfg[9], vdiv2, cfg[14], min(c1), max(c1), min(c2), max(c2))
    return head.encode() + bytes(c1) + bytes(c2) + b"\n"


def start():
    master, slave = pty.openpty()
    stop = threading.Event()
    state = {"dmm_mode": 0, "cfg": [4, 0, 1, 0, 128, 0, 1, 0, 3, 1, 0, 1, 0, 3, 1, 0],
             "gen": [0, 0, 4000, 50, 33], "n": 0}
    waves = ["SINE", "RECT", "SAW", "HALF", "FULL", "P STEP", "R STEP", "EXP UP", "EXP DN", "DC",
             "MULTI AUD", "SINK PLS", "LORENTZ", "TRIANGLE", "NOISE", "ARBITRARY"]

    def run():
        buf = b""
        while not stop.is_set():
            try:
                chunk = os.read(master, 256)
            except OSError:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                cmd = line.decode().strip().upper()
                if MUTE.is_set():
                    continue
                if cmd == "*IDN?":
                    out = b"F2C23T,OpenScope-USB-2,HW4.0\n"
                elif cmd == "STATE?":
                    out = b"STATE,1,0,%d,0\n" % state["dmm_mode"]
                elif cmd == "DMM?":
                    state["n"] += 1
                    out = b"DMM,%d,%.3f,V,1\n" % (state["dmm_mode"], 4.985 + 0.05 * math.sin(state["n"] / 5))
                elif cmd.startswith("DMM:MODE "):
                    state["dmm_mode"] = int(cmd[9:]); out = b"OK\n"
                elif cmd.startswith("KEY "):
                    out = b"OK\n"
                elif cmd == "SCREEN?":
                    px = b"".join(struct.pack("<H", (i * 13) & 0xFFFF) for i in range(320 * 240))
                    out = b"BIN,SCREEN,153600,320,240,RGB565LE\n" + px + b"\n"
                elif cmd == "DIAG?":
                    out = b"DIAG,3,1,2,0,0,0,0,0,0,240000,550,113,205,470\n"
                elif cmd == "SCOPECFG?":
                    out = ("SCOPECFG," + ",".join(map(str, state["cfg"])) + ",1,26,9\n").encode()
                elif cmd.startswith("SCOPECFG "):
                    state["cfg"] = [int(x) for x in cmd[9:].split(",")]
                    out = b"OK\n"
                elif cmd == "SCOPE?":
                    c1 = bytes(int(128 + 100 * math.sin(i / 20)) for i in range(300))
                    c2 = bytes(128 for _ in range(300))
                    out = b"BIN,SCOPE,600,1,0,300,800,7,1,1000,1,0,500,1\n" + c1 + c2 + b"\n"
                elif cmd == "SCOPE:ALL?":
                    if state["gen"][0]:            # генератор увімкнено: на CH1 - його вихід (петля щупом)
                        out = gen_capture(state)
                    else:
                        c1 = bytes(int(128 + 100 * math.sin(i / 20)) for i in range(2048))
                        c2 = bytes(int(128 + 40 * (1 if (i // 37) % 2 else -1)) for i in range(2048))
                        out = (b"BIN,SCOPEALL,4096,1,0,2048,800,7,1,1000,1,1,500,1,28,228,88,168,874,300,1024\n"
                               + c1 + c2 + b"\n")
                elif cmd == "VER?":
                    out = b"VER,v2026.12.4-u2.0\n"
                elif cmd == "SETTINGS?":
                    out = b"SETTINGS,1,2,0,0,1,1,0\n"
                elif cmd == "LOG?":
                    state["n"] += 1
                    t = 1000 * state["n"]
                    recs = [(t, 2, (1 << 9) | (20 << 18)), (t + 30, 3, 1 << 9), (t + 30, 4, 1 << 9),
                            (t + 31, 8, (4 << 16) | (0 << 8) | 3), (t + 150, 6, 214), (t + 200, 3, 0)]
                    body = b"".join(struct.pack("<II", ms, (k << 24) | d) for ms, k, d in recs)
                    out = (b"BIN,LOG,%d,%d,%d,0,128\n" % (len(body), len(recs), t + 250)) + body + b"\n"
                elif cmd == "GEN?":
                    out = ("GEN," + ",".join(map(str, state["gen"])) + ",16\n").encode()
                elif cmd == "GEN:WAVES?":
                    out = ("WAVES," + ",".join("%d=%s" % (i, n) for i, n in enumerate(waves) if i != 7) + "\n").encode()
                elif cmd.startswith("GEN "):
                    state["gen"] = [int(x) for x in cmd[4:].split(",")]
                    out = b"OK\n"
                else:
                    out = b"ERR,UNKNOWN_COMMAND\n"
                os.write(master, out)

    threading.Thread(target=run, daemon=True).start()
    return os.ttyname(slave), stop, slave
