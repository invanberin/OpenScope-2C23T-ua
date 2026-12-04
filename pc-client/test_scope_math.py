"""Перевірка scope_math: курсори, БПФ, рівні спектра, піки, THD, усереднення."""
import cmath
import math
import random

import scope_math as S


def close(a, b, tol):
    return abs(a - b) <= tol


# --- курсори
v = [0.0, 1.0, 3.0]
assert S.value_at(v, 0.5) == 0.5 and S.value_at(v, 1.25) == 1.5 and S.value_at(v, 2) == 3.0
assert S.value_at(v, -0.1) is None and S.value_at(v, 2.1) is None and S.value_at([], 0) is None
# 300 точок вікна з 874-ї, тригер на 1024-й, 800 нс на точку: середина сітки - точка 1023.5
c = S.time_cursors([0.5, 1.0], 874, 300, 800, trig=1024)
assert close(c["pos"][0], 1023.5, 1e-9) and close(c["t"][0], -0.5 * 800e-9, 1e-15)
assert close(c["dt"], 149.5 * 800e-9, 1e-12) and close(c["freq"], 1 / (149.5 * 800e-9), 1e-3)
assert S.time_cursors([0.3, 0.3], 0, 300, 800)["freq"] == 0.0
assert close(S.time_at(10, 1000), 10e-6, 1e-15)                 # без тригера - від першої точки

# --- БПФ збігається з прямим ДПФ
random.seed(1)
x = [random.uniform(-1, 1) for _ in range(64)]
X = S.fft(x)
for k in (0, 1, 5, 31, 63):
    ref = sum(x[n] * cmath.exp(-2j * math.pi * k * n / 64) for n in range(64))
    assert abs(X[k] - ref) < 1e-9
try:
    S.fft([0.0] * 6)
    raise SystemExit("non power of two accepted")
except ValueError:
    pass


def sine(n, period_ns, f, amp, dc=0.0, phase=0.3, h2=0.0):
    t = period_ns * 1e-9
    return [dc + amp * math.sin(2 * math.pi * f * i * t + phase) + h2 * amp * math.sin(4 * math.pi * f * i * t)
            for i in range(n)]


def check_paths(fn):
    """Перевірити і з numpy, і на чистому Python."""
    saved = S._np
    try:
        fn()
        S._np = None
        fn()
    finally:
        S._np = saved


def t_levels():
    # 1 мкс на точку (1 МВиб/с), 2048 точок: бін 488.28 Гц; синус 1 В амплітуди = 0.7071 В RMS
    per = 1000
    df = 1e6 / 2048
    on_bin = sine(2048, per, 41 * df, 1.0, dc=0.5)
    sp = S.spectrum(on_bin, per, "Ганна")
    assert sp["n"] == 2048 and close(sp["df"], df, 1e-9) and close(sp["dc"], 0.5, 1e-3)
    assert sp["rms"][0] == 0.0
    assert close(sp["rms"][41], 1 / math.sqrt(2), 1e-6), sp["rms"][41]
    p = S.peaks(sp, 3)
    assert close(p[0][0], 41 * df, 1e-6 * df) and close(p[0][2], 1 / math.sqrt(2), 1e-3)
    # між бінами: Flat-top тримає амплітуду, частота уточнюється параболою
    off = sine(2048, per, 41.37 * df, 1.0)
    pf = S.peaks(S.spectrum(off, per, "Flat-top"), 1)[0]
    assert close(pf[2], 1 / math.sqrt(2), 0.005), pf
    assert close(pf[0], 41.37 * df, 0.01 * df), pf
    ph = S.peaks(S.spectrum(off, per, "Ганна"), 1)[0]
    assert close(ph[0], 41.37 * df, 0.01 * df), ph
    # неціла кількість періодів зі зсувом: перші біни не «світяться» залишком зсуву
    for name in ("Ганна", "Блекмана-Гарріса", "Flat-top"):
        sp_off = S.spectrum(sine(2048, per, 40.3 * df, 1.0, dc=0.4), per, name)
        assert max(S.dbv(v) for v in sp_off["rms"][1:5]) < -80, name
        assert close(sp_off["dc"], 0.4, 0.02) and len(S.peaks(sp_off, 5)) == 1, S.peaks(sp_off, 5)
    # 300 точок (старі прошивки) доповнюються нулями до 512
    sp300 = S.spectrum(sine(300, per, 20000, 1.0), per, "Flat-top")
    assert len(sp300["rms"]) == 257 and close(S.peaks(sp300, 1)[0][2], 1 / math.sqrt(2), 0.01)
    assert S.spectrum([0.0] * 8, per) is None and S.spectrum(on_bin, 0) is None
    # THD: друга гармоніка 10 % від основної
    s = S.spectrum(sine(2048, per, 41 * df, 1.0, h2=0.1), per, "Блекмана-Гарріса")
    assert close(S.thd(s, 41 * df), 0.1, 0.002), S.thd(s, 41 * df)
    assert S.thd(s, 0.0) is None


check_paths(t_levels)
assert close(S.dbv(1.0), 0.0, 1e-12) and close(S.dbv(0.1), -20.0, 1e-9) and S.dbv(0) == -180.0

# --- усереднення і утримання максимуму
spec = lambda vals, df=10.0: {"rms": list(vals), "df": df, "freqs": [], "dc": 0.0, "n": 8}
acc = S.SpectrumAccumulator()
assert acc.add(spec([0, 3, 4]))["rms"] == [0, 3, 4]
acc.set_mode("Усереднення 8")
acc.add(spec([0, 3, 0]))
out = acc.add(spec([0, 4, 0]))
assert close(out["rms"][1], math.sqrt((9 + 16) / 2), 1e-12) and acc.frames_used() == 2
for _ in range(10):
    out = acc.add(spec([0, 1, 0]))
assert acc.frames_used() == 8 and close(out["rms"][1], 1.0, 1e-9)
out = acc.add(spec([0, 5, 0], df=20.0))                          # інший крок частоти - заново
assert acc.frames_used() == 1 and close(out["rms"][1], 5.0, 1e-12)
acc.set_mode("Утримання макс.")
acc.add(spec([1, 5, 0]))
out = acc.add(spec([2, 1, 0]))
assert out["rms"] == [2, 5, 0]
acc.reset()
assert acc.add(spec([0, 1, 0]))["rms"] == [0, 1, 0]
# --- автовимірювання з усього буфера
sq = [1.0 if (i % 200) < 50 else 0.0 for i in range(2048)]           # 25 %, період 200 точок
r = S.pulse(sq, 100.0)
assert close(r["period_ns"], 20000, 1e-9) and close(r["duty"], 25.0, 1e-9)
assert close(r["width_pos_ns"], 5000, 1e-9) and close(r["width_neg_ns"], 15000, 1e-9)
assert r["rise_lim"] and r["fall_lim"] and r["rise_ns"] == 200.0        # фронт у 1 відлік: «< 2 відліки»
assert r["top"] == 1.0 and r["base"] == 0.0 and r["overshoot"] == 0.0
ramp = [(min((i % 200) / 10, 1.0) if i % 200 < 100 else max(1 - ((i % 200) - 100) / 20, 0.0)) for i in range(2048)]
r = S.pulse(ramp, 100.0)
assert close(r["rise_ns"], 800, 1e-6) and close(r["fall_ns"], 1600, 1e-6) and not r["rise_lim"]
assert close(r["duty"], 52.5, 1e-6)
ov = [(1.2 if (i % 200) in (0, 1) else 1.0 if (i % 200) < 100 else 0.0) for i in range(2048)]
r = S.pulse(ov, 100.0)
assert close(r["overshoot"], 20.0, 1e-6) and r["top"] == 1.0              # рівень «верх» - плато, не викид
sn = [math.sin(2 * math.pi * i / 256) for i in range(2048)]
r = S.pulse(sn, 100.0)
assert close(r["period_ns"], 25600, 1e-6) and close(r["duty"], 50.0, 0.5) and close(r["ac_rms"], 0.7071, 1e-3)
assert r["top"] == max(sn) and r["overshoot"] == 0.0                       # синус: без плато - максимум
flat = S.pulse([0.5] * 2048, 100.0)
assert flat["period_ns"] is None and flat["duty"] is None and flat["ac_rms"] == 0.0
noise = S.pulse([0.0, 0.004] * 1024, 100.0, min_span=0.01)                 # розмах менший за поріг - шум
assert noise["period_ns"] is None
assert S.pulse([1.0] * 4, 100.0) is None

print("scope math test OK (numpy %s)" % ("є" if S._np is not None else "немає"))
