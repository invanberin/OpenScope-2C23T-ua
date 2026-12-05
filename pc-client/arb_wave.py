"""Довільна форма для генератора: готові форми, правки, CSV і диск приладу.

Формат CSV - як його читає прошивка upstream (src/arb_csv.c, README «Arbitrary CSV Waveforms»):
- кожна послідовність цифр - одне значення 0…255 (більші обрізаються до 255), будь-який інший символ -
  роздільник; тому мінус і десяткова крапка ламають файл, а цифри в заголовку стають зайвими точками;
- від 1 до 2048 значень - один період; прилад лінійно розтягує їх по колу на 2048 точок;
- файл у корені диска приладу, ім'я до 8 символів + .csv, не більше 8 файлів CSV.

Значення форми в цьому модулі - числа 0…1 (0 = мінімум виходу, 1 = максимум).
"""
from i18n import tr
import math
import os
import random
import re
import sys

MAX_SAMPLES = 2048          # стільки читає прошивка
FPGA_SAMPLES = 2048         # буфер генератора в ПЛІС
MAX_FILES = 8               # файлів CSV у корені, які бачить прилад
NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,8}$")
DISK_MAX_BYTES = 64 * 1024 * 1024   # диск приладу 4-8 МіБ; більші - не прилад

# назва → (підпис, параметри {ключ: (підпис, мін, макс, типове)})
PRESETS = {
    "sine": (tr("Синус"), {}),
    "square": (tr("Меандр"), {"duty": (tr("Заповнення, %"), 1, 99, 50)}),
    "triangle": (tr("Трикутник"), {"sym": (tr("Симетрія, %"), 0, 100, 50)}),
    "saw_up": (tr("Пила вгору"), {}),
    "saw_down": (tr("Пила вниз"), {}),
    "half": (tr("Однопівперіодний"), {}),
    "full": (tr("Двопівперіодний"), {}),
    "gauss": (tr("Імпульс Гаусса"), {"width": (tr("Ширина, % періоду"), 1, 50, 10)}),
    "damped": (tr("Згасаючий синус"), {"cycles": (tr("Коливань"), 1, 50, 8), "decay": (tr("Згасання"), 1, 20, 5)}),
    "sinc": ("sin(x)/x", {"lobes": (tr("Пелюсток"), 1, 30, 8)}),
    "steps": (tr("Сходинки"), {"steps": (tr("Сходинок"), 2, 32, 8)}),
    "exp_rise": (tr("Експонента (заряд)"), {"tau": (tr("Стала часу, % періоду"), 2, 60, 20)}),
    "cardio": (tr("Кардіограма"), {}),
    "harmonics": (tr("Гармоніки 1+3+5"), {"count": (tr("Непарних гармонік"), 1, 15, 3)}),
    "am": (tr("АМ"), {"cycles": (tr("Коливань несучої"), 2, 100, 20), "depth": (tr("Глибина, %"), 0, 100, 50)}),
    "noise": (tr("Шум"), {"seed": (tr("Зерно"), 0, 9999, 1)}),
}


def preset(name, n=256, **params):
    """Форма `name` з n точок, значення 0…1."""
    if name not in PRESETS:
        raise ValueError(tr("невідома форма: %s") % name)
    p = {k: v[3] for k, v in PRESETS[name][1].items()}
    p.update(params)
    t = [i / n for i in range(n)]                      # фаза 0…1 без кінцевої точки
    if name == "sine":
        v = [0.5 + 0.5 * math.sin(2 * math.pi * x) for x in t]
    elif name == "square":
        v = [1.0 if x < p["duty"] / 100 else 0.0 for x in t]
    elif name == "triangle":
        s = min(max(p["sym"] / 100, 0.0), 1.0)
        v = [(x / s if s and x < s else (1 - x) / (1 - s) if s < 1 else x) for x in t]
    elif name == "saw_up":
        v = list(t)
    elif name == "saw_down":
        v = [1 - x for x in t]
    elif name == "half":
        v = [max(0.0, math.sin(2 * math.pi * x)) for x in t]
    elif name == "full":
        v = [abs(math.sin(2 * math.pi * x)) for x in t]
    elif name == "gauss":
        w = p["width"] / 100 / 2.355                    # ширина на половині висоти → сигма
        v = [math.exp(-0.5 * ((x - 0.5) / w) ** 2) for x in t]
    elif name == "damped":
        v = [0.5 + 0.5 * math.exp(-p["decay"] * x) * math.sin(2 * math.pi * p["cycles"] * x) for x in t]
    elif name == "sinc":
        v = [_sinc(math.pi * p["lobes"] * (2 * x - 1)) for x in t]
    elif name == "steps":
        k = int(p["steps"])
        v = [min(int(x * k), k - 1) / (k - 1) for x in t]
    elif name == "exp_rise":
        tau = p["tau"] / 100
        v = [1 - math.exp(-x / tau) if x < 0.5 else math.exp(-(x - 0.5) / tau) * (1 - math.exp(-0.5 / tau))
             for x in t]
    elif name == "cardio":
        # P, Q, R, S, T як сума гауссіан (схематично)
        waves = ((0.18, 0.025, 0.12), (0.30, 0.008, -0.10), (0.33, 0.010, 1.0),
                 (0.36, 0.010, -0.25), (0.58, 0.045, 0.28))
        v = [sum(a * math.exp(-0.5 * ((x - c) / w) ** 2) for c, w, a in waves) for x in t]
    elif name == "harmonics":
        v = [sum(math.sin(2 * math.pi * (2 * k + 1) * x) / (2 * k + 1) for k in range(int(p["count"]))) for x in t]
    elif name == "am":
        m = p["depth"] / 100
        v = [(1 + m * math.sin(2 * math.pi * x)) * math.sin(2 * math.pi * p["cycles"] * x) for x in t]
    elif name == "noise":
        rnd = random.Random(int(p["seed"]))
        v = [rnd.random() for _ in t]
    if name in ("sinc", "cardio", "harmonics", "am", "exp_rise"):
        v = normalize(v)
    return v


def _sinc(x):
    return 1.0 if abs(x) < 1e-12 else math.sin(x) / x


# --- правки (усі повертають новий список, форма вважається періодичною)

def normalize(v):
    """Розтягнути на весь діапазон 0…1."""
    if not v:
        return []
    lo, hi = min(v), max(v)
    if hi - lo < 1e-12:
        return [0.5] * len(v)
    return [(x - lo) / (hi - lo) for x in v]


def invert(v):
    return [1.0 - x for x in v]


def mirror(v):
    """Обернути в часі."""
    return list(reversed(v))


def shift(v, k):
    """Зсунути по фазі на k точок вправо (по колу)."""
    if not v:
        return []
    k %= len(v)
    return v[-k:] + v[:-k] if k else list(v)


def smooth(v, radius=1):
    """Ковзне середнє по колу, вікно 2·radius+1."""
    n = len(v)
    if n < 3 or radius < 1:
        return list(v)
    r = min(radius, (n - 1) // 2)
    return [sum(v[(i + j) % n] for j in range(-r, r + 1)) / (2 * r + 1) for i in range(n)]


def resample(v, n):
    """Перерахувати на n точок лінійною інтерполяцією по колу (як прилад)."""
    m = len(v)
    if m == 0:
        return []
    if m == n:
        return list(v)
    out = []
    for i in range(n):
        pos = i * m / n
        a = int(pos)
        f = pos - a
        out.append(v[a % m] * (1 - f) + v[(a + 1) % m] * f)
    return out


def clamp01(v):
    return [min(max(x, 0.0), 1.0) for x in v]


def draw_segment(v, i0, y0, i1, y1):
    """Намалювати відрізок від точки i0 (рівень y0) до i1 (y1) - для малювання мишею."""
    out = list(v)
    n = len(out)
    if n == 0:
        return out
    if i0 > i1:
        i0, y0, i1, y1 = i1, y1, i0, y0
    for i in range(max(i0, 0), min(i1, n - 1) + 1):
        f = 0.0 if i1 == i0 else (i - i0) / (i1 - i0)
        out[i] = min(max(y0 + (y1 - y0) * f, 0.0), 1.0)
    return out


# --- байти приладу і CSV

def to_bytes(v):
    """0…1 → цілі 0…255."""
    return [min(max(int(round(x * 255)), 0), 255) for x in v]


def from_bytes(b):
    return [x / 255 for x in b]


def csv_text(v):
    """Текст файлу: одне ціле 0…255 на рядок, без заголовка (рекомендація upstream)."""
    if not 1 <= len(v) <= MAX_SAMPLES:
        raise ValueError(tr("потрібно від 1 до %d точок, є %d") % (MAX_SAMPLES, len(v)))
    return "".join("%d\n" % x for x in to_bytes(v))


def firmware_parse(text, limit=MAX_SAMPLES):
    """Те, що побачить прилад: повтор stream_csv_values() з src/arb_csv.c."""
    out, val, in_val = [], 0, False
    for c in text:
        if "0" <= c <= "9":
            val = min(val * 10 + ord(c) - 48, 255)
            in_val = True
        elif in_val:
            out.append(val)
            val, in_val = 0, False
            if len(out) >= limit:
                return out
    if in_val and len(out) < limit:
        out.append(val)
    return out


def device_output(b):
    """2048 точок, які прилад запише в ПЛІС (до масштабу амплітуди): siggen.c, SIGGEN_WAVE_ARBITRARY."""
    n = min(len(b), FPGA_SAMPLES)
    if n == 0:
        return [0] * FPGA_SAMPLES
    if n == 1:
        return [b[0]] * FPGA_SAMPLES
    out = []
    for i in range(FPGA_SAMPLES):
        phase = i * n
        src, frac = phase // FPGA_SAMPLES, phase % FPGA_SAMPLES
        nxt = src + 1 if src + 1 < n else 0
        out.append((b[src] * (FPGA_SAMPLES - frac) + b[nxt] * frac + FPGA_SAMPLES // 2) // FPGA_SAMPLES)
    return out


_NUM = re.compile(r"[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")


def import_text(text):
    """Прочитати довільний CSV (будь-які числа, кілька стовпців, заголовок).

    Повертає (значення 0…1, опис). Якщо файл уже у форматі приладу (лише цілі 0…255, один стовпець),
    значення беруться як є; інакше - останній числовий стовпець, розтягнутий на 0…1.
    """
    rows = []
    for line in text.splitlines():
        nums = _NUM.findall(line)
        if nums:
            rows.append(nums)
    if not rows:
        raise ValueError(tr("у файлі немає чисел"))
    width = max(set(len(r) for r in rows), key=lambda w: sum(1 for r in rows if len(r) == w))
    col = [float(r[-1]) for r in rows if len(r) == width]
    native = width == 1 and all(re.fullmatch(r"\d+", r[0]) and int(r[0]) <= 255 for r in rows if len(r) == 1)
    if len(col) > MAX_SAMPLES:
        col = resample(col, MAX_SAMPLES)
        note = tr("точок було більше %d - перераховано") % MAX_SAMPLES
    else:
        note = ""
    if native:
        return [x / 255 for x in col], (tr("формат приладу, %d точок") % len(col)) + (", " + note if note else "")
    desc = tr("стовпець %d з %d, розтягнуто на 0…255") % (width, width)
    return normalize(col), desc + (", " + note if note else "")


def check_name(name):
    """Порожній рядок, якщо ім'я годиться, інакше - що не так."""
    if not name:
        return tr("введіть ім'я файлу")
    if not NAME_RE.match(name):
        return tr("до 8 символів: латинські літери, цифри, _ або -")
    return ""


def stats(v):
    b = to_bytes(v)
    if not b:
        return {"n": 0}
    return {"n": len(b), "min": min(b), "max": max(b), "flat": max(b) == min(b),
            "clipped": sum(1 for x in v if x < 0 or x > 1)}


# --- диск приладу

def disk_csv_files(folder):
    """Файли CSV у корені диска, які покаже прилад (без прихованих і ._-супутників macOS)."""
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    out = []
    for nm in sorted(names, key=str.lower):
        if not nm.lower().endswith(".csv") or nm.startswith("."):
            continue
        if os.path.isfile(os.path.join(folder, nm)):
            out.append(nm)
    return out


def find_device_disks():
    """Можливі диски приладу: змонтовані FAT-диски до 64 МіБ (Linux), знімні диски (Windows)."""
    found = []
    if sys.platform.startswith("linux"):
        try:
            with open("/proc/mounts", encoding="utf-8") as f:
                lines = f.read().splitlines()
        except OSError:
            lines = []
        for line in lines:
            parts = line.split()
            if len(parts) < 3 or parts[2] not in ("vfat", "msdos", "fat"):
                continue
            path = parts[1].replace("\\040", " ")
            if _small_disk(path):
                found.append(path)
    elif sys.platform == "win32":
        try:
            import ctypes
            mask = ctypes.windll.kernel32.GetLogicalDrives()
            for i in range(26):
                if mask >> i & 1:
                    root = "%s:\\" % chr(65 + i)
                    if ctypes.windll.kernel32.GetDriveTypeW(root) == 2 and _small_disk(root):
                        found.append(root)
        except Exception:
            pass
    elif sys.platform == "darwin":
        base = "/Volumes"
        for nm in (os.listdir(base) if os.path.isdir(base) else []):
            path = os.path.join(base, nm)
            if _small_disk(path):
                found.append(path)
    return found


def _small_disk(path):
    try:
        import shutil
        return 0 < shutil.disk_usage(path).total <= DISK_MAX_BYTES
    except OSError:
        return False


def write_to_disk(folder, name, v):
    """Записати name.csv у корінь диска і скинути на носій. Повертає повний шлях.

    Перевіряє ім'я і межу у 8 файлів (якщо файл новий). Наявний файл з тим самим ім'ям перезаписується.
    """
    err = check_name(name)
    if err:
        raise ValueError(err)
    text = csv_text(v)
    existing = disk_csv_files(folder)
    fname = name + ".csv"
    same = [e for e in existing if e.lower() == fname.lower()]
    if not same and len(existing) >= MAX_FILES:
        raise ValueError(tr("на диску вже %d файлів CSV - прилад бачить не більше %d; видаліть зайвий")
                         % (len(existing), MAX_FILES))
    path = os.path.join(folder, same[0] if same else fname)
    with open(path, "w", encoding="ascii", newline="\n") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    if hasattr(os, "sync"):
        os.sync()
    return path
