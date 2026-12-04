"""Перевірка arb_wave: форми, правки, CSV у форматі прошивки, запис на «диск»."""
import math
import os
import tempfile

import arb_wave as A


def close(a, b, tol):
    return abs(a - b) <= tol


# --- усі готові форми: потрібна довжина, значення в 0…1, не пласкі
for name in A.PRESETS:
    for n in (2, 64, 256, 2048):
        v = A.preset(name, n)
        assert len(v) == n, name
        assert all(0.0 <= x <= 1.0 + 1e-12 for x in v), name
    s = A.stats(A.preset(name, 256))
    assert not s["flat"], name
    if name != "damped":                                         # згасаючий - навколо середини
        assert s["min"] <= 5 and s["max"] >= 250, (name, s)

sine = A.preset("sine", 64)
assert close(sine[0], 0.5, 1e-12) and close(sine[16], 1.0, 1e-12) and close(sine[48], 0.0, 1e-12)
sq = A.preset("square", 100, duty=25)
assert sum(sq) == 25 and sq[0] == 1.0 and sq[99] == 0.0
tri = A.preset("triangle", 100)
assert tri[0] == 0.0 and close(tri[50], 1.0, 1e-12) and close(tri[25], 0.5, 1e-12)
assert A.preset("triangle", 10, sym=100) == A.preset("saw_up", 10)
assert A.preset("triangle", 10, sym=0) == A.preset("saw_down", 10)
st = A.preset("steps", 8, steps=4)
assert st == [0, 0, 1 / 3, 1 / 3, 2 / 3, 2 / 3, 1, 1]
assert A.preset("noise", 50, seed=3) == A.preset("noise", 50, seed=3) != A.preset("noise", 50, seed=4)
try:
    A.preset("nope")
    raise AssertionError
except ValueError:
    pass

# --- правки
v = [0.0, 0.25, 1.0, 0.5]
assert A.invert(v) == [1.0, 0.75, 0.0, 0.5]
assert A.mirror(v) == [0.5, 1.0, 0.25, 0.0]
assert A.shift(v, 1) == [0.5, 0.0, 0.25, 1.0] and A.shift(v, -1) == [0.25, 1.0, 0.5, 0.0] and A.shift(v, 4) == v
assert A.normalize([2, 4, 6]) == [0.0, 0.5, 1.0] and A.normalize([3, 3]) == [0.5, 0.5]
sm = A.smooth([0, 0, 3, 0, 0], 1)
assert sm == [0, 1, 1, 1, 0]
assert A.smooth([1, 0, 0, 0, 0, 0, 1], 1)[0] == 2 / 3        # по колу
assert close(sum(A.smooth(sine, 3)), sum(sine), 1e-9)          # середнє зберігається
assert A.resample([0, 1], 4) == [0, 0.5, 1, 0.5]                # по колу, як прилад
assert A.resample(v, 4) == v and A.resample([], 5) == []
d = A.draw_segment([0.0] * 6, 4, 1.0, 1, 0.25)
assert d == [0.0, 0.25, 0.5, 0.75, 1.0, 0.0]
assert A.draw_segment([0.0] * 3, -5, 2.0, 9, 2.0) == [1.0, 1.0, 1.0]   # обрізання

# --- CSV: прилад читає рівно те, що записали
for name in ("sine", "cardio", "noise", "steps"):
    for n in (1, 7, 256, 2048):
        v = A.preset(name, n) if n > 1 else [0.3]
        text = A.csv_text(v)
        assert A.firmware_parse(text) == A.to_bytes(v), (name, n)
        assert "-" not in text and "." not in text and "," not in text
for bad in ([], [0.5] * 2049):
    try:
        A.csv_text(bad)
        raise AssertionError
    except ValueError:
        pass
assert A.to_bytes([-0.2, 0, 0.5, 1, 1.7]) == [0, 0, 128, 255, 255]

# поведінка прошивки, від якої застерігає модуль
assert A.firmware_parse("1.5\n-3\n") == [1, 5, 3]              # крапка і мінус - роздільники
assert A.firmware_parse("value\n300\n7") == [255, 7]           # >255 обрізається, кінець без \n
assert A.firmware_parse("ch1,ch2\n") == [1, 2]                 # цифри в заголовку - зайві точки
assert len(A.firmware_parse("1\n" * 3000)) == 2048

# --- вихід приладу: 2048 точок, вузли форми на місці
b = A.to_bytes(A.preset("sine", 64))
out = A.device_output(b)
assert len(out) == 2048 and all(out[i * 32] == b[i] for i in range(64))
assert out[16] == (b[0] + b[1] + 1) // 2 or abs(out[16] - (b[0] + b[1]) / 2) <= 1
assert A.device_output([77]) == [77] * 2048 and A.device_output([]) == [0] * 2048
assert A.device_output(list(range(256)) * 8) == list(range(256)) * 8

# --- імпорт довільних файлів
v, note = A.import_text("12\n200\n255\n0\n")
assert A.to_bytes(v) == [12, 200, 255, 0] and "формат приладу" in note
v, note = A.import_text("t,u\n0.0,-1.5\n0.1,0.0\n0.2,1.5\n")
assert v == [0.0, 0.5, 1.0] and "розтягнуто" in note
v, note = A.import_text("\n".join(str(math.sin(i / 10)) for i in range(5000)))
assert len(v) == 2048 and "перераховано" in note
try:
    A.import_text("a,b\nc,d\n")
    raise AssertionError
except ValueError:
    pass

# --- імена
assert A.check_name("SINE") == "" and A.check_name("my_wav-1") == ""
assert A.check_name("") and A.check_name("toolong12") and A.check_name("пила") and A.check_name("a b")

# --- запис на «диск»: межа 8 файлів, перезапис, приховані не рахуються
with tempfile.TemporaryDirectory() as disk:
    for i in range(7):
        A.write_to_disk(disk, "W%d" % i, A.preset("sine", 16))
    open(os.path.join(disk, "._W0.csv"), "w").close()             # супутник macOS
    open(os.path.join(disk, "notes.txt"), "w").close()
    assert len(A.disk_csv_files(disk)) == 7
    p = A.write_to_disk(disk, "cardio", A.preset("cardio", 512))
    with open(p) as f:
        assert A.firmware_parse(f.read()) == A.to_bytes(A.preset("cardio", 512))
    try:
        A.write_to_disk(disk, "ninth", [0.5])
        raise AssertionError
    except ValueError as e:
        assert "8" in str(e)
    A.write_to_disk(disk, "CARDIO", [0.0, 1.0])                   # той самий файл, інший регістр
    assert len(A.disk_csv_files(disk)) == 8
    with open(os.path.join(disk, "cardio.csv")) as f:
        assert f.read() == "0\n255\n"
    try:
        A.write_to_disk(disk, "bad name", [0.5])
        raise AssertionError
    except ValueError:
        pass

assert isinstance(A.find_device_disks(), list)
print("arb_wave: форми, правки, CSV як у прошивці, вихід приладу, імпорт, запис на диск - OK")
