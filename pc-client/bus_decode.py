"""Декодери послідовних шин з осцилограми (UART, I2C, SPI) без Qt. Перевіряється test_bus_decode.py.

Працюють з усім буфером захоплення (2048 точок, прошивка u10+). Позиції в результатах - номери
точок буфера (дробові - середина між двома точками), час рахує програма за періодом вибірки.
Надійно читається, коли на найкоротший біт припадає хоча б MIN_SAMPLES_PER_BIT точок: швидші шини
треба дивитися на меншій розгортці (менше часу на поділку).
"""

MIN_SAMPLES_PER_BIT = 3.0
STANDARD_BAUDS = [300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 28800, 38400, 57600, 74880, 115200,
                  230400, 250000, 460800, 500000, 921600, 1000000, 2000000, 3000000]


# ------------------------------------------------------------------ рівні
def digitize(volts, threshold=None, min_span=0.1, hyst_frac=0.1):
    """Напруги -> логічні рівні 0/1 з гістерезисом.

    threshold None - посередині між мінімумом і максимумом. Гістерезис - hyst_frac розмаху.
    Повертає (bits, поріг) або (None, None), якщо розмах менший за min_span вольт (сигналу немає).
    """
    if not volts:
        return None, None
    lo, hi = min(volts), max(volts)
    if hi - lo < min_span:
        return None, None
    thr = (hi + lo) / 2.0 if threshold is None else threshold
    h = (hi - lo) * hyst_frac
    state = volts[0] >= thr
    bits = []
    for v in volts:
        if not state and v >= thr + h:
            state = True
        elif state and v <= thr - h:
            state = False
        bits.append(1 if state else 0)
    return bits, thr


def runs(bits):
    """Довжини ділянок однакового рівня: [(початок, довжина, рівень)]."""
    out = []
    start = 0
    for i in range(1, len(bits) + 1):
        if i == len(bits) or bits[i] != bits[i - 1]:
            out.append((start, i - start, bits[start]))
            start = i
    return out


# ------------------------------------------------------------------ UART
def estimate_baud(bits, period_ns):
    """Швидкість UART за найкоротшими імпульсами: найближча стандартна (у межах ±12 %) або виміряна.

    None, якщо повних імпульсів замало (менше трьох перепадів усередині буфера).
    """
    inner = [n for _s, n, _l in runs(bits)[1:-1]]  # перша й остання ділянки обрізані краями буфера
    if len(inner) < 2:
        return None
    shortest = min(inner)
    near = [n for n in inner if n < shortest * 1.5]
    bit_samples = sum(near) / len(near)
    baud = 1e9 / (bit_samples * period_ns)
    best = min(STANDARD_BAUDS, key=lambda b: abs(b - baud) / b)
    return best if abs(best - baud) / best <= 0.12 else int(round(baud))


def decode_uart(bits, period_ns, baud, data_bits=8, parity="N", stop_bits=1, idle_high=True):
    """Кадри UART (старт, дані молодшим бітом уперед, парність N/E/O, стоп).

    Повертає {'frames': [{'start', 'end', 'value', 'error'}], 'spb': точок на біт, 'error': текст|None}.
    error кадру: '' - гаразд, 'парність', 'стоп-біт'. Перший кадр шукається лише після паузи
    щонайменше в один біт, щоб не прийняти середину байта за старт.
    """
    spb = 1e9 / (baud * period_ns)
    res = {"frames": [], "spb": spb, "error": None}
    if spb < MIN_SAMPLES_PER_BIT:
        res["error"] = "замало точок на біт (%.1f) - зменшіть час/под" % spb
        return res
    idle = 1 if idle_high else 0
    n = len(bits)
    nbits = 1 + data_bits + (0 if parity == "N" else 1)
    i = 1
    idle_run = 1 if bits and bits[0] == idle else 0
    first = True
    while i < n:
        if bits[i] == idle:
            idle_run += 1
            i += 1
            continue
        if bits[i - 1] != idle or (first and idle_run < spb):
            idle_run = 0
            i += 1
            continue
        edge = i - 0.5

        def at(k):
            pos = int(round(edge + (k + 0.5) * spb))
            return bits[pos] if pos < n else None

        end_pos = edge + (nbits + stop_bits) * spb
        if int(round(edge + (nbits + stop_bits - 0.5) * spb)) >= n:
            break                                   # кадр обрізано кінцем буфера
        if at(0) == idle:                           # голка, а не старт-біт
            i += 1
            continue
        value = 0
        ones = 0
        for k in range(data_bits):
            b = at(1 + k) ^ (1 - idle)              # інверсний рівень: активний 1
            value |= b << k
            ones += b
        err = ""
        if parity != "N":
            pb = at(1 + data_bits) ^ (1 - idle)
            if (ones + pb) % 2 != (0 if parity == "E" else 1):
                err = "парність"
        if any(at(nbits + s) != idle for s in range(stop_bits)):
            err = err or "стоп-біт"
        res["frames"].append({"start": edge, "end": end_pos, "value": value, "error": err})
        first = False
        i = int(edge + (nbits + stop_bits - 0.5) * spb) + 1
        idle_run = 1
    return res


# ------------------------------------------------------------------ I2C
def decode_i2c(scl, sda):
    """Події I2C за двома лініями: [{'kind': 'start'|'stop'|'addr'|'data', ...}].

    start/stop - {'pos'}; addr - {'start', 'end', 'addr' (7 біт), 'read', 'ack'};
    data - {'start', 'end', 'value', 'ack'}. Біти читаються на зростанні SCL, старшим уперед.
    До першого START нічого не декодується (передача могла початися до буфера).
    """
    out = []
    n = min(len(scl), len(sda))
    in_frame = False
    cur = []
    first_rise = None
    byte_index = 0
    for i in range(1, n):
        if scl[i] and scl[i - 1]:                   # SCL високий: перепад SDA - START або STOP
            if sda[i - 1] and not sda[i]:
                out.append({"kind": "start", "pos": i - 0.5})
                in_frame, cur, byte_index = True, [], 0
                continue
            if not sda[i - 1] and sda[i]:
                if in_frame:
                    out.append({"kind": "stop", "pos": i - 0.5})
                in_frame, cur = False, []
                continue
        if in_frame and scl[i] and not scl[i - 1]:  # зростання SCL - біт
            if not cur:
                first_rise = i - 0.5
            cur.append(sda[i])
            if len(cur) == 9:
                value = 0
                for b in cur[:8]:
                    value = (value << 1) | b
                ack = cur[8] == 0
                if byte_index == 0:
                    out.append({"kind": "addr", "start": first_rise, "end": i - 0.5, "addr": value >> 1,
                                "read": bool(value & 1), "ack": ack})
                else:
                    out.append({"kind": "data", "start": first_rise, "end": i - 0.5, "value": value, "ack": ack})
                byte_index += 1
                cur = []
    return out


# ------------------------------------------------------------------ SPI
def decode_spi(clk, data, rising=True, word_bits=8, msb_first=True, gap_clocks=3.0):
    """Слова SPI за тактом і однією лінією даних (MOSI або MISO), без лінії вибору (CS).

    Біт читається на зростанні (rising) або спаді такту. Слово починається після паузи в такті,
    довшої за gap_clocks типових періодів (або з першого фронту буфера); неповні слова перед паузою
    відкидаються. Повертає {'words': [{'start', 'end', 'value'}], 'dropped': скільки бітів відкинуто}.
    """
    n = min(len(clk), len(data))
    edges = [i for i in range(1, n) if clk[i] != clk[i - 1] and bool(clk[i]) == rising]
    res = {"words": [], "dropped": 0}
    if len(edges) < word_bits:
        res["dropped"] = len(edges)
        return res
    gaps = sorted(b - a for a, b in zip(edges, edges[1:]))
    typical = gaps[len(gaps) // 4] if gaps else 1      # нижній квартиль - такт усередині слова
    cur, start = [], None
    prev = None
    for e in edges:
        if prev is not None and e - prev > gap_clocks * typical:
            res["dropped"] += len(cur)
            cur = []
        if not cur:
            start = e - 0.5
        cur.append(data[e])
        prev = e
        if len(cur) == word_bits:
            bits = cur if msb_first else cur[::-1]
            value = 0
            for b in bits:
                value = (value << 1) | b
            res["words"].append({"start": start, "end": e - 0.5, "value": value})
            cur = []
    res["dropped"] += len(cur)
    return res


def ascii_char(value):
    """Друкований символ байта або None."""
    return chr(value) if 32 <= value < 127 else None
