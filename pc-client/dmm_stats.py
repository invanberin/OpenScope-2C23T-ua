"""Мультиметр на ПК без Qt: переведення одиниць приладу в основні, статистика, допуск.

Прилад сам перемикає межі (мВ ↔ В, кОм ↔ МОм), тому допуск задається в основних одиницях (В, Ом, Ф, Гц, А)
і кожен вимір спершу переводиться в них. Перевіряється test_dmm_stats.py.
"""
import math

# одиниці приладу (src/dmm.c пише їх великими літерами: MV - мілівольти, MOHM - мегаоми, MA - міліампери,
# MF - мілліфаради) → (множник, основна одиниця)
UNITS = {"V": (1.0, "В"), "MV": (1e-3, "В"),
         "OHM": (1.0, "Ом"), "KOHM": (1e3, "Ом"), "MOHM": (1e6, "Ом"),
         "F": (1.0, "Ф"), "MF": (1e-3, "Ф"), "UF": (1e-6, "Ф"), "NF": (1e-9, "Ф"),
         "A": (1.0, "А"), "MA": (1e-3, "А"), "UA": (1e-6, "А"),
         "HZ": (1.0, "Гц"), "KHZ": (1e3, "Гц"),
         "DEG": (1.0, "°"), "DEGC": (1.0, "°C"), "DEGF": (1.0, "°F")}
# малими літерами (можливі в іншій прошивці): тут m - завжди мілі, M - мега
LOWER = {"mV": (1e-3, "В"), "kΩ": (1e3, "Ом"), "MΩ": (1e6, "Ом"), "Ω": (1.0, "Ом"), "mA": (1e-3, "А"),
         "uA": (1e-6, "А"), "µA": (1e-6, "А"), "uF": (1e-6, "Ф"), "µF": (1e-6, "Ф"), "nF": (1e-9, "Ф"),
         "mF": (1e-3, "Ф"), "kHz": (1e3, "Гц"), "Hz": (1.0, "Гц")}


def to_base(value, unit):
    """(значення в основних одиницях, назва основної одиниці). 'MV' → (×1e-3, 'В'), 'KOHM' → (×1e3, 'Ом').
    Невідома одиниця лишається як є."""
    u = (unit or "").strip()
    k = LOWER.get(u) or UNITS.get(u.upper())
    if k is None:
        return value, u
    return value * k[0], k[1]


class Stats:
    """Мін, макс, середнє, σ (стандартне відхилення) потоку вимірів - за алгоритмом Велфорда."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.n = 0
        self.mean = 0.0
        self.m2 = 0.0
        self.min = None
        self.max = None

    def add(self, v):
        self.n += 1
        d = v - self.mean
        self.mean += d / self.n
        self.m2 += d * (v - self.mean)
        self.min = v if self.min is None else min(self.min, v)
        self.max = v if self.max is None else max(self.max, v)

    def sigma(self):
        return math.sqrt(self.m2 / (self.n - 1)) if self.n > 1 else 0.0


class Tolerance:
    """Допуск [low, high] в основних одиницях: стан кожного виміру і лічильник виходів за межі.

    check() повертає (у_допуску, треба_сигнал): сигнал - на виході за межі і далі не частіше ніж раз на
    repeat_s, поки вимір поза допуском."""

    def __init__(self, low=0.0, high=1.0, repeat_s=2.0):
        self.low, self.high, self.repeat_s = low, high, repeat_s
        self.reset()

    def reset(self):
        self.outside = 0
        self.checked = 0
        self.last_ok = True
        self.last_beep = None

    def check(self, value, now):
        ok = self.low <= value <= self.high
        self.checked += 1
        beep = False
        if not ok:
            self.outside += 1
            if self.last_ok or self.last_beep is None or now - self.last_beep >= self.repeat_s:
                beep = True
                self.last_beep = now
        self.last_ok = ok
        return ok, beep
