"""Перевірка обмеженого режиму для прошивки upstream: розбір рядків і робота із симулятором."""
import sys
import time

import openscope_link as L
import upstream_link as U

# --- підписи
assert U.timebase_ns("1M") == 1e6 and U.timebase_ns("500N") == 500 and U.timebase_ns("2S") == 2e9
assert U.timebase_ns("10U") == 1e4 and U.timebase_ns("x") is None
assert U.vdiv_mv("500M") == 500 and U.vdiv_mv("2V") == 2000 and U.vdiv_mv("100V") == 100000
assert U.vdiv_mv("") is None


# --- розбір рядків без порту
class Quiet:
    in_waiting = 0

    def __init__(self):
        self.sent = []

    def read(self, n):
        return b""

    def write(self, data):
        self.sent.append(data)


d = U.UpstreamDevice(None, ser=Quiet())
assert d.dmm() == {"mode": 0, "value": "", "unit": "", "real": False}
d.feed("$DMM,ACMA,12.34,mA,OK")
assert d.dmm() == {"mode": 11, "value": "12.34", "unit": "mA", "real": True}
d.feed("$DMM,TEMPF,,DEGF,HOLD")
assert d.dmm()["mode"] == 13 and not d.dmm()["real"]
d.feed("$SCOPE,1M,500M,2V,1000,2900,0,0,1,1,0")
d.feed("$WAVE,1," + "80" * 150 + "FF" * 150)
s = d.scope()
assert s["valid"] and s["count"] == 300 and s["period_ns"] == 40000 and s["upstream"]
c1, c2 = s["channels"]
assert c1["enabled"] and not c2["enabled"] and c1["vdiv_mv"] == 500 and c1["dev_freq"] == 1000
assert c1["dev_vpp_mv"] == 2900 and len(c1["volts"]) == 300 and c1["volts"][0] == 0.0
assert abs(c1["volts"][-1] - 127 * 500 / L.COUNTS_PER_DIV / 1000) < 1e-9
f0 = s["frame"]
d.feed("$WAVE,1," + "80" * 300)
assert d.scope()["frame"] == f0 + 1
# пошкоджений рядок (зіпсований байт, обрізаний кінець) - пропускається, а не валить зв'язок
d.feed("$WAVE,1,8G" + "80" * 299)
d.feed("$WAVE,")
d.feed("$GEN,1,5x00,13")
assert d.scope()["frame"] == f0 + 1
d.feed("$GEN,1,5000,13,25")
d.feed("$DUTY,30")
d.last_gen_query = time.monotonic()
assert d.gen() == {"running": True, "wave": 13, "freq_hz": 5000, "duty": 30, "amp_v": 2.5, "wave_count": 16}
d.feed("$VER,v2026.12.4,HW4.0")
assert d.version() == "v2026.12.4" and "upstream v2026.12.4" in d.idn()
d.ser.sent.clear()
d.set_gen(True, 13, 5000, 30, 2.5)
assert d.ser.sent == [b"GEN:WAVE:13\r\n", b"GEN:FREQ:5000\r\n", b"GEN:AMP:25\r\n", b"GEN:DUTY:30\r\n",
                      b"GEN:RUN\r\n"]
d.ser.sent.clear()
d.set_gen(True, 13, 6000, 30, 2.5)                       # лише те, що змінилося
assert d.ser.sent == [b"GEN:FREQ:6000\r\n"]
d.ser.sent.clear()
d.set_dmm_mode(3)
d.key("F2_LONG")
d.scope_timebase(-1)
d.scope_vdiv(1, 1)
assert d.ser.sent == [b"MODE:RES\r\n", b"KEY:F2_LONG\r\n", b"SCOPE:TB:-\r\n", b"SCOPE:CH2:+\r\n"]
for fn in (d.scope_all, d.scope_cfg, d.screen, d.log, d.state):
    try:
        fn()
        raise AssertionError(fn)
    except L.LinkError as e:
        assert "upstream" in str(e)
assert not d.caps["scope_cfg"] and L.Device.caps["scope_cfg"]
d.feed("$SHOT,ERR,FULL")
assert d.shot_reply == ["ERR", "FULL"] and d.caps["shot"] and not L.Device.caps["shot"]
d.feed("garbage")                                         # не $ - ігнорується
d.feed("$WAVE,3,00")

# --- із симулятором: наш протокол не відповідає, upstream пізнається
if sys.platform.startswith("linux"):
    import tempfile
    import sim_upstream
    disk = tempfile.mkdtemp(prefix="up_disk_")
    path, stop, (_, _, st) = sim_upstream.start(disk)
    t0 = time.monotonic()
    fork = L.Device(path)
    try:
        fork.idn()
        raise AssertionError("upstream simulator answered *IDN?")
    except L.LinkError:
        pass
    took = time.monotonic() - t0
    assert took < 9, took
    assert fork.saw_upstream
    fork.close()
    up = U.UpstreamDevice(path)
    assert up.identify() == "v2026.12.4"
    time.sleep(0.5)
    m = up.dmm()
    assert m["real"] and m["mode"] == 1 and m["unit"] == "V"
    up.set_dmm_mode(3)
    time.sleep(0.5)
    assert up.dmm()["mode"] == 3
    up.set_mode("SCOPE")
    time.sleep(0.5)
    sc = up.scope()
    assert sc["valid"] and sc["timebase"] == "1M" and len(sc["channels"][1]["volts"]) == 300
    up.scope_timebase(1)
    time.sleep(0.4)
    assert up.scope()["timebase"] == "2M"
    up.set_gen(True, 0, 12345, 50, 1.5)
    time.sleep(0.3)
    up.last_gen_query = 0
    g = up.gen()
    time.sleep(0.2)
    g = up.gen()
    assert g["running"] and g["freq_hz"] == 12345 and g["amp_v"] == 1.5, g
    up.key("MENU")
    time.sleep(0.2)
    assert "MENU" in st["keys"]
    before = U.shot_files([disk])
    assert up.shot() is None
    after = U.shot_files([disk])
    new = [p for p in after if p not in before]
    assert len(new) == 1 and new[0].endswith("IMG_01.BMP") and after[new[0]] == 66 + 320 * 240 * 2
    st["disk"] = None
    assert up.shot() == "диск приладу не читається"
    up.close()
    stop.set()
    print("upstream: розбір, команди, симулятор - OK (пізнавання %.1f с)" % took)
else:
    print("upstream: розбір і команди - OK (симулятор лише в Linux)")
