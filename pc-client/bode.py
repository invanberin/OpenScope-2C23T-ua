"""АЧХ і ФЧХ (діаграма Боде) з ПК без Qt: генератор приладу крокує частотою, осцилограф міряє амплітуду й фазу
синуса на вході (CH1) і виході (CH2) схеми. Перевіряється test_bode.py.

Схема: вихід генератора → вхід схеми й щуп CH1; вихід схеми → щуп CH2; земля спільна.
Підсилення = A(CH2) / A(CH1), фаза = φ(CH2) − φ(CH1). Амплітуда й фаза - з дискретного перетворення Фур'є на
частоті сигналу за цілу кількість періодів (постійна складова, тобто зсув 0...амплітуда генератора, не заважає).
"""
import math

import openscope_link as L

SAMPLES = 2048
MIN_PERIODS = 4.0          # стільки періодів має бути в буфері
MIN_SPP = 8.0              # і не менше стільки точок на період
MIN_SAMPLE_NS = 20.0       # АЦП приладу ~50 Мвиб/с: на швидших розгортках точки вже не справжні (не перевірено)
VDIV_IDX_MAX = len(L.VDIV_BASE_MV) - 1


def tb_ns(name):
    """'2US' -> 2000.0 (нс на поділку)."""
    for suf, k in (("NS", 1.0), ("US", 1e3), ("MS", 1e6), ("S", 1e9)):
        if name.endswith(suf):
            return float(name[:-len(suf)]) * k
    raise ValueError(name)


def sample_ns(tb_index):
    """Період вибірки, нс: 25 точок на поділку розгортки (так рахує прошивка)."""
    return tb_ns(L.TIMEBASES[tb_index]) / 25.0


def frequencies(f_start, f_stop, per_decade=10):
    """Логарифмічна сітка цілих частот (генератор приймає цілі герци), без повторів."""
    f_start, f_stop = max(1.0, float(f_start)), max(1.0, float(f_stop))
    if f_stop < f_start:
        f_start, f_stop = f_stop, f_start
    n = max(1, int(round(math.log10(f_stop / f_start) * per_decade)))
    out = []
    for k in range(n + 1):
        f = int(round(f_start * (f_stop / f_start) ** (k / n)))
        if not out or f != out[-1]:
            out.append(f)
    return out


def pick_timebase(freq):
    """Найшвидша розгортка, на якій у буфер влазить MIN_PERIODS періодів (найбільше точок на період).
    Повертає (індекс розгортки, точок на період) або (None, None), якщо частота завелика для приладу."""
    best = None
    for i in range(len(L.TIMEBASES)):
        ps = sample_ns(i)
        if ps >= MIN_SAMPLE_NS and SAMPLES * ps * 1e-9 * freq >= MIN_PERIODS:
            best = i
            break
    if best is None:
        best = len(L.TIMEBASES) - 1
    spp = 1e9 / freq / sample_ns(best)
    if spp < MIN_SPP:
        return None, None
    return best, spp


def tone(volts, period_ns, freq):
    """(амплітуда, фаза в радіанах) синусоїди частоти freq у кадрі - за цілу кількість періодів."""
    n_all = len(volts)
    spp = 1e9 / freq / period_ns
    periods = int(n_all / spp)
    if periods < 1:
        return 0.0, 0.0
    n = int(round(periods * spp))
    n = min(n, n_all)
    w = 2 * math.pi * freq * period_ns * 1e-9
    re = im = 0.0
    for k in range(n):
        re += volts[k] * math.cos(w * k)
        im -= volts[k] * math.sin(w * k)
    return 2.0 * math.hypot(re, im) / n, math.atan2(im, re)


def refine_freq(volts, period_ns, freq, span=0.03, steps=30):
    """Справжня частота генератора поруч із заданою (±span) - за найбільшою амплітудою tone()."""
    best_f, best_a = freq, -1.0
    for k in range(-steps, steps + 1):
        f = freq * (1 + span * k / steps)
        a = tone(volts, period_ns, f)[0]
        if a > best_a:
            best_f, best_a = f, a
    return best_f


def wrap_deg(x):
    return (x + 180.0) % 360.0 - 180.0


def point(ch1, ch2, period_ns, freq, refine=True):
    """Одна точка АЧХ: {'freq', 'a_in', 'a_out', 'gain_db', 'phase_deg'} (gain_db None - вхід замалий)."""
    f = refine_freq(ch1, period_ns, freq) if refine else freq
    a1, p1 = tone(ch1, period_ns, f)
    a2, p2 = tone(ch2, period_ns, f)
    gain = 20 * math.log10(a2 / a1) if a1 > 1e-6 and a2 > 1e-9 else None
    return {"freq": f, "a_in": a1, "a_out": a2, "gain_db": gain,
            "phase_deg": wrap_deg(math.degrees(p2 - p1)) if gain is not None else None}


def better_vdiv(idx, vdiv_mv_now, vmin, vmax, clipped):
    """Новий індекс В/под каналу, щоб синус займав 2-7 поділок із 8; None - поточний годиться."""
    span_div = (vmax - vmin) * 1000.0 / vdiv_mv_now if vdiv_mv_now else 0
    if clipped or span_div > 7.0:
        return idx + 1 if idx < VDIV_IDX_MAX else None
    if span_div < 2.0 and idx > 0:
        # найменша поділка, з якою розмах ще ≤ 6 поділок
        for j in range(idx - 1, -1, -1):
            if (vmax - vmin) * 1000.0 / L.VDIV_BASE_MV[j] > 6.0:
                return j + 1 if j + 1 < idx else None
        return 0
    return None


def corner(points, level_db=-3.0):
    """Частота, де підсилення на level_db нижче за найбільше (лінійна інтерполяція в логарифмі частоти):
    спершу праворуч від максимуму (фільтр нижніх частот, верхній зріз смуги), а якщо там немає - ліворуч
    (фільтр верхніх частот). None - не перетинає."""
    pts = [p for p in points if p["gain_db"] is not None]
    if len(pts) < 2:
        return None
    top = max(range(len(pts)), key=lambda k: pts[k]["gain_db"])
    ref = pts[top]["gain_db"] + level_db

    def cross(a, b):
        if (a["gain_db"] - ref) * (b["gain_db"] - ref) <= 0 and a["gain_db"] != b["gain_db"]:
            t = (ref - a["gain_db"]) / (b["gain_db"] - a["gain_db"])
            return 10 ** (math.log10(a["freq"]) + t * (math.log10(b["freq"]) - math.log10(a["freq"])))
        return None

    for k in range(top, len(pts) - 1):
        f = cross(pts[k], pts[k + 1])
        if f:
            return f
    for k in range(top, 0, -1):
        f = cross(pts[k - 1], pts[k])
        if f:
            return f
    return None


def save_csv(path, points, note=""):
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("# 2C23T Control: frequency response, CH1 = input, CH2 = output%s\n" % (("; " + note) if note else ""))
        f.write("freq_hz,gain_db,phase_deg,in_amp_v,out_amp_v\n")
        for p in points:
            f.write("%.6g,%s,%s,%.5g,%.5g\n" % (p["freq"], "" if p["gain_db"] is None else "%.3f" % p["gain_db"],
                                                "" if p["phase_deg"] is None else "%.2f" % p["phase_deg"],
                                                p["a_in"], p["a_out"]))
