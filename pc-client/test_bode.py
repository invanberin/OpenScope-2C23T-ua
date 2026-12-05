"""Перевірка bode.py на синтетичних сигналах: RC-фільтр нижніх частот, частота зрізу 1 кГц."""
import math
import os
import tempfile

import bode as B
import openscope_link as L

assert B.tb_ns("2US") == 2000.0 and B.tb_ns("50NS") == 50.0 and B.tb_ns("10MS") == 1e7
fs = B.frequencies(10, 100000, 10)
assert fs[0] == 10 and fs[-1] == 100000 and len(fs) == 41 and fs == sorted(set(fs))
assert B.frequencies(100, 10, 1) == [10, 100]

for f in (5, 50, 1000, 20000, 200000):
    i, spp = B.pick_timebase(f)
    assert i is not None and spp >= B.MIN_SPP
    assert 2048 * B.sample_ns(i) * 1e-9 * f >= B.MIN_PERIODS
    if i > 0 and B.sample_ns(i - 1) >= B.MIN_SAMPLE_NS:
        assert 2048 * B.sample_ns(i - 1) * 1e-9 * f < B.MIN_PERIODS     # швидшої розгортки не вистачило б
assert B.pick_timebase(5e7) == (None, None)


def rc(f, fc=1000.0):
    return 1 / math.sqrt(1 + (f / fc) ** 2), -math.atan(f / fc)


pts = []
for f in B.frequencies(100, 20000, 6):
    i, _ = B.pick_timebase(f)
    per = B.sample_ns(i)
    g, ph = rc(f)
    f_real = f * 1.004                                   # генератор трохи «бреше»
    w = 2 * math.pi * f_real * per * 1e-9
    ch1 = [1.0 + 1.0 * math.sin(w * k + 0.3) for k in range(2048)]       # 0...2 В, як вихід генератора
    ch2 = [1.0 + g * math.sin(w * k + 0.3 + ph) for k in range(2048)]
    p = B.point(ch1, ch2, per, f)
    assert abs(p["a_in"] - 1.0) < 0.01, (f, p)
    assert abs(p["gain_db"] - 20 * math.log10(g)) < 0.1, (f, p, 20 * math.log10(g))
    assert abs(p["phase_deg"] - math.degrees(ph)) < 1.5, (f, p, math.degrees(ph))
    pts.append(p)
fc = B.corner(pts)
assert fc and abs(fc - 1000) / 1000 < 0.08, fc

# −3 дБ від найбільшого підсилення: фільтр верхніх частот (росте) і з невеликим підйомом на початку
hp = [{"freq": f, "gain_db": 20 * math.log10((f / 1000) / math.sqrt(1 + (f / 1000) ** 2)), "phase_deg": 0,
       "a_in": 1, "a_out": 1} for f in B.frequencies(50, 50000, 10)]
fh = B.corner(hp)
assert fh and abs(fh - 1000) / 1000 < 0.05, fh
bump = [dict(q) for q in pts]
bump[1]["gain_db"] += 0.5                               # невеликий підйом не має зсунути зріз сильно
assert abs(B.corner(bump) - fc) / fc < 0.15, (B.corner(bump), fc)
assert B.corner([{"freq": 1, "gain_db": 0.0}, {"freq": 10, "gain_db": -1.0}]) is None

assert B.wrap_deg(190) == -170 and B.wrap_deg(-190) == 170
assert B.point([0.0] * 2048, [0.0] * 2048, 1000, 1000)["gain_db"] is None

# автопідбір В/под: 1 В/под (індекс 5), розмах 10 В - зашкалює; розмах 0,1 В - замалий
assert B.better_vdiv(5, 1000, -5, 5, False) == 6
assert B.better_vdiv(5, 1000, 0, 4, True) == 6
assert B.better_vdiv(5, 1000, 0, 4, False) is None
j = B.better_vdiv(5, 1000, 0, 0.1, False)
assert j is not None and j < 5 and 0.1 * 1000 / L.VDIV_BASE_MV[j] <= 6
assert B.better_vdiv(L.VDIV_BASE_MV.index(10000), 10000, -50, 50, True) is None

tmp = os.path.join(tempfile.mkdtemp(), "bode.csv")
B.save_csv(tmp, pts, "RC 1 кГц")
lines = open(tmp, encoding="utf-8").read().splitlines()
assert lines[1] == "freq_hz,gain_db,phase_deg,in_amp_v,out_amp_v" and len(lines) == len(pts) + 2
print("bode test OK: зріз %.0f Гц" % fc)
