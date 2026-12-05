"""Перевірка bus_decode на синтетичних сигналах: UART, I2C, SPI, рівні, швидкість, помилки."""
import random

import bus_decode as B

random.seed(3)


def to_volts(levels, hi=3.3, noise=0.08):
    return [(hi if b else 0.0) + random.uniform(-noise, noise) for b in levels]


def uart_levels(data, spb, lead=30, gap=0.0, parity="N", stop=1, idle=1, bad_stop_at=None):
    out = [idle] * lead
    acc = 0.0

    def put(level, bits=1.0):
        nonlocal acc
        acc += bits * spb
        k = int(round(acc)) - (len(out) - lead)
        out.extend([level] * k)

    for idx, byte in enumerate(data):
        bits = [(byte >> k) & 1 for k in range(8)]
        put(1 - idle)
        for b in bits:
            put(b if idle else 1 - b)
        if parity != "N":
            p = sum(bits) % 2
            pb = p if parity == "E" else 1 - p
            put(pb if idle else 1 - pb)
        put(1 - idle if bad_stop_at == idx else idle, stop)
        if gap:
            put(idle, gap)
    out.extend([idle] * lead)
    return out


# --- рівні
bits, thr = B.digitize([0.0, 0.2, 3.1, 3.3, 1.7, 1.5, 0.1])
assert abs(thr - 1.65) < 1e-9 and bits == [0, 0, 1, 1, 1, 1, 0], bits   # 1.7 і 1.5 - у гістерезисі (±0.33 В)
assert B.digitize([1.0, 1.02, 0.99]) == (None, None)
assert B.digitize([0.0, 5.0, 0.4], threshold=0.3)[0] == [0, 1, 1]
assert B.runs([1, 1, 0, 1]) == [(0, 2, 1), (2, 1, 0), (3, 1, 1)]

# --- UART: 9600 бод, 1 МВиб/с (104.2 точки на біт) і 115200 бод при 4.17 точки на біт
for baud, period_ns in ((9600, 1000), (115200, 2080)):
    spb = 1e9 / (baud * period_ns)
    msg = b"Hi!"
    lead = int(1.5 * spb) + 5                   # перед першим байтом - пауза довша за біт
    lv, _ = B.digitize(to_volts(uart_levels(msg, spb, lead=lead, gap=0.7)))
    assert B.estimate_baud(lv, period_ns) == baud, (baud, B.estimate_baud(lv, period_ns))
    r = B.decode_uart(lv, period_ns, baud)
    assert r["error"] is None and [f["value"] for f in r["frames"]] == list(msg), r
    assert all(f["error"] == "" for f in r["frames"])
    f0 = r["frames"][0]
    assert abs(f0["start"] - (lead - 0.5)) < 1.0 and abs(f0["end"] - f0["start"] - 10 * spb) < 1e-6

# підряд без пауз, парність E, 2 стоп-біти; і інверсний рівень спокою
spb = 12.0
lv = uart_levels(b"\x00\xff\x55", spb, parity="E", stop=2)
r = B.decode_uart(lv, 1e9 / (9600 * spb), 9600, parity="E", stop_bits=2)
assert [(f["value"], f["error"]) for f in r["frames"]] == [(0, ""), (255, ""), (0x55, "")], r["frames"]
r = B.decode_uart(lv, 1e9 / (9600 * spb), 9600, parity="O", stop_bits=2)
assert all(f["error"] == "парність" for f in r["frames"])
lv = uart_levels(b"AB", spb, idle=0)
assert [f["value"] for f in B.decode_uart(lv, 1e9 / (9600 * spb), 9600, idle_high=False)["frames"]] == [65, 66]
# зламаний стоп-біт
lv = uart_levels(b"AB", spb, bad_stop_at=0, gap=2)
fr = B.decode_uart(lv, 1e9 / (9600 * spb), 9600)["frames"]
assert fr[0]["value"] == 65 and fr[0]["error"] == "стоп-біт", fr
# буфер починається посеред байта: середина не приймається за старт
lv = uart_levels(b"\x0fZ", spb, lead=0, gap=3)[int(4.5 * spb):]
fr = B.decode_uart(lv, 1e9 / (9600 * spb), 9600)["frames"]
assert [f["value"] for f in fr] == [ord("Z")], fr
# замало точок на біт
r = B.decode_uart([1] * 100, 1000, 500000)
assert r["frames"] == [] and "замало" in r["error"]
assert B.estimate_baud([1] * 50 + [0] * 3 + [1] * 50, 1000) is None


# --- I2C: адреса 0x50 запис, дані 0x12 0x34 (останній без ACK), STOP; 10 точок на півперіод SCL
def i2c_levels(addr, rw, data, half=10, nack_last=True):
    scl, sda = [], []

    def put(c, d, k=half):
        scl.extend([c] * k)
        sda.extend([d] * k)

    put(1, 1, 30)
    put(1, 0)                                   # START: SDA падає при високому SCL
    put(0, 0)
    words = [(addr << 1) | rw] + list(data)
    for wi, w in enumerate(words):
        bits = [(w >> (7 - k)) & 1 for k in range(8)] + [1 if (nack_last and wi == len(words) - 1) else 0]
        for b in bits:
            put(0, b)
            put(1, b)
        put(0, bits[-1] if wi < len(words) - 1 else 0)
    put(1, 0)
    put(1, 1, 30)                               # STOP: SDA росте при високому SCL
    return scl, sda


scl, sda = i2c_levels(0x50, 0, [0x12, 0x34])
ev = B.decode_i2c(scl, sda)
kinds = [e["kind"] for e in ev]
assert kinds == ["start", "addr", "data", "data", "stop"], kinds
assert ev[1]["addr"] == 0x50 and not ev[1]["read"] and ev[1]["ack"]
assert ev[2]["value"] == 0x12 and ev[2]["ack"] and ev[3]["value"] == 0x34 and not ev[3]["ack"]
assert ev[1]["start"] < ev[1]["end"] < ev[2]["start"]
scl2, sda2 = i2c_levels(0x3C, 1, [0xAA])
assert B.decode_i2c(scl2, sda2)[1]["read"] and B.decode_i2c(scl2, sda2)[1]["addr"] == 0x3C
# без START на початку буфера біти ігноруються
assert B.decode_i2c(scl[150:], sda[150:]) == []


# --- SPI: такт 8 точок на період, слова 0xA5 0x3C, пауза між пачками; дані змінюються на спаді
def spi_levels(words, half=4, gap=40, lead=20):
    clk, dat = [0] * lead, [0] * lead
    for w in words:
        for k in range(8):
            b = (w >> (7 - k)) & 1
            clk.extend([0] * half + [1] * half)
            dat.extend([b] * (2 * half))
        clk.extend([0] * gap)
        dat.extend([0] * gap)
    return clk, dat


clk, dat = spi_levels([0xA5, 0x3C])
r = B.decode_spi(clk, dat)
assert [w["value"] for w in r["words"]] == [0xA5, 0x3C] and r["dropped"] == 0, r
assert [w["value"] for w in B.decode_spi(clk, dat, msb_first=False)["words"]] == [0xA5, 0x3C]
r = B.decode_spi(clk[20 + 3 * 8:], dat[20 + 3 * 8:])    # перше слово обрізане: 3 біти відкинуто
assert [w["value"] for w in r["words"]] == [0x3C] and r["dropped"] == 5, r
assert B.decode_spi([0, 1, 0], [0, 0, 0])["words"] == []
assert B.ascii_char(65) == "A" and B.ascii_char(10) is None

# 1-Wire: 1 мкс на точку; скидання 500 мкс, присутність, SKIP ROM (CC), CONVERT T (44); потім READ ROM з CRC
def ow_levels(transactions, us=1.0):
    k = lambda t: int(round(t / us))                    # noqa: E731
    out = [1] * k(100)
    for tr in transactions:
        out += [0] * k(500) + [1] * k(30) + [0] * k(120) + [1] * k(300)
        for byte in tr:
            for i in range(8):
                low = 6 if (byte >> i) & 1 else 65
                out += [0] * k(low) + [1] * k(75 - low)
        out += [1] * k(100)
    return out


rom = [0x28, 0x6B, 0x1F, 0x07, 0x00, 0x00, 0x80]
rom.append(B.crc8_maxim(rom))
r = B.decode_onewire(ow_levels([[0xCC, 0x44], [0x33] + rom]), 1000)
kinds = [e["kind"] for e in r["events"]]
assert kinds[:4] == ["reset", "presence", "byte", "byte"], kinds
assert r["transactions"] == [[0xCC, 0x44], [0x33] + rom], r["transactions"]
names = [e["name"] for e in r["events"] if e["kind"] == "byte"]
assert names[:3] == ["SKIP ROM", "CONVERT T", "READ ROM"], names
assert r["crc"] and "правильний" in r["crc"][0] and r["dropped"] == 0 and r["error"] is None, r["crc"]
bad = rom[:7] + [rom[7] ^ 1]
assert "ПОМИЛКА" in B.decode_onewire(ow_levels([[0x33] + bad]), 1000)["crc"][0]
assert B.crc8_maxim([0x02, 0x1C, 0xB8, 0x01, 0x00, 0x00, 0x00]) == 0xA2   # приклад з Maxim AN27
assert B.decode_onewire(ow_levels([[0xCC]], us=2.0), 2000)["transactions"] == [[0xCC]]
assert B.decode_onewire([1, 0, 1], 10000)["error"]
# READ SCRATCHPAD (BE) лише на місці команди функції; байт BE у коді ROM - не команда (не хибна «ПОМИЛКА»)
pad = [0x50, 0x05, 0x4B, 0x46, 0x7F, 0xFF, 0x0C, 0x10]
pad.append(B.crc8_maxim(pad))
crc = B.decode_onewire(ow_levels([[0xCC, 0xBE] + pad]), 1000)["crc"]
assert len(crc) == 1 and crc[0].startswith("scratchpad") and "правильний" in crc[0], crc
rom_be = [0x28, 0xBE, 0x1F, 0x07, 0x00, 0x00, 0x80]
rom_be.append(B.crc8_maxim(rom_be))
crc = B.decode_onewire(ow_levels([[0x55] + rom_be + [0x44, 0, 0, 0, 0, 0, 0, 0, 0, 0]]), 1000)["crc"]
assert crc == [], crc
crc = B.decode_onewire(ow_levels([[0x55] + rom_be + [0xBE] + pad]), 1000)["crc"]
assert len(crc) == 1 and "правильний" in crc[0], crc

# ШІМ 1 кГц 25 %, 1 мкс на точку; серво 50 Гц 1,5 мс, 10 мкс на точку
pwm = ([0] * 100 + ([1] * 250 + [0] * 750) * 5)[:4900]
r = B.decode_pwm(pwm, 1000)
assert len(r["pulses"]) == 4 and abs(r["freq"][0] - 1000) < 1e-6 and abs(r["duty"][0] - 25) < 1e-9, r["freq"]
assert r["servo"] is None and abs(r["high"][0] - 250e-6) < 1e-12
servo = [0] * 50 + ([1] * 150 + [0] * 1850) * 3
r = B.decode_pwm(servo, 10000)
assert r["servo"] and abs(r["servo"]["width_s"] - 1.5e-3) < 1e-9 and abs(r["servo"]["angle"] - 90) < 1e-6, r
assert B.decode_pwm([0, 1, 1, 0], 1000)["error"]
print("bus decode test OK")
