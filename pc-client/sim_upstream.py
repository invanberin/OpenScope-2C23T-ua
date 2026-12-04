"""Симулятор приладу з прошивкою upstream (без протоколу форку) на псевдотерміналі Linux.

Відповідає на VER?, MODE:, KEY:, GEN:..., SCOPE:..., SHOT; на *IDN? та інші команди форку мовчить; сам шле
$DMM (режим мультиметра), $SCOPE + $WAVE (осцилограф), як прошивка v2026.12.4.
Запуск окремо: python3 sim_upstream.py - друкує шлях порту для openscope_gui.py.
"""
import math
import os
import pty
import struct
import threading
import time

DMM = ["AUTO", "DCV", "ACV", "RES", "DIODE", "CAP", "LIVE", "CONT"]
TB = ["50N", "100N", "200N", "500N", "1U", "2U", "5U", "10U", "20U", "50U", "100U", "200U", "500U",
      "1M", "2M", "5M", "10M", "20M", "50M", "100M", "200M", "500M", "1S", "2S", "5S", "10S"]
VDIV = ["20M", "50M", "100M", "200M", "500M", "1V", "2V", "5V", "10V"]


def bmp565(w=320, h=240):
    """BMP як у прошивці upstream (src/screenshot.c): 66 Б заголовка, RGB565 BI_BITFIELDS, знизу вгору."""
    size = w * h * 2
    head = (b"BM" + struct.pack("<IIIIiiHHIIiiII", 66 + size, 0, 66, 40, w, h, 1, 16, 3, size, 2835, 2835, 0, 0)
            + struct.pack("<III", 0xF800, 0x07E0, 0x001F))
    rows = []
    for row in range(h):
        y = h - 1 - row
        px = []
        for x in range(w):
            r, g, b = (x * 31 // w, y * 63 // h, 31 if 100 < x < 220 and 80 < y < 160 else 4)
            px.append(r << 11 | g << 5 | b)
        rows.append(struct.pack("<%dH" % w, *px))
    return head + b"".join(rows)


def start(disk=None):
    """disk - тека, що вдає диск приладу: SHOT пише туди IMG_NN.BMP."""
    master, slave = pty.openpty()
    stop = threading.Event()
    lock = threading.Lock()
    st = {"disk": disk, "mode": "DMM", "dmm": "DCV", "tb": 13, "vdiv": [5, 5], "run": 1, "keys": [],
          "gen": [0, 1000, 0, 10], "duty": 50, "n": 0, "cmds": []}

    def send(text):
        with lock:
            os.write(master, text.encode("ascii") + b"\r\n")

    def gen_state():
        g = st["gen"]
        send("$GEN,%d,%d,%d,%d" % tuple(g))

    def reader():
        buf = b""
        while not stop.is_set():
            try:
                chunk = os.read(master, 256)
            except OSError:
                return
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                cmd = line.decode().strip()
                st["cmds"].append(cmd)
                if cmd == "VER?":
                    send("$VER,v2026.12.4,HW4.0")
                elif cmd.startswith("MODE:"):
                    arg = cmd[5:]
                    if arg in ("DMM", "SCOPE", "GEN"):
                        st["mode"] = arg
                    elif arg in DMM:
                        st["mode"], st["dmm"] = "DMM", arg
                    send("$MODE," + st["mode"])
                elif cmd == "SHOT":
                    dk = st["disk"]
                    if dk and os.path.isdir(dk):
                        n = 1
                        while os.path.exists(os.path.join(dk, "IMG_%02d.BMP" % n)):
                            n += 1
                        with open(os.path.join(dk, "IMG_%02d.BMP" % n), "wb") as f:
                            f.write(bmp565())
                        send("$SHOT,OK")
                    else:
                        send("$SHOT,ERR,NOFS")
                elif cmd.startswith("KEY:"):
                    st["keys"].append(cmd[4:])
                elif cmd == "GEN:?":
                    gen_state()
                elif cmd == "GEN:DUTY:?":
                    send("$DUTY,%d" % st["duty"])
                elif cmd.startswith("GEN:"):
                    a = cmd[4:]
                    if a == "RUN":
                        st["gen"][0] = 1
                    elif a == "STOP":
                        st["gen"][0] = 0
                    elif a.startswith("FREQ:"):
                        st["gen"][1] = int(a[5:])
                    elif a.startswith("WAVE:"):
                        st["gen"][2] = int(a[5:])
                    elif a.startswith("AMP:"):
                        st["gen"][3] = int(a[4:])
                    elif a.startswith("DUTY:"):
                        st["duty"] = int(a[5:])
                        gen_state()
                        send("$DUTY,%d" % st["duty"])
                        continue
                    gen_state()
                elif cmd == "SCOPE:RUN":
                    st["run"] = 1
                elif cmd == "SCOPE:STOP":
                    st["run"] = 0
                elif cmd.startswith("SCOPE:TB:"):
                    st["tb"] = max(0, min(len(TB) - 1, st["tb"] + (1 if cmd[-1] == "+" else -1)))
                elif cmd.startswith("SCOPE:CH") and cmd[9:10] == ":":
                    ch = int(cmd[8]) - 1
                    st["vdiv"][ch] = max(0, min(len(VDIV) - 1, st["vdiv"][ch] + (1 if cmd[-1] == "+" else -1)))
                # *IDN?, STATE?, DMM? ... - протоколу форку тут немає: тиша

    def talker():
        while not stop.is_set():
            st["n"] += 1
            n = st["n"]
            if st["mode"] == "DMM":
                send("$DMM,%s,%.3f,V,OK" % (st["dmm"], 4.985 + 0.05 * math.sin(n / 5)))
                time.sleep(0.3)
            elif st["mode"] == "SCOPE":
                send("$SCOPE,%s,%s,%s,1000,2900,0,0,%d,1,1" % (TB[st["tb"]], VDIV[st["vdiv"][0]],
                                                             VDIV[st["vdiv"][1]], st["run"]))
                w1 = "".join("%02X" % int(128 + 100 * math.sin(i / 25 * 2 * math.pi / 4 + n / 3)) for i in range(300))
                w2 = "".join("%02X" % (128 + (40 if (i // 37) % 2 else -40)) for i in range(300))
                send("$WAVE,1," + w1)
                send("$WAVE,2," + w2)
                time.sleep(0.1)
            else:
                time.sleep(0.2)

    for fn in (reader, talker):
        threading.Thread(target=fn, daemon=True).start()
    return os.ttyname(slave), stop, (master, slave, st)


if __name__ == "__main__":
    path, stop, _ = start()
    print("Симулятор upstream на", path, "- Ctrl+C для виходу")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        stop.set()
