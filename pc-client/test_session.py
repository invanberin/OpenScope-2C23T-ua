"""Покрокова перевірка FNIRSI 2C23T на приладі: програма робить і перевіряє все сама, людина лише виконує
фізичні дії, про які її просять (перемкнути, натиснути, під'єднати щуп, подивитися на екран).

Запуск (програму 2C23T Control перед цим закрити - вона тримає порт):
    python3 test_session.py [--port=/dev/ttyACM0] [--dir=тека-для-звітів]
Спершу питає, яку прошивку прошито (u2.1, u2.0, u17 або чиста upstream), і показує список кроків. Кожен крок
можна пропустити («п»), сесію - перервати («в») і продовжити пізніше: стан зберігається, і наступний
запуск пропонує продовжити з того місця (зручно, коли між кроками треба перепрошити прилад).

Результат - тека журнали/перевірка-<дата-час>/: звіт.md (таблиця У1-У14, П1-П19 для GitHub), журнал
сесії, знімки екрана, кадри осцилографа в CSV, звіти автотесту, і архів .zip усього цього - його можна
просто прикріпити до issue: https://github.com/invanberin/OpenScope-2C23T-ua/issues

Як перевіряється без людини: журнал подій приладу (LOG?) відрізняє фізичні кнопки від натискань з ПК,
записує кроки в меню налаштувань, кожен писк прозвонки з тривалістю, застосування режиму USB і старт
прошивки (тобто перезапуск); вимірювання й спектр рахуються з кадру тим самим кодом, що в 2C23T Control.
"""
import json
import math
import os
import subprocess
import sys
import threading
import time
import traceback
import zipfile

import arb_wave
import bus_decode as BD
import openscope_link as L
import scope_math as SM
import upstream_link as U

HERE = os.path.dirname(os.path.abspath(__file__))
FLAGS = dict((a.split("=", 1) + [""])[:2] for a in sys.argv[1:] if a.startswith("--"))
LOGS = FLAGS.get("--dir") or os.path.join(HERE, "журнали")
STATE_PATH = os.path.join(LOGS, "перевірка-стан.json")
UPGRADE_PATH = os.path.join(LOGS, "перед-оновленням.json")   # У12: що було збережено на u2.0
PORT_OVERRIDE = FLAGS.get("--port") or None

PID_NAMES = {0x5720: "ДИСК+COM (2E3C:5720)", 0x5722: "COM (2E3C:5722)", 0x5723: "ДИСК (2E3C:5723)"}
FIRMWARES = {"1": "u2.1", "2": "u2.0", "3": "u17", "4": "upstream"}


# =============================================================================================
# Сесія: стан, журнал, звіт
# =============================================================================================
class Session:
    def __init__(self):
        self.state = None
        self.out = None
        self.logf = None

    def start(self):
        old = None
        if os.path.exists(STATE_PATH):
            try:
                with open(STATE_PATH, encoding="utf-8") as f:
                    old = json.load(f)
            except (OSError, ValueError):
                old = None
        if old and os.path.isdir(old.get("out", "")):
            done = sum(1 for r in old["results"].values() if r["status"] != "ПРОП")
            if ask_yes("Є незакінчена перевірка (%s, виконано кроків: %d). Продовжити її?" % (old["started"], done)):
                self.state = old
                for part in ("results", "notes"):    # до u2.1 ключем був лише номер кроку, без прошивки
                    for k in [k for k in old[part] if ":" not in k]:
                        v = old[part].pop(k)
                        fw = v.get("firmware") if part == "results" else self._note_fw(old, k)
                        old[part]["%s:%s" % (fw or "?", k)] = v
        if self.state is None:
            out = os.path.join(LOGS, "перевірка-" + time.strftime("%Y%m%d-%H%M%S"))
            os.makedirs(out, exist_ok=True)
            self.state = {"started": time.strftime("%Y-%m-%d %H:%M"), "out": out, "results": {},
                          "notes": {}, "firmware": None}
        self.out = self.state["out"]
        self.logf = open(os.path.join(self.out, "журнал-сесії.txt"), "a", encoding="utf-8")
        self.save()

    def save(self):
        os.makedirs(os.path.dirname(STATE_PATH), exist_ok=True)
        with open(STATE_PATH, "w", encoding="utf-8") as f:
            json.dump(self.state, f, ensure_ascii=False, indent=1)

    def log(self, text):
        print(text)
        if self.logf:
            self.logf.write(time.strftime("%H:%M:%S  ") + text + "\n")
            self.logf.flush()

    @staticmethod
    def _note_fw(old, tid):
        return next((k.split(":", 1)[0] for k in old["results"] if k.endswith(":" + tid)), None)

    def rkey(self, tid):
        """Той самий крок на різних прошивках - різні результати."""
        return "%s:%s" % (self.state.get("firmware") or "?", tid)

    def get(self, tid):
        """Результат кроку для прошивки, яка зараз у приладі, або None."""
        return self.state["results"].get(self.rkey(tid))

    def result(self, tid, status, detail=""):
        """status: ТАК / НІ / ПРОП / ДИВ (треба подивитися людині) / ЧАСТКОВО."""
        self.state["results"][self.rkey(tid)] = {"status": status, "detail": detail, "when": time.strftime("%Y-%m-%d %H:%M"),
                                      "firmware": self.state.get("firmware")}
        self.save()
        self.log("  → %s %s%s" % (tid, status, (": " + detail) if detail else ""))

    def path(self, name):
        return os.path.join(self.out, name)

    def report(self):
        rows = ["# Перевірка FNIRSI 2C23T на приладі", "",
                "Почато: %s. Програма: 2C23T Control (test_session.py). Прошивки в сесії: %s." % (
                    self.state["started"], ", ".join(sorted(set(r.get("firmware") or "?" for r in
                                                                 self.state["results"].values()))) or "-"),
                "", "| Прошивка | № | Що | Результат | Подробиці |", "|---|---|---|---|---|"]
        used = sorted(set(k.split(":", 1)[0] for k in self.state["results"]))
        missing = []
        for fw in used:
            for step in STEPS:
                r = self.state["results"].get("%s:%s" % (fw, step.tid))
                if not r:
                    if fw in step.firmware:
                        missing.append("%s (%s)" % (step.tid, fw))
                    continue
                note = self.state["notes"].get("%s:%s" % (fw, step.tid), "")
                det = r["detail"] + ((" Примітка: " + note) if note else "")
                rows.append("| %s | %s | %s | %s | %s |" % (fw, step.tid, step.title, r["status"], det.replace("|", "/")))
        rows += ["", "Невиконані кроки: " + (", ".join(missing) or "немає"), ""]
        with open(self.path("звіт.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(rows))
        zpath = self.out.rstrip(os.sep) + ".zip"
        with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as z:
            for root, _dirs, files in os.walk(self.out):
                for fn in files:
                    full = os.path.join(root, fn)
                    z.write(full, os.path.relpath(full, os.path.dirname(self.out)))
        return self.path("звіт.md"), zpath


S = Session()


# =============================================================================================
# Розмова з людиною
# =============================================================================================
class Skip(Exception):
    pass


class Quit(Exception):
    pass


def ask(text):
    """Попросити дію. Enter - зроблено, «п» - пропустити крок, «в» - вийти (стан збережеться)."""
    print()
    for line in text.strip().split("\n"):
        print("  ▶ " + line.strip())
    a = input("    [Enter - готово, п - пропустити, в - вийти] ").strip().lower()
    if a in ("п", "p", "s"):
        raise Skip()
    if a in ("в", "q", "x"):
        raise Quit()


def ask_yes(text):
    while True:
        a = input("  ? %s [т/н] " % text).strip().lower()
        if a in ("т", "так", "y", "yes", "д"):
            return True
        if a in ("н", "ні", "n", "no"):
            return False
        if a in ("в", "q"):
            raise Quit()


def ask_note(tid):
    t = input("    Примітка (Enter - без примітки): ").strip()
    if t:
        S.state["notes"][S.rkey(tid)] = t
        S.save()


# =============================================================================================
# Прилад
# =============================================================================================
def device_ports():
    """[(порт, PID)] портів приладу (VID 2E3C)."""
    from serial.tools import list_ports
    if PORT_OVERRIDE:
        return [(PORT_OVERRIDE, 0x5722)] if os.path.exists(PORT_OVERRIDE) or PORT_OVERRIDE.upper().startswith("COM") \
            else []
    return [(p.device, p.pid) for p in list_ports.comports() if p.vid == L.OPENSCOPE_VID]


def wait_port(timeout=30.0, gone_first=False):
    """Дочекатися порту приладу (за потреби - спершу його зникнення). Повертає (порт, PID) або None."""
    end = time.monotonic() + timeout
    if gone_first:
        while time.monotonic() < end and device_ports():
            time.sleep(0.3)
    while time.monotonic() < end:
        ports = device_ports()
        if ports:
            time.sleep(0.8)                        # дати ОС доробити порт
            return ports[0]
        time.sleep(0.3)
    return None


class Dev:
    """Відкритий прилад: d - Device (форк) або UpstreamDevice."""

    def __init__(self):
        self.d = None
        self.port = None
        self.kind = None

    def open(self, timeout=20.0):
        if self.d:
            return self.d
        found = wait_port(timeout)
        if not found:
            raise RuntimeError("порт приладу не з'явився - кабель, режим USB COM або ДИСК+COM?")
        self.port = found[0]
        d = L.Device(self.port)
        try:
            d.idn()
            self.kind = "fork"
            d.version()
        except L.LinkError:
            if not d.saw_upstream:
                d.close()
                raise
            d.close()
            d = U.UpstreamDevice(self.port)
            d.identify()
            self.kind = "upstream"
        self.d = d
        return d

    def close(self):
        if self.d:
            try:
                self.d.close()
            except Exception:                      # noqa: BLE001
                pass
        self.d = None


DEV = Dev()


def fork():
    d = DEV.open()
    if DEV.kind != "fork":
        raise Skip()
    return d


def key(name, pause=0.35):
    DEV.d.key(name)
    time.sleep(pause)


def log_flush():
    try:
        DEV.d.log()
    except L.LinkError:
        pass


def log_records():
    return DEV.d.log()[2]


def snapshot(name):
    """PNG екрана приладу (форк, SCREEN?) у теку сесії."""
    import struct
    import zlib
    raw = DEV.d.screen()
    rows = []
    for y in range(L.SCREEN_H):
        row = bytearray(b"\x00")
        base = y * L.SCREEN_W * 2
        for x in range(L.SCREEN_W):
            v = raw[base + x * 2] | (raw[base + x * 2 + 1] << 8)
            row += bytes(((v >> 11) << 3, ((v >> 5) & 63) << 2, (v & 31) << 3))
        rows.append(bytes(row))

    def chunk(t, b):
        return struct.pack(">I", len(b)) + t + b + struct.pack(">I", zlib.crc32(t + b) & 0xFFFFFFFF)

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", L.SCREEN_W, L.SCREEN_H, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"".join(rows), 6)) + chunk(b"IEND", b""))
    os.makedirs(S.path("екрани"), exist_ok=True)
    path = os.path.join(S.path("екрани"), name + ".png")
    with open(path, "wb") as f:
        f.write(png)
    return path


SCOPE_BASE = [14, 0, 1, 0, 128, 0, 1, 0, 5, 1, 0, 1, 0, 5, 1, 0]   # 2 мс/под, AUTO, CH1 фронт, 1 В/под DC


def scope_cfg(**over):
    v = list(SCOPE_BASE)
    names = {"tb": 0, "tmode": 1, "src": 2, "edge": 3, "level": 4, "vdiv1": 8, "dc1": 9, "vdiv2": 13, "dc2": 14,
             "en2": 11}
    for k, val in over.items():
        v[names[k]] = val
    DEV.d.set_scope_cfg(v)


def tb_index(name):
    return L.TIMEBASES.index(name)


def capture(settle=1.2):
    time.sleep(settle)
    return DEV.d.scope_all()


def save_frame(name, a):
    os.makedirs(S.path("кадри"), exist_ok=True)
    path = os.path.join(S.path("кадри"), name + ".csv")
    L.save_csv(path, a)
    return path


def go(mode):
    key({"dmm": "MOVE_LONG", "scope": "F2_LONG", "gen": "F3_LONG", "settings": "F4_LONG"}[mode], 1.0)


def run_autotest(args, title):
    """autotest.py окремим процесом (порт на цей час звільняємо). Повертає (пройдено, усього, тека)."""
    DEV.close()
    port = wait_port(15)
    if not port:
        raise RuntimeError("порт приладу не знайдено")
    S.log("  запускаю autotest.py %s - %s ..." % (" ".join(args), title))
    r = subprocess.run([sys.executable, os.path.join(HERE, "autotest.py"), port[0]] + args, cwd=HERE,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1800)
    out = r.stdout
    with open(S.path("autotest-%s.txt" % title), "w", encoding="utf-8") as f:
        f.write(out + ("\n--- stderr ---\n" + r.stderr if r.stderr else ""))
    passed = total = None
    folder = ""
    for line in out.splitlines():
        if line.startswith("Підсумок:"):
            nums = [int(x) for x in line.replace(".", " ").split() if x.isdigit()]
            if len(nums) >= 2:
                passed, total = nums[0], nums[1]
        if "Звіт і файли:" in line:
            folder = line.split("Звіт і файли:", 1)[1].strip()
    bad = [ln[4:].strip() for ln in out.splitlines() if ln.startswith("НІ  ")]
    return passed, total, folder, bad


# =============================================================================================
# Кроки
# =============================================================================================
class Step:
    def __init__(self, tid, title, firmware, fn, needs=""):
        self.tid, self.title, self.firmware, self.fn, self.needs = tid, title, firmware, fn, needs


STEPS = []


def step(tid, title, firmware=("u2.0",), needs="", only=False):
    """Усе, що для u2.0, годиться й для u2.1, якщо не вказано only=True."""
    if "u2.0" in firmware and not only:
        firmware = ("u2.1",) + tuple(firmware)

    def wrap(fn):
        STEPS.append(Step(tid, title, firmware, fn, needs))
        return fn
    return wrap


# ---------------------------------------------------------------- прошивка форку
@step("У1", "Прошивка запускається, версія правильна", ("u2.0", "u17"))
def s_version():
    d = fork()
    ver = d.version()
    want = "-" + S.state["firmware"]
    st = d.settings()
    S.result("У1", "ТАК" if ver.endswith(want) else "НІ", "VER? = %s, налаштування читаються (%d полів)" % (ver, len(st)))


@step("П1", "Порт знаходиться сам (за USB ID)", ("u2.0", "u17"))
def s_autoport():
    fork()
    try:
        p = L.auto_port() if not PORT_OVERRIDE else PORT_OVERRIDE
        pid = dict(device_ports()).get(p)
        S.result("П1", "ТАК", "%s, %s" % (p, PID_NAMES.get(pid, "PID %s" % (hex(pid) if pid else "?"))))
    except L.LinkError as e:
        S.result("П1", "НІ", str(e))


def upgrade_diff(before, now, skip=()):
    """Чим налаштування й таблиця нуля відрізняються від збережених перед оновленням: список рядків."""
    out = ["%s %d→%d" % (k, v, now["settings"].get(k, -1)) for k, v in before["settings"].items()
           if k not in skip and now["settings"].get(k) != v]
    n = sum(1 for part in ("bias", "rate") for a, b in zip(before["cal"][part], now["cal"][part])
            for x, y in zip(a, b) if x != y)
    if n:
        out.append("таблиця нуля: інших чисел %d з 36" % n)
    return out


def read_kept(d):
    return {"settings": d.settings(), "cal": d.cal_get()}


@step("У12", "Перехід з u2.0: мова, USB, усереднення й калібрування збереглися", ("u2.1",))
def s_upgrade():
    if not os.path.exists(UPGRADE_PATH):
        print("    Немає збереженого стану з u2.0. Його записує крок У12-до, коли в приладі ще u2.0.")
        raise Skip()
    with open(UPGRADE_PATH, encoding="utf-8") as f:
        before = json.load(f)
    d = fork()
    if not ask_yes("Стан на u2.0 записано %s. Після цього u2.1 прошито, а налаштування не змінювали?" % before["when"]):
        raise Skip()
    lost = upgrade_diff(before, read_kept(d))
    # друга половина: перше збереження у новому форматі й читання після вимкнення
    avg = 1 if before["settings"]["усереднення"] != 1 else 2
    ask("Змініть усереднення: осцилограф → довге CH1 → Усереднення → %s.\n"
        "Вимкніть прилад кнопкою живлення, зачекайте 3 с, увімкніть. Потім Enter." % L.Device.AVG_VALUES[avg])
    DEV.close()
    d = DEV.open(40)
    now = read_kept(d)
    lost2 = upgrade_diff(before, now, skip=("усереднення",))
    if now["settings"]["усереднення"] != avg:
        lost2.append("усереднення: чекаю %d, є %d" % (avg, now["settings"]["усереднення"]))
    S.result("У12", "НІ" if lost or lost2 else "ТАК", "після прошивання: %s; після зміни й вимкнення: %s" % (
        ", ".join(lost) or "усе збереглося", ", ".join(lost2) or "усе збереглося"))


@step("У6", "Фізичні ВГОРУ/ВНИЗ у сітці налаштувань", ("u2.0", "u17"))
def s_phys_keys():
    fork()
    go("settings")
    log_flush()
    ask("На ПРИЛАДІ натисніть фізичну кнопку ВНИЗ двічі, потім ВГОРУ один раз (повільно, ~1 с між\n"
        "натисканнями). Потім Enter тут.")
    recs = log_records()
    nav = [L.NAV_KEYS[data >> 16] for _ms, kind, data in recs if kind == 8]
    phys = sum(1 for _ms, kind, _d in recs if kind == 4)
    ok = nav == ["ВНИЗ", "ВНИЗ", "ВГОРУ"]
    S.result("У6", "ТАК" if ok else "НІ", "кроки в журналі: %s; фізичних подій кнопок: %d" % (", ".join(nav) or "немає", phys))
    go("scope")


@step("У9", "Прозвонка: один писк на замикання, безперервний при утриманні", ("u2.0", "u17"),
      "щупи мультиметра")
def s_continuity():
    d = fork()
    go("dmm")
    d.set_dmm_mode(7)
    time.sleep(0.8)
    log_flush()
    ask("Щупи мультиметра (COM і V/Ω). Зробіть 5 коротких замикань щупів (кожне ~0,3 с, паузи ≥1 с),\n"
        "потім замкніть і тримайте 3 с, роз'єднайте. Потім Enter тут.")
    time.sleep(0.8)
    recs = [(ms, data) for ms, kind, data in log_records() if kind == 14]
    starts = [data for _ms, data in recs if data >> 20 == 6]
    ends = [(data & 0xFFFF) for _ms, data in recs if data >> 20 == 7]
    long_ok = bool(ends) and max(ends) >= 2000
    ok = len(starts) == 6 and long_ok
    heard = ask_yes("Чули рівно один писк на кожне коротке замикання і безперервний при утриманні?")
    S.result("У9", "ТАК" if ok and heard else "НІ",
             "писків у журналі: %d (чекаю 6), найдовший %s мс; на слух: %s" % (
                 len(starts), max(ends) if ends else "-", "так" if heard else "ні"))
    d.set_dmm_mode(1)


@step("У7", "Усереднення зменшує шум, AVG у рядку стану", ("u2.0",))
def s_average():
    d = fork()
    go("scope")
    scope_cfg(vdiv1=0, vdiv2=0, dc1=1, dc2=1, tb=tb_index("1MS"))   # 20 мВ/под - шум видно
    ask("Від'єднайте все від входів осцилографа. На приладі ВИМКНІТЬ усереднення, якщо воно ввімкнене\n"
        "(довге CH1 → Усереднення → ВИМК). Потім Enter.")

    def noise():
        vals = []
        for _ in range(4):
            a = capture(0.6)
            v = a["channels"][0]["volts"]
            m = sum(v) / len(v)
            vals.append(math.sqrt(sum((x - m) ** 2 for x in v) / len(v)))
        return sum(vals) / len(vals)

    n0 = noise()
    ask("Тепер увімкніть усереднення 16: довге CH1 → Усереднення → 16. Потім Enter.")
    time.sleep(2)
    n1 = noise()
    snapshot("усереднення-16")
    seen = ask_yes("На приладі в рядку стану є позначка AVG 16?")
    ratio = n1 / n0 if n0 else 1.0
    ok = ratio < 0.7 and seen
    S.result("У7", "ТАК" if ok else "НІ", "шум CH1 (σ) без усереднення %.2f мВ, з 16: %.2f мВ (у %.1f раза менше); "
             "AVG на екрані: %s" % (n0 * 1e3, n1 * 1e3, 1 / ratio if ratio else 0, "так" if seen else "ні"))
    ask("Вимкніть усереднення назад (довге CH1 → Усереднення → ВИМК). Потім Enter.")


@step("У4", "Режими USB: ДИСК+COM, COM, ДИСК", ("u2.0",), "кабель USB")
def s_usb_modes():
    fork()
    res = []
    for mode, want_pid, want_disk in (("ДИСК+COM", 0x5720, True), ("COM", 0x5722, False)):
        DEV.close()
        ask("На приладі: Налаштування → USB → %s. Потім Enter (прилад перепідключиться ~1,2 с)." % mode)
        found = wait_port(20, gone_first=False)
        time.sleep(2.5)
        found = wait_port(10)
        disks = arb_wave.find_device_disks()
        pid = found[1] if found else None
        ok = found is not None and pid == want_pid and (bool(disks) == want_disk)
        res.append("%s: порт %s, %s, диск %s" % (mode, found[0] if found else "немає", PID_NAMES.get(pid, hex(pid or 0)),
                                                ", ".join(disks) or "немає"))
        if found:
            try:
                d = DEV.open(5)
                applied = [L.describe_log(k, data) for _ms, k, data in d.log()[2] if k == 15]
                if applied:
                    res[-1] += "; журнал: " + applied[-1]
            except Exception:                       # noqa: BLE001
                pass
        if not ok:
            res[-1] += " - НЕ ТАК"
    DEV.close()
    ask("Тепер: Налаштування → USB → ДИСК (порту не буде). Зачекайте 3 с і натисніть Enter.")
    time.sleep(2)
    ports = device_ports()
    disks = arb_wave.find_device_disks()
    res.append("ДИСК: порт %s, диск %s" % ("є - НЕ ТАК" if ports else "немає", ", ".join(disks) or "немає"))
    ask("Поверніть COM на приладі: Налаштування → USB → COM. Потім Enter.")
    back = wait_port(20)
    ok = all("НЕ ТАК" not in r for r in res) and not ports and bool(disks) and back
    S.result("У4", "ТАК" if ok else "НІ", "; ".join(res))


@step("У3", "Мова й режим USB зберігаються після вимкнення", ("u2.0", "u17"))
def s_persist():
    d = fork()
    before = d.settings()
    log_flush()
    DEV.close()
    ask("Вимкніть прилад кнопкою живлення, зачекайте 3 с, увімкніть. Потім Enter.")
    found = wait_port(40)
    if not found:
        S.result("У3", "НІ", "після ввімкнення порт не з'явився")
        return
    d = DEV.open()
    after = d.settings()
    restarted = any(k == 1 for _ms, k, _d in d.log()[2])
    same = {k: before[k] for k in ("мова", "usb")} == {k: after[k] for k in ("мова", "usb")}
    S.result("У3", "ТАК" if same else "НІ", "мова %d→%d, usb %d→%d; старт прошивки в журналі: %s" % (
        before["мова"], after["мова"], before["usb"], after["usb"], "так" if restarted else "не видно"))


@step("У2", "Переклад: знімки всіх основних екранів", ("u2.0",))
def s_translation():
    d = fork()
    shots = []
    go("dmm")
    for m, name in enumerate(L.DMM_MODES):
        d.set_dmm_mode(m)
        time.sleep(0.6)
        shots.append(snapshot("мультиметр-%d-%s" % (m, name)))
    go("scope")
    shots.append(snapshot("осцилограф"))
    key("MENU", 0.8)
    shots.append(snapshot("осцилограф-меню"))
    key("MENU", 0.5)
    go("gen")
    for num, name in d.gen_waves():
        d.set_gen(False, num, 1000, 50, 2.0)
        time.sleep(0.5)
        shots.append(snapshot("генератор-%02d-%s" % (num, name.replace(" ", "_"))))
    go("settings")
    shots.append(snapshot("налаштування"))
    page = S.path("екрани.html")
    with open(page, "w", encoding="utf-8") as f:
        f.write("<html><meta charset='utf-8'><body style='background:#222;color:#ddd;font-family:sans-serif'>"
                "<h2>Екрани приладу (%d)</h2>" % len(shots))
        for p in shots:
            rel = os.path.relpath(p, S.out)
            f.write("<figure style='display:inline-block;margin:6px'><img src='%s' width=480>"
                    "<figcaption>%s</figcaption></figure>" % (rel, os.path.basename(p)))
        f.write("</body></html>")
    try:
        import webbrowser
        webbrowser.open("file://" + os.path.abspath(page))
    except Exception:                               # noqa: BLE001
        pass
    print("    Знімки: %s (відкрито в браузері, якщо вийшло)" % page)
    ok = ask_yes("Усі написи українською, нічого не вилазить за картки й кнопки?")
    ask_note("У2")
    S.result("У2", "ТАК" if ok else "НІ", "%d знімків, сторінка екрани.html; оцінка людини. Діалоги й меню "
             "Bode/FFT не знімались автоматично - перевірте їх руками" % len(shots))
    go("scope")


@step("П3", "Калібрування нуля всіх діапазонів (CAL:ZERO)", ("u2.0", "u17"))
def s_cal_zero():
    d = fork()
    if not ask_yes("Калібрування змінить таблицю нуля в приладі (копія таблиці збережеться в теку сесії). "
                   "Запускати?"):
        raise Skip()
    ask("Від'єднайте все від входів осцилографа (або замкніть щупи на їхню землю). Потім Enter.")
    with open(S.path("калібрування-до.json"), "w", encoding="utf-8") as f:
        json.dump(d.cal_get(), f)
    go("scope")
    d.cal_zero_start()
    st = None
    end = time.monotonic() + 180
    while time.monotonic() < end:
        time.sleep(2)
        st = d.cal_zero_status()
        print("    калібрування: %s, діапазон %d" % (d.CAL_STATES[st["state"]], st["range"] + 1))
        if st["state"] not in (0, 1):
            break
    if not st or st["state"] != 2:
        S.result("П3", "НІ", "стан: %s" % (d.CAL_STATES[st["state"]] if st else "немає відповіді"))
        return
    worst = max(abs(v) for ch in st["after"] for v in ch)
    with open(S.path("калібрування-після.json"), "w", encoding="utf-8") as f:
        json.dump({"table": d.cal_get(), "status": st}, f)
    S.result("П3", "ТАК" if worst <= 1.0 else "НІ", "найбільший залишковий зсув %.1f відліку (чекаю ≤ 1)" % worst)


@step("П2", "Автотест без щупів (autotest.py)", ("u2.0", "u17"))
def s_autotest():
    fork()
    ask("Від'єднайте все від входів осцилографа. Автотест триває ~3-4 хв, прилад перемикатиметься сам.\nEnter - почати.")
    passed, total, folder, bad = run_autotest([], "без-щупів")
    if total is None:
        S.result("П2", "НІ", "автотест не дійшов до підсумку - див. autotest-без-щупів.txt")
        return
    S.result("П2", "ТАК" if passed == total else "ЧАСТКОВО", "%d з %d; невдалі: %s" % (passed, total, "; ".join(bad) or "немає"))


@step("П15", "Петля генератор → CH1: період, шпаруватість, фронти; спектр", ("u2.0", "u17"), "один щуп")
def s_loop():
    fork()
    ask("Щуп CH1 (перемикач на щупі x1) - на вихід генератора приладу, затискач землі - на землю\n"
        "генератора. Потім Enter.")
    passed, total, folder, bad = run_autotest(["--loop", "--only=loop"], "петля")
    S.result("П15", "ТАК" if total and passed == total else "НІ",
             "%s з %s перевірок; невдалі: %s; кадри CSV у теці автотесту %s" % (passed, total, "; ".join(bad) or "немає",
                                                                         os.path.basename(folder)))


@step("П7", "Спектр: пік синуса 1 кГц, непарні гармоніки меандру, Flat-top ±1 %", ("u2.0", "u17"), "один щуп")
def s_spectrum():
    d = fork()
    if not S.get("П15"):
        ask("Щуп CH1 (x1) - на вихід генератора приладу, земля - на землю генератора. Потім Enter.")
    waves = {n.upper(): i for i, n in d.gen_waves()}
    go("gen")
    d.set_gen(True, waves["SINE"], 1000, 50, 2.0)
    time.sleep(0.5)
    go("scope")
    scope_cfg(tb=tb_index("200US"), vdiv1=5, dc1=1, level=128 + 13)     # 8 мкс/відлік: кадр 16 мс, гармоніки до 62 кГц
    a = capture(1.5)
    save_frame("спектр-синус-1кГц", a)
    v = a["channels"][0]["volts"]
    spec = SM.spectrum(v, a["period_ns"], "Flat-top")
    pk = SM.peaks(spec, 3)
    f0 = pk[0][0] if pk else 0
    p = SM.pulse(v, a["period_ns"])
    rms_t = p["ac_rms"] if p else 0
    amp_ft = pk[0][2] if pk else 0
    sine_ok = abs(f0 - 1000) <= spec["df"] * 1.5 and rms_t and abs(amp_ft - rms_t) / rms_t <= 0.01 * 3
    go("gen")
    d.set_gen(True, waves["RECT"], 1000, 50, 2.0)
    time.sleep(0.5)
    go("scope")
    a = capture(1.5)
    save_frame("спектр-меандр-1кГц", a)
    spec2 = SM.spectrum(a["channels"][0]["volts"], a["period_ns"], "Flat-top")

    def harm(k):                                   # найбільша лінія в ±3 бінах від k кГц
        c = int(round(k * 1000 / spec2["df"]))
        win = spec2["rms"][max(1, c - 3):c + 4]
        return max(win) if win else None

    h1, h2, h3 = harm(1), harm(2), harm(3)
    rel3 = SM.dbv(h3) - SM.dbv(h1) if h1 and h3 else None
    rel2 = (SM.dbv(h2) - SM.dbv(h1)) if h1 and h2 else -99
    sq_ok = rel3 is not None and abs(rel3 + 9.5) <= 1.5 and rel2 < -20
    go("gen")
    d.set_gen(False, waves["SINE"], 1000, 50, 2.0)
    S.result("П7", "ТАК" if sine_ok and sq_ok else "НІ",
             "синус: пік %.0f Гц, Flat-top %.3f В RMS проти %.3f В з кадру; меандр: 3-я гармоніка %s дБ (чекаю -9,5), "
             "2-а %s дБ" % (f0, amp_ft, rms_t, ("%.1f" % rel3) if rel3 is not None else "-",
                            ("%.1f" % rel2) if rel2 > -99 else "немає"))


@step("П12", "Довільна форма: записати CARDIO на диск, вихід на CH1 збігається", ("u2.0",), "один щуп, ДИСК+COM")
def s_arb():
    d = fork()
    disks = arb_wave.find_device_disks()
    if not disks:
        DEV.close()
        ask("Потрібен диск приладу: Налаштування → USB → ДИСК+COM. Потім Enter.")
        time.sleep(3)
        disks = arb_wave.find_device_disks()
        d = fork()
    if not disks:
        S.result("П12", "НІ", "диск приладу не знайдено")
        return
    wave = arb_wave.preset("cardio", 256)
    path = arb_wave.write_to_disk(disks[0], "CARDIO", wave)
    print("    записано %s" % path)
    waves = {n.upper(): i for i, n in d.gen_waves()}
    go("gen")
    d.set_gen(True, waves["SINE"], 100, 50, 2.0)    # у довільній формі частоту на приладі не задати
    ask("На приладі: Генератор → форма ARBITRARY → файл CARDIO, вихід УВІМК (100 Гц майстер уже задав).\n"
        "Щуп CH1 (x1) - на вихід генератора. Потім Enter.")
    go("scope")
    scope_cfg(tb=tb_index("2MS"), vdiv1=5, dc1=1, level=128 + 13)       # кадр 164 мс - 16 періодів по 125 відліків
    a = capture(1.5)
    save_frame("довільна-CARDIO", a)
    v = a["channels"][0]["volts"]
    ref = arb_wave.device_output(arb_wave.to_bytes(wave))
    per = SM.pulse(v, a["period_ns"])
    n_per = (per["period_ns"] / a["period_ns"]) if per and per["period_ns"] else None
    best = 0.0
    if n_per:
        model = [ref[int((i % n_per) / n_per * len(ref)) % len(ref)] for i in range(len(v))]
        mv, mm = sum(v) / len(v), sum(model) / len(model)
        for sh in range(0, int(n_per), max(1, int(n_per) // 200)):
            m2 = model[sh:] + model[:sh]
            num = sum((x - mv) * (y - mm) for x, y in zip(v, m2))
            den = math.sqrt(sum((x - mv) ** 2 for x in v) * sum((y - mm) ** 2 for y in m2)) or 1
            best = max(best, num / den)
    freq = 1e9 / per["period_ns"] if per and per["period_ns"] else 0
    S.result("П12", "ТАК" if best >= 0.9 and abs(freq - 100) <= 3 else "НІ",
             "частота %.1f Гц (чекаю 100), подібність форми до CARDIO %.2f (чекаю ≥ 0,9)" % (freq, best))


@step("П18", "АЧХ (діаграма Боде) RC-фільтра: зріз і фаза", ("u2.0", "u17"), "резистор 1 кОм, конденсатор 100 нФ, два щупи")
def s_bode():
    import bode
    import bode_window
    fork()
    ask("Зберіть RC-фільтр: вихід генератора → резистор 1 кОм → точка «вихід» → конденсатор 100 нФ → земля.\n"
        "Щуп CH1 (x1) - на вихід генератора, щуп CH2 (x1) - на точку «вихід», земля щупів - на землю.\n"
        "Розрахунковий зріз 1/(2π·R·C) ≈ 1,59 кГц. Вимірювання ~1 хв. Потім Enter.")
    events = []

    class Sink:
        class bode:
            emit = staticmethod(events.append)

    class Ctl:
        cancel = False

    fs = bode.frequencies(100, 20000, 5)
    bode_window.BodeWindow.job(Ctl, DEV.d, Sink, fs, 2.0)
    pts = [e["point"] for e in events if e.get("point")]
    bode.save_csv(S.path("АЧХ-RC.csv"), pts, "RC 1 kOhm / 100 nF")
    errs = [e.get("error") or e.get("why") for e in events if e.get("error") or e.get("skip")]
    fc = bode.corner(pts)
    low = pts[0]["gain_db"] if pts and pts[0]["gain_db"] is not None else None
    near = min(pts, key=lambda q: abs(q["freq"] - 1592)) if pts else None
    ok = (fc is not None and abs(fc - 1592) / 1592 <= 0.15 and low is not None and abs(low) <= 0.7
          and near and near["phase_deg"] is not None and abs(near["phase_deg"] + 45) <= 12)
    S.result("П18", "ТАК" if ok else "НІ",
             "%d точок; на 100 Гц %s дБ (чекаю 0 ± 0,7); −3 дБ на %s (чекаю 1,59 кГц ± 15 %%); фаза біля 1,6 кГц %s° "
             "(чекаю −45 ± 12); помилки: %s; CSV: АЧХ-RC.csv" % (
                 len(pts), ("%.2f" % low) if low is not None else "-", ("%.0f Гц" % fc) if fc else "не знайдено",
                 ("%.1f" % near["phase_deg"]) if near and near["phase_deg"] is not None else "-",
                 "; ".join(sorted(set(errs))) or "немає"))


@step("П19", "Декодер ШІМ: прямокутник генератора 1 кГц 25 %", ("u2.0", "u17"), "один щуп")
def s_pwm():
    d = fork()
    if not S.get("П15") and not S.get("П7"):
        ask("Щуп CH1 (x1) - на вихід генератора приладу, земля - на землю генератора. Потім Enter.")
    waves = {n.upper(): i for i, n in d.gen_waves()}
    go("gen")
    d.set_gen(True, waves["RECT"], 1000, 25, 2.0)
    time.sleep(0.5)
    go("scope")
    scope_cfg(tb=tb_index("500US"), vdiv1=5, dc1=1, level=128 + 13)     # 20 мкс/відлік: кадр 41 мс
    a = capture(1.5)
    save_frame("шім-1кГц-25", a)
    go("gen")
    d.set_gen(False, waves["RECT"], 1000, 50, 2.0)
    bits, _thr = BD.digitize(a["channels"][0]["volts"])
    r = BD.decode_pwm(bits, a["period_ns"]) if bits else {"error": "немає сигналу на CH1"}
    if r.get("error"):
        S.result("П19", "НІ", r["error"])
        return
    f, duty = r["freq"][0], r["duty"][0]
    ok = abs(f - 1000) <= 20 and abs(duty - 25) <= 3
    S.result("П19", "ТАК" if ok else "НІ", "періодів %d, частота %.1f Гц (чекаю 1000 ± 20), шпаруватість %.1f %% "
             "(чекаю 25 ± 3)" % (len(r["pulses"]), f, duty))


@step("П8", "Декодер UART: перехідник USB-UART → CH1", ("u2.0", "u17"), "USB-UART перехідник 3,3/5 В")
def s_uart():
    import serial
    from serial.tools import list_ports
    fork()
    others = [p for p in list_ports.comports() if p.vid != L.OPENSCOPE_VID and p.device != DEV.port]
    if not others:
        ask("Під'єднайте до ПК перехідник USB-UART (CH340, CP2102, FT232...). Потім Enter.")
        others = [p for p in list_ports.comports() if p.vid != L.OPENSCOPE_VID and p.device != DEV.port]
    if not others:
        S.result("П8", "ПРОП", "перехідника USB-UART не знайдено")
        return
    for i, p in enumerate(others):
        print("    %d) %s - %s" % (i + 1, p.device, p.description))
    sel = input("    Номер перехідника [1]: ").strip() or "1"
    uport = others[int(sel) - 1].device
    ask("Щуп CH1 (x1) - на TX перехідника, земля щупа - на GND перехідника. Потім Enter.")
    text = "OpenScope 2C23T UART test 0123456789"
    res = []
    all_ok = True
    for baud, tb in ((9600, "500US"), (115200, "50US")):
        stop = threading.Event()

        def sender():
            with serial.Serial(uport, baud) as s:
                while not stop.is_set():
                    s.write((text + "\r\n").encode())
                    s.flush()
                    time.sleep(0.01)

        th = threading.Thread(target=sender, daemon=True)
        th.start()
        go("scope")
        scope_cfg(tb=tb_index(tb), vdiv1=5, dc1=1, level=128 + 40, edge=1)      # спад старт-біта, ~1,5 В
        a = capture(1.5)
        stop.set()
        th.join(2)
        save_frame("uart-%d" % baud, a)
        bits, _thr = BD.digitize(a["channels"][0]["volts"])
        got_baud = BD.estimate_baud(bits, a["period_ns"]) if bits else None
        dec = BD.decode_uart(bits, a["period_ns"], baud) if bits else {"frames": []}
        s = "".join(chr(f["value"]) if 32 <= f["value"] < 127 else "·" for f in dec["frames"] if not f["error"])
        best = max((len(w) for w in s.split("·") if w and w in (text + "  " + text)), default=0)
        ok = best >= 8 and got_baud == baud
        all_ok = all_ok and ok
        res.append("%d бод: авто-швидкість %s, розібрано «%s»" % (baud, got_baud, s[:40]))
    S.result("П8", "ТАК" if all_ok else "НІ", "; ".join(res))


@step("П9", "Декодер I2C: SCL → CH1, SDA → CH2", ("u2.0", "u17"), "плата з I2C")
def s_i2c():
    fork()
    ask("Плата з I2C (Arduino + датчик тощо) обмінюється безперервно. Щуп CH1 - на SCL, CH2 - на SDA,\n"
        "земля - на GND плати. Потім Enter.")
    go("scope")
    scope_cfg(tb=tb_index("20US"), vdiv1=5, dc1=1, vdiv2=5, dc2=1, level=128 + 40, edge=1, src=2)
    a = capture(1.5)
    save_frame("i2c", a)
    scl, _ = BD.digitize(a["channels"][0]["volts"])
    sda, _ = BD.digitize(a["channels"][1]["volts"])
    ev = BD.decode_i2c(scl, sda) if scl and sda else []
    txt = " ".join(("A%02X%s%s" % (e["addr"], "R" if e["read"] else "W", "+" if e["ack"] else "-")) if e["kind"] == "addr"
                   else ("%02X%s" % (e["value"], "+" if e["ack"] else "-")) if e["kind"] == "data"
                   else e["kind"].upper() for e in ev)
    print("    розібрано: " + (txt or "нічого"))
    ok = bool(ev) and ask_yes("Адреса й байти збігаються з тим, що шле плата?")
    ask_note("П9")
    S.result("П9", "ТАК" if ok else "НІ", "розібрано: %s" % (txt[:120] or "нічого"))


@step("П10", "Декодер SPI: SCK → CH1, MOSI → CH2", ("u2.0", "u17"), "плата з SPI")
def s_spi():
    fork()
    ask("Плата з SPI шле безперервно. Щуп CH1 - на SCK, CH2 - на MOSI, земля - на GND. Потім Enter.")
    go("scope")
    scope_cfg(tb=tb_index("20US"), vdiv1=5, dc1=1, vdiv2=5, dc2=1, level=128 + 40)
    a = capture(1.5)
    save_frame("spi", a)
    clk, _ = BD.digitize(a["channels"][0]["volts"])
    dat, _ = BD.digitize(a["channels"][1]["volts"])
    words = BD.decode_spi(clk, dat)["words"] if clk and dat else []
    txt = " ".join("%02X" % w["value"] for w in words)
    print("    розібрано: " + (txt or "нічого"))
    ok = bool(words) and ask_yes("Байти збігаються з тим, що шле плата?")
    ask_note("П10")
    S.result("П10", "ТАК" if ok else "НІ", "розібрано: %s" % (txt[:120] or "нічого"))


@step("П16", "Мультиметр: σ і допуск на стабільній напрузі", ("u2.0", "u17"), "батарейка 1,5 В")
def s_dmm_tol():
    import dmm_stats
    d = fork()
    go("dmm")
    d.set_dmm_mode(1)
    ask("Щупи мультиметра на батарейку 1,5 В (червоний - на «+»). Потім Enter.")
    st = dmm_stats.Stats()
    vals = []
    for _ in range(25):
        r = d.dmm()
        try:
            v, base = dmm_stats.to_base(float(r["value"]), r["unit"])
            st.add(v)
            vals.append(v)
        except ValueError:
            pass
        time.sleep(0.2)
    if st.n < 10:
        S.result("П16", "НІ", "числових показів замало (%d)" % st.n)
        return
    tol = dmm_stats.Tolerance(st.mean * 0.98, st.mean * 1.02)
    in_ok = all(tol.check(v, i * 0.2)[0] for i, v in enumerate(vals[-5:]))   # останні покази - у допуску
    ask("Роз'єднайте щупи від батарейки. Потім Enter.")
    time.sleep(1)
    r = d.dmm()
    try:
        v, _b = dmm_stats.to_base(float(r["value"]), r["unit"])
        out_state, beep = tol.check(v, 10.0)
        out_ok = not out_state and beep
    except ValueError:
        out_ok = True                              # OL / порожньо - теж поза допуском
    rel = st.sigma() / abs(st.mean) * 100 if st.mean else 99
    S.result("П16", "ТАК" if in_ok and out_ok and rel < 0.5 else "НІ",
             "середнє %.4f В, σ %.2g В (%.3f %%), %d показів; у допуску: %s; після роз'єднання поза допуском: %s" % (
                 st.mean, st.sigma(), rel, st.n, "так" if in_ok else "ні", "так" if out_ok else "ні"))


@step("У11", "Тривала робота: без зависань і перезапусків", ("u2.0",), "час (за замовчуванням 30 хв)")
def s_soak():
    d = fork()
    mins = input("    Скільки хвилин [30]: ").strip()
    mins = float(mins) if mins else 30.0
    ask("На приладі ввімкніть усереднення 64 (довге CH1 → Усереднення → 64), режим осцилографа.\n"
        "Прилад буде опитуватися (кадри й екран) %g хв. Enter - почати, Ctrl+C - зупинити раніше." % mins)
    go("scope")
    log_flush()
    end = time.monotonic() + mins * 60
    n = errors = restarts = 0
    try:
        while time.monotonic() < end:
            try:
                d.scope_all()
                if n % 4 == 0:
                    d.screen()
                if n % 20 == 0:
                    restarts += sum(1 for _ms, k, _d in d.log()[2] if k == 1)
                    left = (end - time.monotonic()) / 60
                    print("    %d запитів, збоїв %d, перезапусків %d, лишилось %.1f хв" % (n, errors, restarts, left))
            except L.LinkError:
                errors += 1
                time.sleep(1)
                try:
                    d.resync()
                except Exception:                   # noqa: BLE001
                    pass
            n += 1
    except KeyboardInterrupt:
        print("    зупинено")
    S.result("У11", "ТАК" if errors <= 2 and restarts == 0 else "НІ",
             "%d запитів за %.1f хв, збоїв зв'язку %d, перезапусків прошивки %d" % (
                 n, mins - max(0, (end - time.monotonic()) / 60), errors, restarts))
    ask("Вимкніть усереднення назад. Потім Enter.")


def view_period(d):
    """Період сигналу CH1 у видимому вікні приладу й тривалість цього вікна, нс.

    На HW4.0 збільшення показує менший шматок того самого запису (час на точку не змінюється), на платах з
    апаратним записом - точки густіші; у обох випадках коротшає видимий відрізок."""
    a = d.scope()
    if not a["valid"] or not a["channels"][0]["volts"]:
        raise RuntimeError("немає кадру осцилографа")
    v = a["channels"][0]["volts"]
    return SM.pulse(v, a["period_ns"])["period_ns"], len(v) * a["period_ns"]


def loop_signal():
    """Генератор 1 кГц, шпаруватість 25 % на CH1; розгортка 1 мс/под."""
    d = fork()
    ask("Щуп CH1 (перемикач на щупі x1) - на вихід генератора приладу, затискач землі - на землю\n"
        "генератора. Потім Enter.")
    go("scope")
    waves = {n: i for i, n in d.gen_waves()}
    d.set_gen(True, waves["RECT"], 1000, 25, 2.0)
    scope_cfg(vdiv1=4, tb=tb_index("1MS"), level=150)
    time.sleep(1.5)
    return d, waves


@step("У13", "Вимірювання на екрані приладу сходяться з генератором", ("u2.1",), "один щуп")
def s_device_measure():
    d, waves = loop_signal()
    try:
        ask("На приладі: осцилограф → меню вимірювань (MEAS). Увімкніть для CH1: Період, Заповн., Високий,\n"
            "Низький, Фронт, Спад. Крайнє праве поле - Запис. Вийдіть з меню. Потім Enter.")
        time.sleep(1.0)
        snapshot("вимірювання-запис")
        ok = ask_yes("Період ≈ 1 мс, Заповн. ≈ 25 %, Високий ≈ 250 мкс, Низький ≈ 750 мкс?")
        ask("Тепер крайнє праве поле меню вимірювань - Екран. Потім Enter.")
        time.sleep(1.0)
        snapshot("вимірювання-екран")
        ok2 = ask_yes("Числа ті самі?")
        fits = ask_yes("Підписи українською й нічого не налазить одне на одне?")
        ask_note("У13")
        S.result("У13", "ТАК" if ok and ok2 and fits else "НІ", "Запис: %s; Екран: %s; підписи: %s (оцінка людини, "
                 "знімки вимірювання-*.png)" % tuple("так" if x else "ні" for x in (ok, ok2, fits)))
    finally:
        d.set_gen(False, waves["RECT"], 1000, 50, 2.0)


@step("У14", "Збільшення зупиненого кадру: час у програмі правильний, пуск його скидає", ("u2.1",), "один щуп")
def s_hold_zoom():
    d, waves = loop_signal()
    try:
        p0, t0 = view_period(d)
        d._send(":STOP")                               # SCPI без відповіді
        time.sleep(0.6)
        # яка зі стрілок збільшує, видно з тривалості відрізка. Якщо ВПРАВО зменшила, перше ВЛІВО лише поверне назад
        for zoom_key in ("RIGHT", "LEFT", "LEFT"):
            key(zoom_key, 0.8)
            p1, t1 = view_period(d)
            if t1 < t0:
                break
        snapshot("збільшений-кадр")
        d._send(":RUN")
        time.sleep(1.5)
        p2, t2 = view_period(d)
    finally:
        d.set_gen(False, waves["RECT"], 1000, 50, 2.0)
    good = all(p and abs(p / 1e6 - 1) < 0.05 for p in (p0, p1, p2))
    S.result("У14", "ТАК" if good and t1 < t0 and t2 == t0 else "НІ",
             "період: %s мс до зупинки, %s у збільшеному кадрі, %s після пуску; видимий відрізок %.1f → %.1f → %.1f мс"
             % (*("%.3f" % (p / 1e6) if p else "немає" for p in (p0, p1, p2)), t0 / 1e6, t1 / 1e6, t2 / 1e6))


@step("У12-до", "Перед прошиванням u2.1: записати налаштування й калібрування", ("u2.0",), only=True)
def s_before_upgrade():
    fork()
    ask("Останній крок на u2.0, виконуйте його перед прошиванням u2.1. На приладі: Налаштування → Мова →\n"
        "УКРАЇНСЬКА, USB → COM; осцилограф → довге CH1 → Усереднення → 16. Потім вимкніть прилад кнопкою\n"
        "живлення, зачекайте 3 с, увімкніть. Потім Enter.")
    DEV.close()
    d = DEV.open(40)
    kept = dict(read_kept(d), when=time.strftime("%Y-%m-%d %H:%M"), version=d.version())
    with open(UPGRADE_PATH, "w", encoding="utf-8") as f:
        json.dump(kept, f, ensure_ascii=False, indent=1)
    with open(S.path("калібрування-перед-u2.1.json"), "w", encoding="utf-8") as f:
        json.dump(kept["cal"], f)
    st = kept["settings"]
    ok = st["мова"] == 1 and st["усереднення"] == 2
    S.result("У12-до", "ТАК" if ok else "ЧАСТКОВО", "мова %d, USB %d, усереднення %d; таблицю нуля збережено в "
             "калібрування-перед-u2.1.json. Тепер прошийте u2.1 і запустіть майстра знову" % (
                 st["мова"], st["usb"], st["усереднення"]))


# ---------------------------------------------------------------- прошивка upstream
@step("П14", "Обмежений режим з чистою прошивкою upstream (автотест)", ("upstream",))
def s_upstream():
    DEV.open()
    if DEV.kind != "upstream":
        S.result("П14", "НІ", "прошивка відповідає протоколом форку, а не upstream")
        return
    loop = ask_yes("Щуп CH1 під'єднано до виходу генератора (тоді перевірю й вимірювання)?")
    disk = bool(arb_wave.find_device_disks())
    if not disk:
        print("    Диска приладу не видно - знімок SHOT (П17) буде пропущено. Для нього: USB ДИСК+COM.")
    passed, total, folder, bad = run_autotest(["--loop"] if loop else [], "upstream")
    S.result("П14", "ТАК" if total and passed == total else "НІ",
             "%s з %s; невдалі: %s" % (passed, total, "; ".join(bad) or "немає"))
    try:
        with open(S.path("autotest-upstream.txt"), encoding="utf-8") as f:
            rep = f.read()
    except OSError:
        rep = ""
    if "SHOT - прилад зберіг знімок" in rep:
        shot_bad = [b for b in bad if "SHOT" in b or "IMG_" in b]
        S.result("П17", "НІ" if shot_bad else "ТАК", "; ".join(shot_bad) or "знімок збережено й знайдено на диску")


@step("П17", "Знімок екрана через SHOT (з прошивкою upstream)", ("upstream",), "USB ДИСК+COM")
def s_shot():
    if S.get("П17"):
        return                                     # уже перевірено в П14 (autotest, розділ up_shot)
    S.result("П17", "ПРОП", "автотест у П14 не дійшов до SHOT: потрібен диск приладу (USB ДИСК+COM)")


# ---------------------------------------------------------------- без прошивки / руками
@step("П13", "Зібрана програма з Releases (Windows / Linux)", ("u2.0", "u17", "upstream"), "інший ПК або ОС")
def s_packaged():
    print("    Завантажте 2C23T Control з https://github.com/invanberin/OpenScope-2C23T-ua/releases (останній pc-v*),")
    print("    розпакуйте, запустіть, підключіться, відкрийте вкладку «Журнал», закрийте.")
    osname = input("    На якій ОС перевіряєте (напр. Windows 11): ").strip()
    ok = ask_yes("Запускається без Python, підключається, журнали й рецепти з'явилися поруч із файлом програми?")
    ask_note("П13")
    S.result("П13", "ТАК" if ok else "НІ", "ОС: %s" % (osname or "?"))


@step("П5", "Інструмент upstream (FNIRSI 2C23T Studio) з прошивкою форку", ("u2.0",), "FNIRSI 2C23T Studio")
def s_studio():
    DEV.close()
    ask("Запустіть FNIRSI 2C23T Studio (або інший інструмент upstream) і підключіться до приладу.\n"
        "Покрутіть режими. Закрийте його. Потім Enter.")
    ok = ask_yes("Телеметрія upstream працює (показ мультиметра, осцилограма)?")
    ask_note("П5")
    S.result("П5", "ТАК" if ok else "НІ", "оцінка людини")


# =============================================================================================
# Головне меню
# =============================================================================================
def main():
    print(__doc__.split("\n\n")[0])
    S.start()
    fw = S.state.get("firmware")
    choices = FIRMWARES
    print("\nЯка прошивка зараз у приладі?  1) u2.1   2) u2.0   3) u17 (гілка hw-v0.4)   4) чиста upstream")
    a = input("    [%s]: " % ({v: k for k, v in choices.items()}.get(fw, "1"))).strip() or \
        {v: k for k, v in choices.items()}.get(fw, "1")
    S.state["firmware"] = choices.get(a, "u2.1")
    S.save()
    steps = [s for s in STEPS if S.state["firmware"] in s.firmware]
    print("\nКроки для прошивки %s (✓ - уже є результат, · - пропущено):" % S.state["firmware"])
    for i, s in enumerate(steps):
        r = S.get(s.tid)
        print("  %2d. %s %-4s %s%s" % (i + 1, {None: " ", "ПРОП": "·"}.get(r and r["status"], "✓"), s.tid, s.title,
                                     ("  [потрібно: %s]" % s.needs) if s.needs else ""))
    sel = input("\nEnter - усі невиконані й пропущені по черзі; «все» - усі заново; або номери через кому: ").strip().lower()
    if sel in ("все", "all"):
        todo = steps
    elif sel:
        todo = [steps[int(x) - 1] for x in sel.replace(" ", "").split(",") if x.isdigit() and 0 < int(x) <= len(steps)]
    else:
        todo = [s for s in steps if (S.get(s.tid) or {"status": "ПРОП"})["status"] == "ПРОП"]
    try:
        for s in todo:
            print("\n" + "=" * 78)
            S.log("%s  %s" % (s.tid, s.title))
            try:
                s.fn()
            except Skip:
                S.result(s.tid, "ПРОП", "пропущено людиною або не підходить до прошивки")
            except Quit:
                raise
            except Exception as e:                  # noqa: BLE001
                S.log(traceback.format_exc())
                S.result(s.tid, "НІ", "помилка програми: %s: %s" % (type(e).__name__, e))
                DEV.close()
    except (Quit, KeyboardInterrupt):
        print("\nПерервано. Стан збережено - наступний запуск запропонує продовжити.")
    finally:
        DEV.close()
    md, zp = S.report()
    print("\nЗвіт: %s\nАрхів для GitHub issue: %s" % (md, zp))
    used = set(k.split(":", 1)[0] for k in S.state["results"])
    if "u2.0:У12-до" in S.state["results"]:
        used.add("u2.1")                            # далі ще перевірка після оновлення - сесію не закривати
    left = [s.tid for s in STEPS for fw in s.firmware
            if fw in used and "%s:%s" % (fw, s.tid) not in S.state["results"]]
    if not left:
        os.remove(STATE_PATH)
        print("Усі кроки мають результат - сесію закрито.")


if __name__ == "__main__":
    main()
