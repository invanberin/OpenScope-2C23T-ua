"""Перевірка клієнта для прошивки u2.0 без приладу: версія, журнал, режими мультиметра, пошук порту."""
from types import SimpleNamespace

import openscope_link as L

# Версія вибирає таблиці журналу; за замовчуванням - u17.
assert not L.is_u2("v2026.10.1-u17") and L.is_u2("v2026.12.4-u2.0") and L.is_u2("v2026.12.10-u2.1") and not L.is_u2(None)
assert L.describe_log(8, (4 << 16) | (5 << 8) | 6) == "НАЛАШТУВ.: ВНИЗ МОВА -> УСЕРЕДН."
L.set_firmware("v2026.12.4-u2.0")
assert L.FIRMWARE_U2 and L.SETTINGS_ROWS is L.SETTINGS_ROWS_U2
assert L.describe_log(8, (4 << 16) | (5 << 8) | 6) == "НАЛАШТУВ.: ВНИЗ СКИДАННЯ -> МОВА"
assert L.describe_log(8, (1 << 16) | (6 << 8) | 7) == "НАЛАШТУВ.: ВПРАВО МОВА -> USB"
assert L.describe_log(13, 1 << 16) == "калібрування нуля: старт"
assert L.describe_log(13, (0x12 << 16) | (9 << 8)) == "калібрування нуля: кінець, усе гаразд"
assert L.describe_log(13, (0x13 << 16) | (2 << 8) | 2) == \
    "калібрування нуля: помилка на діапазоні 3, таблицю не змінено, помилка каналів 0x2"
assert L.describe_log(15, 1) == "режим USB застосовано: COM"
assert L.describe_log(15, 7) == "режим USB застосовано: 7"
L.set_firmware("v2026.10.1-u17")
assert not L.FIRMWARE_U2 and L.describe_log(8, (1 << 16) | (6 << 8) | 7) == "НАЛАШТУВ.: ВПРАВО УСЕРЕДН. -> ЗАВАНТАЖУВАЧ"
assert L.describe_log(13, 0x14 << 16) == "калібрування нуля: скасовано кнопкою, таблицю повернуто"

# Режим 13 (°F) приходить у DMM? від u2.0; з ПК вибираються лише 0..7.
assert L.DMM_MODE_NAMES[13] == "TEMP-F" and len(L.DMM_MODES) == 8

# Пошук порту: OpenScope COM (0x5722) і ДИСК+COM u2.0 (0x5720, «Runtime Storage»).
from serial.tools import list_ports  # noqa: E402

real = list_ports.comports


def ports(*items):
    return lambda: [SimpleNamespace(device=dev, vid=vid, pid=pid, description=desc, product=desc)
                    for dev, vid, pid, desc in items]


try:
    list_ports.comports = ports(("/dev/ttyUSB0", 0x1A86, 0x7523, "USB Serial"),
                                ("/dev/ttyACM0", 0x2E3C, 0x5720, "Runtime Storage"))
    assert L.auto_port() == "/dev/ttyACM0"
    list_ports.comports = ports(("/dev/ttyACM1", 0x2E3C, 0x5722, "OpenScope COM"))
    assert L.auto_port() == "/dev/ttyACM1"
    list_ports.comports = ports(("/dev/ttyUSB0", 0x1A86, 0x7523, "USB Serial"))
    try:
        L.auto_port()
        raise SystemExit("port found where there is none")
    except L.LinkError:
        pass
finally:
    list_ports.comports = real
print("u2.0 client test OK")

# u2.0: телеметрія upstream, що накопичилась у приладі при закритому порті (~4 КБ «$DMM,...»),
# не заважає підключенню і відповідям.
class FakeSerial:
    def __init__(self, lines):
        self.lines = [l.encode() for l in lines]
        self.sent = []

    def readline(self):
        return self.lines.pop(0) if self.lines else b""

    def write(self, data):
        self.sent.append(data)


junk = ["$DMM,DCV,%d.000,V,OK\r\n" % i for i in range(180)] + ["$MODE,DMM\r\n"]
d = L.Device.__new__(L.Device)
d.ser = FakeSerial(junk + ["F2C23T,OpenScope-USB-2,v2026.12.4-u2.0\n", "$DMM,DCV,1.000,V,OK\r\n",
                           "VER,v2026.12.4-u2.0\n"])
assert d.idn().startswith("F2C23T,") and d.ser.sent == [b"*IDN?\n"]
assert d.version() == "v2026.12.4-u2.0"
d.ser = FakeSerial(["$DMM,DCV,1,V,OK\n"] * 700)
try:
    d.command("STATE?")
    raise AssertionError
except L.LinkError as e:
    assert "telemetry" in str(e)
L.set_firmware("v2026.10.1-u17")
print("u2.0 telemetry skip OK")
