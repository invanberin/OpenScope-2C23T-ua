"""Симулятор приладу з прошивкою upstream (без протоколу форку) на псевдотерміналі Linux.

Відповідає на VER?, MODE:, KEY:, GEN:..., SCOPE:...; на *IDN? та інші команди форку мовчить; сам шле
$DMM (режим мультиметра), $SCOPE + $WAVE (осцилограф), як прошивка v2026.12.4.
Запуск окремо: python3 sim_upstream.py - друкує шлях порту для openscope_gui.py.
"""
import math
import os
import pty
import threading
import time

DMM = ["AUTO", "DCV", "ACV", "RES", "DIODE", "CAP", "LIVE", "CONT"]
TB = ["50N", "100N", "200N", "500N", "1U", "2U", "5U", "10U", "20U", "50U", "100U", "200U", "500U",
      "1M", "2M", "5M", "10M", "20M", "50M", "100M", "200M", "500M", "1S", "2S", "5S", "10S"]
VDIV = ["20M", "50M", "100M", "200M", "500M", "1V", "2V", "5V", "10V"]


def start():
    master, slave = pty.openpty()
    stop = threading.Event()
    lock = threading.Lock()
    st = {"mode": "DMM", "dmm": "DCV", "tb": 13, "vdiv": [5, 5], "run": 1, "keys": [],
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
