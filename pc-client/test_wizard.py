"""Перевірка майстра test_session.py без приладу й без порту: вибір прошивки, перехід u2.0 → u2.1, збільшений кадр."""
import builtins
import json
import os
import sys
import tempfile

DIR = tempfile.mkdtemp(prefix="wizard_")
sys.argv = [sys.argv[0], "--dir=" + DIR]
import test_session as T  # noqa: E402

T.time.sleep = lambda _s: None
CAL = {"bias": [[1800 + i for i in range(9)], [1900 + i for i in range(9)]], "rate": [[50] * 9, [51] * 9]}


class Fake:
    """Прилад: налаштування, таблиця нуля й осцилограф зі збільшенням зупиненого кадру."""
    caps = {}

    def __init__(self, ver):
        self.ver, self.avg, self.lang, self.zoom, self.stopped = ver, 2, 1, 0, False
        self.cal = json.loads(json.dumps(CAL))
        self.scale_bug = self.sticky_zoom = False
        self.widen_first = self.crop = False
        self.gen_calls = []

    def version(self):
        return self.ver

    def settings(self):
        return {"звук": 1, "екран": 2, "старт": 0, "сон": 0, "usb": 1, "мова": self.lang, "усереднення": self.avg}

    def cal_get(self):
        return self.cal

    def gen_waves(self):
        return [(0, "SINE"), (1, "RECT")]

    def set_gen(self, *a):
        self.gen_calls.append(a)

    def set_scope_cfg(self, _v):
        pass

    def screen(self):
        return bytes(T.L.SCREEN_W * T.L.SCREEN_H * 2)

    def key(self, name):
        if self.stopped and name in ("LEFT", "RIGHT"):
            grow = (name == "RIGHT") != self.widen_first
            self.zoom += 1 if grow else -1

    def _send(self, text):
        if text == ":STOP":
            self.stopped = True
        elif text == ":RUN":
            self.stopped = False
            if not self.sticky_zoom:
                self.zoom = 0

    def scope(self):
        per, count = int(40000 / 2 ** self.zoom), 300
        if self.crop:                                   # HW4.0: той самий крок, видно менше точок
            per, count = 40000, min(300, int(300 / 2 ** self.zoom))
        volts = [2.0 if (i * per) % 1000000 < 250000 else 0.0 for i in range(count)]
        return {"valid": True, "period_ns": 40000 if self.scale_bug else per, "channels": [{"volts": volts}]}


def run(fw, tid, fake, answers=None):
    """Один крок майстра; answers - що «людина» відповідає по черзі (далі - Enter / «т»)."""
    T.S.state["firmware"] = fw
    T.DEV.d, T.DEV.kind = fake, "fork"
    T.DEV.close = lambda: None
    T.DEV.open = lambda _t=20.0: fake
    left = list(answers or [])

    def answer(prompt=""):
        a = left.pop(0) if left else ("т" if "[т/н]" in prompt else "")
        return a() or "" if callable(a) else a

    builtins.input = answer
    s = next(s for s in T.STEPS if s.tid == tid)
    assert fw in s.firmware, (tid, fw)
    try:
        s.fn()
    except T.Skip:
        T.S.result(tid, "ПРОП")
    return T.S.get(tid)


builtins.input = lambda _p="": ""
T.S.start()

# --- які кроки для якої прошивки
by = {fw: [s.tid for s in T.STEPS if fw in s.firmware] for fw in T.FIRMWARES.values()}
assert set(by["u2.0"]) - {"У12-до"} == set(by["u2.1"]) - {"У12", "У13", "У14"}
assert by["u2.0"][-1] != "У1" and by["u2.1"].index("У12") < by["u2.1"].index("У6"), "У12 - до кроків, що міняють налаштування"
assert not {"У12", "У13", "У14", "У12-до"} & (set(by["u17"]) | set(by["upstream"]))

# --- версія має збігатися з вибраною, результати різних прошивок не змішуються
assert run("u2.1", "У1", Fake("v2026.12.10-u2.1"))["status"] == "ТАК"
assert run("u2.0", "У1", Fake("v2026.12.10-u2.1"))["status"] == "НІ"
assert run("u17", "У1", Fake("v2026.10.1-u17"))["status"] == "ТАК"
T.S.state["firmware"] = "u2.1"
assert T.S.get("У1")["status"] == "ТАК"

# --- перехід u2.0 → u2.1
assert run("u2.1", "У12", Fake("x-u2.1"))["status"] == "ПРОП", "без запису з u2.0 крок не можна зарахувати"
assert run("u2.0", "У12-до", Fake("x-u2.0"))["status"] == "ТАК"
new = Fake("x-u2.1")
r = run("u2.1", "У12", new, ["т", lambda: setattr(new, "avg", 1)])
assert r["status"] == "ТАК", r
lost = Fake("x-u2.1")
lost.lang = 0
r = run("u2.1", "У12", lost, ["т", lambda: setattr(lost, "avg", 1)])
assert r["status"] == "НІ" and "мова 1→0" in r["detail"], r
moved = Fake("x-u2.1")
moved.cal["bias"][0][3] += 1
r = run("u2.1", "У12", moved, ["т", lambda: setattr(moved, "avg", 1)])
assert r["status"] == "НІ" and "таблиця нуля: інших чисел 1" in r["detail"], r
assert run("u2.1", "У12", Fake("x-u2.1"), ["т", ""])["status"] == "НІ", "зміна усереднення не збереглася"

# --- збільшений кадр
assert run("u2.1", "У14", Fake("x-u2.1"))["status"] == "ТАК"
f = Fake("x-u2.1")
f.widen_first = True
assert run("u2.1", "У14", f)["status"] == "ТАК"
f = Fake("x-u2.1")
f.scale_bug = True
assert run("u2.1", "У14", f)["status"] == "НІ", "неправильний масштаб часу"
f = Fake("x-u2.1")
f.sticky_zoom = True
assert run("u2.1", "У14", f)["status"] == "НІ", "пуск не скинув збільшення"
for widen_first in (False, True):
    f = Fake("x-u2.1")
    f.crop, f.widen_first = True, widen_first
    assert run("u2.1", "У14", f)["status"] == "ТАК", "HW4.0: час на точку не змінюється"
f = Fake("x-u2.1")
f.crop = f.sticky_zoom = True
assert run("u2.1", "У14", f)["status"] == "НІ", "HW4.0: пуск не скинув збільшення"
assert run("u2.1", "У13", Fake("x-u2.1"))["status"] == "ТАК"

# --- довільна форма: 100 Гц задає майстер, ще на синусі, до прохання вибрати ARBITRARY
f, seen = Fake("x-u2.1"), []
T.arb_wave.find_device_disks = lambda: [tempfile.mkdtemp(prefix="disk_")]
run("u2.1", "П12", f, [lambda: seen.extend(f.gen_calls) or "п"])
assert seen == [(True, 0, 100, 50, 2.0)], seen

# --- звіт і стара незакінчена сесія (ключі без прошивки)
md, zp = T.S.report()
text = open(md, encoding="utf-8").read()
assert "| u2.1 | У14 |" in text and "| u2.0 | У12-до |" in text and os.path.exists(zp)
T.S.logf.close()
old = dict(T.S.state, results={"У1": {"status": "ТАК", "detail": "", "when": "", "firmware": "u2.0"}}, notes={"У1": "ок"})
with open(T.STATE_PATH, "w", encoding="utf-8") as fh:
    json.dump(old, fh)
s2 = T.Session()
builtins.input = lambda _p="": "т"
s2.start()
assert list(s2.state["results"]) == ["u2.0:У1"] and s2.state["notes"] == {"u2.0:У1": "ок"}, s2.state
s2.logf.close()
print("майстер перевірки: гаразд")
