"""Декодери послідовних шин з осцилограми (UART, I2C, SPI) без Qt. Перевіряється test_bus_decode.py.

Працюють з усім буфером захоплення (2048 точок, прошивка u10+). Позиції в результатах - номери
точок буфера (дробові - середина між двома точками), час рахує програма за періодом вибірки.
Надійно читається, коли на найкоротший біт припадає хоча б MIN_SAMPLES_PER_BIT точок: швидші шини
треба дивитися на меншій розгортці (менше часу на поділку).
"""

from i18n import tr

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
        res["error"] = tr("замало точок на біт (%.1f) - зменшіть час/под") % spb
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
                err = tr("парність")
        if any(at(nbits + s) != idle for s in range(stop_bits)):
            err = err or tr("стоп-біт")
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


# ------------------------------------------------------------------ 1-Wire
# Звичайна швидкість (не overdrive): скидання - низький рівень ≥ 480 мкс, присутність - відповідь пристрою
# 60-240 мкс; біт - низький імпульс: 1 - коротший за ~15 мкс, 0 - 60-120 мкс. Біти - молодшим першим.
ONEWIRE_RESET_US = 380.0          # довше - скидання (з запасом під неточну розгортку)
ONEWIRE_BIT1_US = 16.0            # коротше - біт 1, довше (до скидання) - біт 0
ONEWIRE_ROM = {0x33: "READ ROM", 0x55: "MATCH ROM", 0xCC: "SKIP ROM", 0xF0: "SEARCH ROM", 0xEC: "ALARM SEARCH",
               0x3C: "OVERDRIVE SKIP", 0x69: "OVERDRIVE MATCH"}
ONEWIRE_FUNC = {0x44: "CONVERT T", 0xBE: "READ SCRATCHPAD", 0x4E: "WRITE SCRATCHPAD", 0x48: "COPY SCRATCHPAD",
                0xB8: "RECALL E2", 0xB4: "READ POWER SUPPLY"}       # DS18B20 і подібні


def crc8_maxim(data):
    """CRC-8 Dallas/Maxim (поліном x^8 + x^5 + x^4 + 1), як у ROM-коді й scratchpad пристроїв 1-Wire."""
    crc = 0
    for byte in data:
        for _ in range(8):
            mix = (crc ^ byte) & 1
            crc >>= 1
            if mix:
                crc ^= 0x8C
            byte >>= 1
    return crc


def decode_onewire(bits, period_ns):
    """1-Wire (звичайна швидкість) з одного каналу. Рівень спокою - високий.

    Повертає {'events': [{'kind': 'reset'|'presence'|'byte', 'start', 'end', 'value', 'name'}], 'transactions':
    [[байти після одного скидання]], 'crc': [текст перевірки CRC], 'dropped': бітів у неповному байті,
    'error': текст|None}. Ім'я команди - для першого байта після скидання (команди ROM) і першого після
    SKIP ROM / MATCH ROM + 8 байтів (функції DS18B20)."""
    us = period_ns / 1000.0
    res = {"events": [], "transactions": [], "crc": [], "dropped": 0, "error": None}
    if us <= 0 or us > 5.0:
        res["error"] = tr("замало точок: потрібно ≤ 5 мкс на точку (розгортка ≤ 100 мкс/под)")
        return res
    lows = [(s, n) for s, n, lvl in runs(bits) if lvl == 0 and s > 0]   # низький рівень, обрізаний зліва - ні
    if lows and lows[-1][0] + lows[-1][1] >= len(bits):
        lows = lows[:-1]                                                 # обрізаний справа
    cur, value, nbits, start, last_reset_end = None, 0, 0, None, None

    def flush_byte(end):
        nonlocal value, nbits, start
        ev = {"kind": "byte", "start": start, "end": end, "value": value, "name": None}
        res["events"].append(ev)
        if cur is not None:
            cur.append(value)
            name_command(cur, ev)
        value, nbits, start = 0, 0, None

    def name_command(seq, ev):
        if len(seq) == 1:
            ev["name"] = ONEWIRE_ROM.get(seq[0])
        elif (len(seq) == 2 and seq[0] == 0xCC) or (len(seq) == 10 and seq[0] == 0x55):
            ev["name"] = ONEWIRE_FUNC.get(seq[-1])

    for s, n in lows:
        dur = n * us
        if dur >= ONEWIRE_RESET_US:
            if nbits:
                res["dropped"] += nbits
                value, nbits, start = 0, 0, None
            res["events"].append({"kind": "reset", "start": s, "end": s + n, "value": None, "name": None})
            cur = []
            res["transactions"].append(cur)
            last_reset_end = s + n
            continue
        if last_reset_end is not None and (s - last_reset_end) * us <= 70 and 50 <= dur <= 300:
            res["events"].append({"kind": "presence", "start": s, "end": s + n, "value": None, "name": None})
            last_reset_end = None
            continue
        last_reset_end = None
        bit = 1 if dur < ONEWIRE_BIT1_US else 0
        if start is None:
            start = s
        value |= bit << nbits
        nbits += 1
        if nbits == 8:
            flush_byte(s + n)
    res["dropped"] += nbits
    for seq in res["transactions"]:
        if len(seq) >= 9 and seq[0] == 0x33:
            rom = seq[1:9]
            res["crc"].append("ROM %s: CRC %s" % (" ".join("%02X" % b for b in rom),
                                                   tr("правильний") if crc8_maxim(rom[:7]) == rom[7] else tr("ПОМИЛКА")))
        # READ SCRATCHPAD - лише на місці команди функції: після SKIP ROM (CC) або MATCH ROM (55) + 8 байтів ROM.
        # Байт 0xBE усередині коду ROM чи даних - не команда.
        k = 1 if seq and seq[0] == 0xCC else 9 if seq and seq[0] == 0x55 else None
        if k is not None and len(seq) >= k + 10 and seq[k] == 0xBE:
            pad = seq[k + 1:k + 10]
            ok = crc8_maxim(pad[:8]) == pad[8]
            res["crc"].append("scratchpad %s: CRC %s" % (" ".join("%02X" % b for b in pad),
                                                         tr("правильний") if ok else tr("ПОМИЛКА")))
    if not res["events"]:
        res["error"] = tr("низьких імпульсів не знайдено (лінія не 1-Wire або поріг не той)")
    return res


# ------------------------------------------------------------------ ШІМ / серво
def decode_pwm(bits, period_ns):
    """Повні періоди ШІМ (від фронту до фронту) з одного каналу.

    Повертає {'pulses': [{'start', 'end', 'high_s', 'period_s'}], 'freq': (сер, мін, макс) Гц,
    'duty': (сер, мін, макс) %, 'high': (сер, мін, макс) с, 'servo': None або {'width_s', 'angle'},
    'error': текст|None}. Серво - коли період 2,5-25 мс (40-400 Гц), а імпульс 0,4-2,6 мс; кут - за
    поширеною шкалою 1,0 мс = 0°, 1,5 мс = 90°, 2,0 мс = 180° (у різних серво межі різні)."""
    per = period_ns * 1e-9
    res = {"pulses": [], "freq": None, "duty": None, "high": None, "servo": None, "error": None}
    rs = runs(bits)
    rises = [s for s, _n, lvl in rs[1:] if lvl == 1]                    # фронти: початки високих ділянок
    if len(rises) < 2:
        res["error"] = tr("менше двох фронтів у буфері - збільште розгортку (більше часу на поділку)")
        return res
    high_len = {s: n for s, n, lvl in rs if lvl == 1}
    for a, b in zip(rises, rises[1:]):
        res["pulses"].append({"start": a, "end": b, "high_s": high_len[a] * per, "period_s": (b - a) * per})

    def stat(vals):
        return (sum(vals) / len(vals), min(vals), max(vals))

    ps = res["pulses"]
    res["freq"] = stat([1.0 / p["period_s"] for p in ps])
    res["duty"] = stat([100.0 * p["high_s"] / p["period_s"] for p in ps])
    res["high"] = stat([p["high_s"] for p in ps])
    t_per = sum(p["period_s"] for p in ps) / len(ps)
    w = res["high"][0]
    if 2.5e-3 <= t_per <= 25e-3 and 0.4e-3 <= w <= 2.6e-3:
        res["servo"] = {"width_s": w, "angle": (w - 1.0e-3) / 1.0e-3 * 180.0}
    return res
