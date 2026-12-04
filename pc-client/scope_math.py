"""Обчислення осцилографа на ПК без Qt: курсори і спектр (FFT). Перевіряється test_scope_math.py.

Спектр рахується з усього буфера захоплення (2048 точок, прошивка u10+), а не з 300 точок екрана
приладу: роздільність по частоті - частота вибірок / 2048. Якщо встановлено numpy, FFT рахує він,
інакше - власне БПФ на чистому Python (2048 точок - кілька десятків мілісекунд).
"""
import cmath
import math
from collections import deque

try:
    import numpy as _np
except ImportError:                                 # numpy необов'язковий
    _np = None


# ------------------------------------------------------------------ курсори
def value_at(volts, pos):
    """Значення в дробовій позиції pos (номер точки), з лінійною інтерполяцією; None поза даними."""
    n = len(volts)
    if n == 0 or pos < 0 or pos > n - 1:
        return None
    i = int(pos)
    if i >= n - 1:
        return volts[-1]
    f = pos - i
    return volts[i] + (volts[i + 1] - volts[i]) * f


def sample_pos(frac, start, count):
    """Номер точки буфера під часткою frac (0..1) ширини сітки, коли показано count точок від start."""
    return start + frac * (count - 1)


def time_at(pos, period_ns, trig=None):
    """Час точки pos у секундах: від тригера, якщо його номер відомий, інакше від першої точки."""
    return (pos - (trig if trig is not None else 0)) * period_ns * 1e-9


def time_cursors(fracs, start, count, period_ns, trig=None):
    """Курсори часу: {'t': [t1, t2], 'pos': [p1, p2], 'dt': t2-t1, 'freq': 1/|dt| або 0}."""
    pos = [sample_pos(f, start, count) for f in fracs]
    t = [time_at(p, period_ns, trig) for p in pos]
    dt = t[1] - t[0]
    return {"t": t, "pos": pos, "dt": dt, "freq": (1.0 / abs(dt)) if dt else 0.0}


# ------------------------------------------------------------------ вікна
def _cosine_window(coeffs):
    def make(n):
        return [sum(((-1) ** k) * a * math.cos(2 * math.pi * k * i / n) for k, a in enumerate(coeffs))
                for i in range(n)]
    return make


# Назва -> функція, що дає n коефіцієнтів (періодичні вікна, як для ДПФ).
WINDOWS = {
    "Ганна": _cosine_window([0.5, 0.5]),
    "Блекмана-Гарріса": _cosine_window([0.35875, 0.48829, 0.14128, 0.01168]),
    "Flat-top": _cosine_window([0.21557895, 0.41663158, 0.277263158, 0.083578947, 0.006947368]),
    "Прямокутне": lambda n: [1.0] * n,
}
WINDOW_HINTS = {
    "Ганна": "загального призначення",
    "Блекмана-Гарріса": "слабкі гармоніки поруч із сильним сигналом",
    "Flat-top": "точна амплітуда піка, ширші піки",
    "Прямокутне": "без вікна: лише для цілої кількості періодів",
}

# Половина ширини головної пелюстки в бінах: у цих межах рахується центр піка.
LOBE_BINS = {"Ганна": 2, "Блекмана-Гарріса": 4, "Flat-top": 5, "Прямокутне": 1}

_window_cache = {}


def window(name, n):
    key = (name, n)
    if key not in _window_cache:
        _window_cache[key] = WINDOWS[name](n)
    return _window_cache[key]


# ------------------------------------------------------------------ БПФ
def fft(x):
    """Комплексне ДПФ довжини 2^k (ітеративне БПФ за основою 2)."""
    n = len(x)
    if n & (n - 1):
        raise ValueError("length must be a power of two")
    a = [complex(v) for v in x]
    j = 0
    for i in range(1, n):                           # перестановка з оберненими бітами
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j |= bit
        if i < j:
            a[i], a[j] = a[j], a[i]
    size = 2
    while size <= n:
        half = size // 2
        step = cmath.exp(-2j * math.pi / size)
        tw = [1 + 0j]
        for _ in range(half - 1):
            tw.append(tw[-1] * step)
        for start in range(0, n, size):
            for k in range(half):
                u = a[start + k]
                v = a[start + k + half] * tw[k]
                a[start + k] = u + v
                a[start + k + half] = u - v
        size *= 2
    return a


def _next_pow2(n):
    p = 1
    while p < n:
        p *= 2
    return p


def spectrum(volts, period_ns, window_name="Ганна"):
    """Односторонній спектр амплітуд у вольтах RMS на бін.

    Сталий зсув віднімається до FFT і повертається окремо (dc - звичайне середнє), щоб не закривав
    сигнал. Віднімається середнє, зважене вікном: тоді й при неповній кількості періодів у буфері
    залишок зсуву не просочується в перші біни.
    Довжина доповнюється нулями до степеня двійки. Синус амплітудою A дає в піку A/√2 (для вікна
    Flat-top - точно, для інших - з похибкою «гребеня» між бінами).
    Повертає {'freqs', 'rms', 'df', 'dc', 'n'} або None, якщо точок замало.
    """
    n = len(volts)
    if n < 16 or not period_ns:
        return None
    dc = sum(volts) / n
    w = window(window_name, n)
    s1 = sum(w)
    centre = sum(v * wi for v, wi in zip(volts, w)) / s1
    xs = [(v - centre) * wi for v, wi in zip(volts, w)]
    nfft = _next_pow2(n)
    xs += [0.0] * (nfft - n)
    if _np is not None:
        mags = [float(m) for m in _np.abs(_np.fft.rfft(_np.asarray(xs)))]
    else:
        mags = [abs(c) for c in fft(xs)[:nfft // 2 + 1]]
    k = math.sqrt(2.0) / s1
    rms = [m * k for m in mags]
    rms[0] = 0.0                                    # DC прибрано, показується окремо
    fs = 1e9 / period_ns
    df = fs / nfft
    return {"freqs": [i * df for i in range(len(rms))], "rms": rms, "df": df, "dc": dc, "n": n,
            "window": window_name}


def dbv(rms):
    """Вольти RMS -> дБВ (0 дБВ = 1 В RMS)."""
    return 20.0 * math.log10(max(rms, 1e-9))


def peaks(spec, count=5, min_db=-80.0, guard_bins=4):
    """Найвищі піки: [(частота, дБВ, В RMS)].

    Частота - центр потужності в межах головної пелюстки вікна (похибка - тисячні частки біна);
    для прямокутного вікна - парабола за трьома бінами в дБ. Сусідні піки ближче за guard_bins
    бінів (або ширину пелюстки) не дублюються.
    """
    half = LOBE_BINS.get(spec.get("window"), 1)
    guard_bins = max(guard_bins, half + 1)
    rms = spec["rms"]
    db = [dbv(v) for v in rms]
    cand = [i for i in range(1, len(db) - 1) if db[i] >= db[i - 1] and db[i] > db[i + 1] and db[i] > min_db]
    cand.sort(key=lambda i: -db[i])
    out, taken = [], []
    for i in cand:
        if any(abs(i - t) < guard_bins for t in taken):
            continue
        a, b, c = db[i - 1], db[i], db[i + 1]
        if half > 1:
            lo, hi = max(1, i - half), min(len(rms) - 1, i + half)
            pw = [rms[k] ** 2 for k in range(lo, hi + 1)]
            d = sum((lo + k) * q for k, q in enumerate(pw)) / sum(pw) - i
        else:
            den = a - 2 * b + c
            d = 0.5 * (a - c) / den if den else 0.0
            d = max(-0.5, min(0.5, d))
        # рівень - найвищий бін (точний для Flat-top; в інших вікнах між бінами трохи нижчий)
        out.append(((i + d) * spec["df"], b, rms[i]))
        taken.append(i)
        if len(out) >= count:
            break
    return out


def thd(spec, f0, harmonics=10):
    """Коефіцієнт гармонік (частка, не відсотки) за гармоніками 2..harmonics основної f0.

    Рівень кожної гармоніки - найбільший бін у ±2 бінах від k·f0 (лише ті, що нижче половини
    частоти вибірок). None, якщо основна не знайдена.
    """
    rms, df = spec["rms"], spec["df"]

    def level(f):
        i = int(round(f / df))
        if i < 1 or i >= len(rms) - 1:
            return None
        return max(rms[max(1, i - 2):min(len(rms), i + 3)])

    fund = level(f0)
    if not fund:
        return None
    total = 0.0
    for k in range(2, harmonics + 1):
        h = level(k * f0)
        if h is None:
            break
        total += h * h
    return math.sqrt(total) / fund


# ------------------------------------------------------------------ накопичення кадрів
MODES = ["Звичайний", "Усереднення 8", "Усереднення 32", "Утримання макс."]


class SpectrumAccumulator:
    """Усереднення (за потужністю, останні N кадрів) або утримання максимуму для одного каналу.

    Скидається само, коли змінюється довжина спектра або крок частоти (інша розгортка, вікно, буфер).
    """

    def __init__(self):
        self.mode = MODES[0]
        self.reset()

    def reset(self):
        self.key = None
        self.frames = deque()
        self.sum = None
        self.peak = None

    def set_mode(self, mode):
        if mode != self.mode:
            self.mode = mode
            self.reset()

    def frames_used(self):
        if self.mode.startswith("Усереднення"):
            return len(self.frames)
        return 1 if self.key else 0

    def add(self, spec):
        """Додати новий кадр; повертає спектр для показу (той самий словник із заміненим rms)."""
        key = (len(spec["rms"]), round(spec["df"], 6))
        if key != self.key:
            self.reset()
            self.key = key
        out = dict(spec)
        if self.mode.startswith("Усереднення"):
            limit = int(self.mode.split()[-1])
            power = [v * v for v in spec["rms"]]
            if self.sum is None:
                self.sum = [0.0] * len(power)
            self.frames.append(power)
            self.sum = [s + p for s, p in zip(self.sum, power)]
            while len(self.frames) > limit:
                old = self.frames.popleft()
                self.sum = [s - p for s, p in zip(self.sum, old)]
            n = len(self.frames)
            out["rms"] = [math.sqrt(max(s, 0.0) / n) for s in self.sum]
        elif self.mode.startswith("Утримання"):
            self.peak = list(spec["rms"]) if self.peak is None else [max(a, b) for a, b in
                                                                      zip(self.peak, spec["rms"])]
            out["rms"] = list(self.peak)
        return out
