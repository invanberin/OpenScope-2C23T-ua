"""Автотест OpenScope 2C23T через USB: усе, що можна перевірити без рук, і з одним щупом - вимірювання.

Запуск (програму 2C23T Control перед цим закрити - вона тримає порт):
    python3 autotest.py [порт] [--loop] [--only=назва,назва]
      порт      COM5 або /dev/ttyACM0; якщо не вказати, знайдеться сам
      --loop    петля «генератор → CH1»: щуп CH1 (x1, DC) на вихід генератора приладу, земля до землі.
                Прилад сам виставляє прямокутник і синус, програма міряє період, шпаруватість, фронти
                тим самим кодом, що й «Вимірювання+» у 2C23T Control, і зберігає кадри в CSV.
      --only=…  лише вибрані розділи (назви - у дужках у звіті, напр. --only=loop,u2quiet)
Звіт, таблиця нуля каналів, кадри петлі (CSV) і знімки екрана - у журнали/автотест-<дата-час>/.

Прошивка форку (u14+, u2.0): ~3-4 хв, з --loop ще ~1 хв. Наприкінці відновлюються режим, налаштування
осцилографа, усереднення, мова, генератор і режим мультиметра. Без --loop входи осцилографа мають бути
вільні. Прошивка u2.0 розпізнається за VER?: інша сітка налаштувань, а усереднення в меню MATH
осцилографа, тому перевірки усереднення для неї пропускаються (позначка ПРОП).
Чиста прошивка upstream (без форку) розпізнається сама: тоді перевіряється обмежений режим програми -
мультиметр, осцилограф кроками, генератор, знімок SHOT (потрібен ДИСК+COM) і, з --loop, вимірювання.
НЕ перевіряє: фізичні кнопки (натискання з ПК минають опитування кнопок), зміну режиму USB (обриває
зв'язок), збереження після вимкнення, батарею без кабелю.
"""
import os
import sys
import time
import traceback

import openscope_link as L
import presets as P
import scope_math as SM
import upstream_link as U

ARGS = [a for a in sys.argv[1:] if not a.startswith("--")]
FLAGS = dict((a.split("=", 1) + [""])[:2] for a in sys.argv[1:] if a.startswith("--"))
LOOP = "--loop" in FLAGS
ONLY = set(x for x in FLAGS.get("--only", "").split(",") if x) or None
PORT = ARGS[0] if ARGS else L.auto_port()                      # Windows: COMx, Linux: /dev/ttyACMx
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "журнали",
                   "автотест-" + time.strftime("%Y%m%d-%H%M%S"))
os.makedirs(OUT, exist_ok=True)
report = open(os.path.join(OUT, "звіт.txt"), "w", encoding="utf-8")
results = []
shots = []


def say(text=""):
    print(text)
    report.write(text + "\n")
    report.flush()


def check(name, ok, detail=""):
    results.append((name, bool(ok)))
    say("%s  %s%s" % ("ТАК " if ok else "НІ  ", name, ("  [" + detail + "]") if detail else ""))


skipped = []


def skip(name, why):
    skipped.append(name)
    say("ПРОП  %s  [%s]" % (name, why))


def section(key, title, fn):
    if ONLY is not None and key not in ONLY:
        return
    say()
    say("== %s (%s)" % (title, key))
    try:
        fn()
    except Exception as e:                                  # noqa: BLE001
        check(title + ": виконання без помилок", False, "%s: %s" % (type(e).__name__, e))
        report.write(traceback.format_exc())


def finish():
    bad = [n for n, ok in results if not ok]
    say()
    say("Підсумок: %d з %d перевірок пройдено.%s%s" % (len(results) - len(bad), len(results),
                                                        ("\nНевдалі: " + "; ".join(bad)) if bad else "",
                                                        ("\nПропущено: " + "; ".join(skipped)) if skipped else ""))
    say("Знімків: %d. Звіт і файли: %s" % (len(shots), OUT))


# --- вимірювання з кадру (той самий код, що й «Вимірювання+» у програмі) -----------------------
def save_frame(name, period_ns, channels):
    """Кадр у CSV, як експорт програми: час від початку кадру, напруги каналів."""
    path = os.path.join(OUT, "петля-%s.csv" % name)
    n = max(len(c) for c in channels)
    with open(path, "w", encoding="utf-8") as f:
        f.write("# OpenScope 2C23T, %d samples, %g s/sample\n" % (n, period_ns * 1e-9))
        f.write("time_s,%s\n" % ",".join("CH%d_V" % (i + 1) for i in range(len(channels))))
        for k in range(n):
            f.write("%.9g,%s\n" % (k * period_ns * 1e-9,
                                   ",".join(("%.4f" % c[k]) if k < len(c) else "" for c in channels)))
    return path


def judge_frame(label, volts, period_ns, vdiv_mv, want_period_ns, want_duty, tol_period, tol_duty, amp_set):
    """Перевірки одного кадру петлі. Повертає результат scope_math.pulse або None."""
    if not volts:
        check("петля, %s: CH1 має дані" % label, False, "канал вимкнено або кадр порожній")
        return None
    p = SM.pulse(volts, period_ns, min_span=8 * vdiv_mv / L.COUNTS_PER_DIV / 1000.0)
    per = p and p["period_ns"]
    check("петля, %s: період %s ±%d %%" % (label, SM_txt(want_period_ns * 1e-9, "с"), tol_period * 100),
          per is not None and abs(per - want_period_ns) <= tol_period * want_period_ns,
          "виміряно %s" % (SM_txt(per * 1e-9, "с") if per else "---"))
    if want_duty is not None:
        dty = p["duty"] if p else None
        check("петля, %s: шпаруватість %d %% ±%d" % (label, want_duty, tol_duty),
              dty is not None and abs(dty - want_duty) <= tol_duty,
              "виміряно %s" % (("%.1f %%" % dty) if dty is not None else "---"))
    if p:
        say("    %s: верх %s, низ %s (розмах %s при амплітуді генератора %.1f В), наростання %s%s, спад %s%s, "
            "викид %.1f %%, RMS ~ %s" % (
                label, SM_txt(p["top"], "В"), SM_txt(p["base"], "В"), SM_txt(p["amp"], "В"), amp_set,
                "< " if p["rise_lim"] else "", SM_txt(p["rise_ns"] and p["rise_ns"] * 1e-9, "с"),
                "< " if p["fall_lim"] else "", SM_txt(p["fall_ns"] and p["fall_ns"] * 1e-9, "с"),
                p["overshoot"] or 0.0, SM_txt(p["ac_rms"], "В")))
    return p


def SM_txt(v, unit):
    if v is None:
        return "---"
    for k, pre in ((1e9, "Г"), (1e6, "М"), (1e3, "к"), (1, ""), (1e-3, "м"), (1e-6, "мк"), (1e-9, "н")):
        if abs(v) >= k:
            return "%.4g %s%s" % (v / k, pre, unit)
    return "%.4g %s" % (v, unit)


# Петля: (назва, форма, частота Гц, шпаруватість, розгортка, очікуваний період нс, чекати шпаруватість)
LOOP_CASES = [("прямокутник-1кГц-25", "RECT", 1000, 25, "200US", 1e6, 25),
              ("прямокутник-1кГц-50", "RECT", 1000, 50, "200US", 1e6, 50),
              ("прямокутник-10кГц-25", "RECT", 10000, 25, "20US", 1e5, 25),
              ("синус-1кГц", "SINE", 1000, 50, "200US", 1e6, None)]
LOOP_AMP = 2.0


# =============================================================================================
# Чиста прошивка upstream: обмежений режим
# =============================================================================================
def run_upstream():
    import arb_wave
    up = U.UpstreamDevice(PORT)
    ver = up.identify()
    say("Прилад: прошивка upstream %s %s (протоколу форку немає - обмежений режим)" % (ver, up.hw))
    check("upstream: VER? відповідає", ver.startswith("v"), ver)

    def wait(sec):
        up.pump(sec)                    # чекати, читаючи порт: інакше буфер заповниться і дані застаріють

    def wait_scope(sec=1.0):
        wait(sec)
        return up.scope()

    def t_dmm():
        up.set_mode("DMM")
        wait(1.2)
        m = up.dmm()
        check("upstream: показ мультиметра приходить ($DMM)", m["value"] != "" or m["unit"] != "",
              "%s %s" % (m["value"], m["unit"]))
        for mode, name in ((1, "DCV"), (3, "RES"), (1, "DCV")):
            up.set_dmm_mode(mode)
            wait(1.2)
            check("upstream: режим мультиметра %s" % name, up.dmm()["mode"] == mode)

    def t_scope():
        up.set_mode("SCOPE")
        s = wait_scope(1.5)
        check("upstream: осцилограф шле кадри ($SCOPE + $WAVE, 300 точок)", s["valid"] and s["count"] == 300,
              "розгортка %s, кадр %d" % (s.get("timebase"), s.get("frame", 0)))
        tb0 = s.get("timebase")
        up.scope_timebase(1)
        tb1 = wait_scope(0.8).get("timebase")
        up.scope_timebase(-1)
        tb2 = wait_scope(0.8).get("timebase")
        check("upstream: розгортка кроком + і назад", tb1 != tb0 and tb2 == tb0, "%s → %s → %s" % (tb0, tb1, tb2))
        v0 = s["channels"][0].get("vdiv_label")
        up.scope_vdiv(0, 1)
        v1 = wait_scope(0.8)["channels"][0].get("vdiv_label")
        up.scope_vdiv(0, -1)
        v2 = wait_scope(0.8)["channels"][0].get("vdiv_label")
        check("upstream: В/под CH1 кроком + і назад", v1 != v0 and v2 == v0, "%s → %s → %s" % (v0, v1, v2))

    def t_gen():
        up.set_mode("GEN")
        up.set_gen(False, 0, 1234, 50, 1.5)
        g = None
        end = time.monotonic() + 3
        while time.monotonic() < end:
            wait(0.4)
            up.last_gen_query = 0
            g = up.gen()
            if g and g["freq_hz"] == 1234:
                break
        check("upstream: генератор - частота й амплітуда з ПК читаються назад ($GEN)",
              bool(g) and g["freq_hz"] == 1234 and abs(g["amp_v"] - 1.5) < 0.05, str(g))

    def t_shot():
        disks = arb_wave.find_device_disks()
        if not disks:
            skip("upstream: знімок SHOT", "диск приладу не змонтовано - потрібен режим USB ДИСК+COM")
            return
        before = U.shot_files(disks)
        err = up.shot()
        check("upstream: SHOT - прилад зберіг знімок", err is None, err or "")
        if err:
            return
        new = []
        end = time.monotonic() + 5
        while not new and time.monotonic() < end:
            wait(0.5)
            after = U.shot_files(arb_wave.find_device_disks())
            new = sorted(p for p, size in after.items() if before.get(p) != size and size > 66)
        check("upstream: новий IMG_NN.BMP видно на диску без перепідключення", bool(new),
              new[-1] if new else "ОС не бачить новий файл - див. П17")
        if new:
            import shutil
            shutil.copy(new[-1], os.path.join(OUT, "знімок-SHOT.bmp"))
            shots.append("знімок-SHOT")

    def t_loop():
        if not LOOP:
            skip("upstream: петля генератор → CH1", "запуск без --loop")
            return
        sq = U.WAVES.index("SQUARE")
        sine = U.WAVES.index("SINE")
        try:
            for name, wave, freq, duty, tb, want_ns, want_duty in LOOP_CASES:
                up.set_gen(True, sq if wave == "RECT" else sine, freq, duty, LOOP_AMP)
                up.set_mode("SCOPE")
                target = U.timebase_ns(tb.replace("US", "U").replace("MS", "M"))
                for _ in range(30):                     # розгортка лише кроками, як кнопками приладу
                    cur = U.timebase_ns(wait_scope(0.5).get("timebase") or "")
                    if cur is None or cur == target:
                        break
                    up.scope_timebase(1 if cur < target else -1)
                s = wait_scope(1.2)
                ch = s["channels"][0]
                save_frame(name, s["period_ns"], [ch["volts"], s["channels"][1]["volts"]])
                if s.get("timebase") and U.timebase_ns(s["timebase"]) != target:
                    say("    розгортку %s не вдалося виставити (зараз %s)" % (tb, s.get("timebase")))
                # 300 точок на екран - точність гірша, ніж із буфером 2048
                judge_frame(name, ch["volts"], s["period_ns"], ch["vdiv_mv"] or 1000, want_ns, want_duty,
                            0.03, 4, LOOP_AMP)
                if ch.get("dev_freq"):
                    say("    прилад сам міряє: %s Гц, розмах %s мВ" % (ch["dev_freq"], ch.get("dev_vpp_mv")))
        finally:
            up.set_gen(False, sq, 1000, 50, LOOP_AMP)

    section("up_dmm", "Мультиметр", t_dmm)
    section("up_scope", "Осцилограф кроками", t_scope)
    section("up_gen", "Генератор", t_gen)
    section("up_shot", "Знімок екрана SHOT (П17)", t_shot)
    section("loop", "Петля генератор → CH1 (щуп)", t_loop)
    try:
        up.set_gen(False, 0, 1000, 50, 1.0)
        up.set_mode("DMM")
    except Exception as e:                                   # noqa: BLE001
        check("відновлення стану", False, "%s: %s" % (type(e).__name__, e))
    up.close()
    say("Стан приладу upstream не читається: генератор вимкнено, прилад у режимі мультиметра.")
    finish()


# =============================================================================================
# Прошивка форку
# =============================================================================================
d = L.Device(PORT)
try:
    IDN = d.idn()
except L.LinkError:
    if not d.saw_upstream:
        raise
    d.close()
    run_upstream()
    sys.exit(0)
say("Прилад: " + IDN)
VER = d.version()                                           # також вибирає таблиці link під прошивку
U2 = L.is_u2(VER)
say("Прошивка: %s%s" % (VER, " (гілка u2.0)" if U2 else ""))
U2_AVG_NOTE = "у u2.0 усереднення в меню MATH осцилографа, з ПК не вмикається - перевірити руками"


# --- допоміжні -------------------------------------------------------------------
def key(name, pause=0.35):
    d.key(name)
    time.sleep(pause)


def log_records():
    _, _, recs = d.log()
    return recs


def snapshot(name):
    """Знімок екрана приладу в PNG (простий кодер без Qt)."""
    import struct
    import zlib
    raw = d.screen()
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
    path = os.path.join(OUT, name + ".png")
    with open(path, "wb") as f:
        f.write(png)
    shots.append(name)
    return path


# Прямі переходи довгими натисканнями (як на приладі): MOVE - мультиметр, F2 - осцилограф,
# F3 - генератор, F4 - налаштування.
def go_dmm():
    key("MOVE_LONG", 0.8)


def go_scope():
    key("F2_LONG", 1.0)


def go_gen():
    key("F3_LONG", 0.8)


def go_settings():
    key("F4_LONG", 0.8)


SETTING_ROW = {"мова": 6 if U2 else 5, "усереднення": 6}   # скільки разів RIGHT від першого пункту


def set_setting(field, target, values):
    """Відкрити НАЛАШТУВ., дійти до пункту і натискати OK, поки значення не стане target."""
    go_settings()
    for _ in range(SETTING_ROW[field]):
        key("RIGHT", 0.25)
    for _ in range(values):
        if d.settings()[field] == target:
            return True
        key("OK", 0.4)
    return d.settings()[field] == target


SCOPE_BASE = [14, 0, 1, 0, 128, 0, 1, 0, 3, 0, 0, 1, 0, 3, 0, 0]   # 2 мс/под, AUTO, CH1, фронт, 0 мВ, 200 мВ AC


def scope_cfg(**over):
    v = list(SCOPE_BASE)
    for k, val in over.items():
        v[{"tb": 0, "level": 4, "vdiv1": 8, "dc1": 9, "vdiv2": 13, "dc2": 14}[k]] = val
    d.set_scope_cfg(v)


# --- стан до тесту -----------------------------------------------------------------
start = d.state()
start_settings = d.settings()
gen_before = d.gen()
dmm_before = start["dmm_mode"]
cfg_before = None
log_records()


def t_ident():
    ver = d.version()
    check("версія прошивки читається (VER?)", ver.startswith("v2026"), ver)
    s = d.settings()
    check("налаштування читаються (SETTINGS?)", len(s) == 7, ", ".join("%s=%d" % kv for kv in s.items()))
    cal = d.cal_get()
    check("таблиця калібрування читається (CAL?)", len(cal["bias"][0]) == 9 and len(cal["bias"][1]) == 9,
          "ЦАП CH1 %s, CH2 %s" % (cal["bias"][0], cal["bias"][1]))


def t_clock():
    go_settings()
    d.timing()                                              # скинути статистику циклу
    time.sleep(3)
    t = d.timing()
    check("годинник: частота ядра ~192 МГц", abs(t["cpu_mhz"] - 192) < 2, "%.1f МГц" % t["cpu_mhz"])
    check("годинник: delay_ms(1) = 1000 мкс ±3 %", abs(t["delay1_us"] - 1000) <= 30, "%d мкс" % t["delay1_us"])
    check("цикл у НАЛАШТУВ. ~20 мс (не 15, як до u11)", 19 <= t["loop_avg_ms"] <= 28 and t["loop_max_ms"] < 60,
          "сер. %.1f мс, макс. %d мс" % (t["loop_avg_ms"], t["loop_max_ms"]))


def t_long_keys():
    for k, mode, ov, name in (("MOVE_LONG", 0, 0, "мультиметр"), ("F2_LONG", 1, 0, "осцилограф"),
                              ("F3_LONG", 2, 0, "генератор"), ("F4_LONG", None, 2, "НАЛАШТУВ.")):
        key(k, 0.8)
        st = d.state()
        ok = st["overlay"] == ov and (mode is None or st["mode"] == mode)
        check("довге %s -> %s" % (k.replace("_LONG", ""), name), ok, "mode=%d overlay=%d" % (st["mode"], st["overlay"]))


def t_settings_nav():
    go_settings()
    log_records()
    for k in ["DOWN", "DOWN", "DOWN", "UP", "RIGHT", "DOWN", "DOWN", "UP", "LEFT"]:
        key(k)
    steps = []
    for _, kind, data in log_records():
        if kind == 8:
            steps.append((L.NAV_KEYS[data >> 16], L.SETTINGS_ROWS[(data >> 8) & 0xFF], L.SETTINGS_ROWS[data & 0xFF]))
    if U2:   # сітка upstream: 3 стовпці, 8 пунктів (ЗВУК ЕКРАН СТАРТ / СОН РЕЗЕРВ СКИДАННЯ / МОВА USB)
        expect = [("ВНИЗ", "ЗВУК", "СОН"), ("ВНИЗ", "СОН", "МОВА"), ("ВНИЗ", "МОВА", "ЗВУК"),
                  ("ВГОРУ", "ЗВУК", "МОВА"), ("ВПРАВО", "МОВА", "USB"), ("ВНИЗ", "USB", "ЕКРАН"),
                  ("ВНИЗ", "ЕКРАН", "РЕЗЕРВ"), ("ВГОРУ", "РЕЗЕРВ", "ЕКРАН"), ("ВЛІВО", "ЕКРАН", "ЗВУК")]
    else:
        expect = [("ВНИЗ", "ЗВУК", "СОН"), ("ВНИЗ", "СОН", "УСЕРЕДН."), ("ВНИЗ", "УСЕРЕДН.", "ЗВУК"),
              ("ВГОРУ", "ЗВУК", "УСЕРЕДН."), ("ВПРАВО", "УСЕРЕДН.", "ЗАВАНТАЖУВАЧ"),
              ("ВНИЗ", "ЗАВАНТАЖУВАЧ", "ЕКРАН"), ("ВНИЗ", "ЕКРАН", "USB"), ("ВГОРУ", "USB", "ЕКРАН"),
              ("ВЛІВО", "ЕКРАН", "ЗВУК")]
    check("НАЛАШТУВ.: 9 кроків з ПК збігаються з журналом", steps == expect, "; ".join("%s %s->%s" % s for s in steps))
    snapshot("налаштування")


def t_dmm():
    go_dmm()
    for m, name in enumerate(L.DMM_MODES):
        try:
            d.set_dmm_mode(m)
        except L.LinkError as e:
            check("мультиметр: режим %s" % name, m == 7, "прошивка до u16 не має прозвонки (%s)" % e)
            continue
        time.sleep(0.6)
        st = d.state()
        r = d.dmm()
        check("мультиметр: режим %s" % name, st["dmm_mode"] == m, "показ %s %s" % (r["value"], r["unit"]))
    d.set_dmm_mode(dmm_before if dmm_before <= 6 else 0)   # прозвонку (7) не відновлюємо - на u15 її немає


def t_gen_keys():
    go_gen()
    d.set_gen(False, 0, 1000, 50, 2.0)
    time.sleep(0.5)
    found = False
    for _ in range(12):                                     # знайти чип АМПЛ (RIGHT іде й по цифрах частоти)
        before = d.gen()
        key("UP")
        after = d.gen()
        if after["amp_v"] != before["amp_v"]:
            found = True
            break
        d.set_gen(False, 0, 1000, 50, 2.0)
        key("RIGHT")
    if not found:
        check("генератор: знайти чип АМПЛ", False)
        return
    step = round(after["amp_v"] - before["amp_v"], 2)
    check("генератор: UP з ПК збільшує амплітуду", step in (0.1, 1.0), "крок %.1f В" % step)
    key("DOWN")
    check("генератор: DOWN з ПК зменшує на той самий крок", round(after["amp_v"] - d.gen()["amp_v"], 2) == step)


def t_gen_waves(lang):
    go_gen()
    waves = d.gen_waves()
    bad = []
    for num, name in waves:
        d.set_gen(False, num, 1000, 50, 2.0)
        time.sleep(0.6)
        if d.gen()["wave"] != num:
            bad.append(name)
        snapshot("генератор-%s-%02d-%s" % (lang, num, name.replace(" ", "_")))
    check("генератор (%s): усі %d форм вибираються з ПК" % (lang, len(waves)), not bad, ", ".join(bad))


def t_language():
    cur = d.settings()["мова"]
    ok = set_setting("мова", 1 - cur, 3)
    check("мова перемикається в НАЛАШТУВ.", ok, "%d -> %d" % (cur, d.settings()["мова"]))
    if ok:
        t_gen_waves("en" if cur == 1 else "uk")
        set_setting("мова", cur, 3)
        check("мову повернуто", d.settings()["мова"] == cur)


def avg_states(seconds):
    log_records()
    time.sleep(seconds)
    return [data for _, kind, data in log_records() if kind == 10]


def t_average():
    global cfg_before
    go_scope()
    cfg_before = d.scope_cfg()["v"]
    if U2:
        skip("усереднення: Vpp, значок AVG, тригер (А2/З8/З9)", U2_AVG_NOTE)
        return
    vpp = []
    for idx, label in enumerate(d.AVG_VALUES):
        set_setting("усереднення", idx, 5)
        go_scope()
        scope_cfg(level=119)
        time.sleep(4)
        v = d.command(":MEAS:VPP? CHAN1")
        vpp.append("%s: %s" % (label, v))
    say("    Vpp CH1 на вільному вході, рівень 119 (А2): " + "; ".join(vpp))
    set_setting("усереднення", 2, 5)                        # 16
    go_scope()
    scope_cfg(level=119)
    time.sleep(1.5)
    states = avg_states(5)
    flips = sum(1 for a, b in zip(states, states[1:]) if a != b)
    check("усереднення 16, рівень 119: значок СЕР не блимає (З8)", flips <= 1,
          "змін стану за 5 с: %d, стани %s" % (flips, states))
    snapshot("осцилограф-сер16-рівень119")
    scope_cfg(level=128)
    time.sleep(1.5)
    states = avg_states(3)
    snap_state = states[-1] if states else None
    check("рівень 128 (тригера немає): стан «немає тригера» (червоний СЕР)",
          snap_state == 2 or (not states), "стани %s" % states)
    snapshot("осцилограф-сер16-рівень128")
    key("MENU")
    st = d.state()
    snapshot("меню-поверх-осцилографа-без-СЕР")
    check("МЕНЮ поверх осцилографа відкрито (значок СЕР не має бути - див. знімок, З9)", st["overlay"] == 1)
    go_scope()


def t_zero_map():
    if not U2:
        set_setting("усереднення", 0, 5)
    go_scope()
    rows = ["В/под;зв'язок;CH1 відліків;CH1 мВ;CH2 відліків;CH2 мВ"]
    worst = 0.0          # 200 мВ...10 В/под - сувора перевірка
    worst20 = 0.0        # 20...100 мВ/под - на відкритому вході нуль «гуляє» (З11), лише довідково
    for dc in (1, 0):
        for idx, base in enumerate(L.VDIV_BASE_MV):
            scope_cfg(vdiv1=idx, vdiv2=idx, dc1=dc, dc2=dc)
            time.sleep(1.5 if not dc else 1.0)
            a = d.scope_all()
            vals = []
            for ch in range(2):
                raw = [round(v / (base / L.COUNTS_PER_DIV / 1000.0)) for v in a["channels"][ch]["volts"]]
                mean = sum(raw) / len(raw)
                if idx <= 2:
                    worst20 = max(worst20, abs(mean))
                else:
                    worst = max(worst, abs(mean))
                vals += ["%.1f" % mean, "%.0f" % (mean * base / L.COUNTS_PER_DIV)]
            rows.append("%g;%s;%s" % (base / 1000.0, "DC" if dc else "AC", ";".join(vals)))
    with open(os.path.join(OUT, "нуль-каналів.csv"), "w", encoding="utf-8") as f:
        f.write("\n".join(rows) + "\n")
    for r in rows:
        say("    " + r)
    check("карта нуля (А6) знята: 2 канали x DC/AC x 9 В/под", len(rows) == 19, "таблиця нуль-каналів.csv")
    check("нуль 200 мВ...10 В у межах ±1,5 відліку (після calibrate_zero.py)", worst <= 1.5,
          "найбільший зсув %.1f відліку" % worst)
    # Довідково: на ВІДКРИТОМУ вході 20 мВ/под нуль повзе (вхід «висить», З11) - не перевірка приладу.
    say("    довідково: нуль 20...100 мВ/под на відкритому вході - до %.1f відліку (З11)" % worst20)


def t_buffer_scpi():
    go_scope()
    scope_cfg()
    time.sleep(1.0)
    a = d.scope_all()
    check("SCOPE:ALL?: 2048 точок, вікно в межах буфера", a["valid"] and a["count"] == 2048
          and 0 <= a["view_start"] and a["view_start"] + a["view_count"] <= 2048,
          "вікно %d+%d, тригер %d" % (a["view_start"], a["view_count"], a["trig"]))
    check("SCPI *OPC?", d.command("*OPC?") == "1")
    for m in ("VPP", "VAVG", "VRMS", "FREQ"):
        v = d.command(":MEAS:%s? CHAN1" % m)
        check("SCPI :MEAS:%s?" % m, v != "" and ("E" in v), v)
    pre = d.command(":WAV:PRE?").split(",")
    check("SCPI :WAV:PRE? - 10 полів, 2048 точок", len(pre) == 10 and pre[2] == "2048", ",".join(pre))
    d._send(":SOUR:FREQ 5E6")
    check("SCPI: помилка поза межами потрапляє в чергу", d.command(":SYST:ERR?").startswith("-222"))
    check("SCPI: черга помилок очищується", d.command(":SYST:ERR?").startswith("0,"))


def t_recipes():
    """Кожен рецепт бібліотеки (з параметрами за замовчуванням) застосовується і читається назад."""
    go_scope()
    bad = []
    lib = P.load_library()
    for r in lib:
        v = P.build(r)[0]
        d.set_scope_cfg(v)
        time.sleep(0.3)
        back = d.scope_cfg()["v"]
        if back != v:
            bad.append("%s: %s" % (r["name"], [(i, a, b) for i, (a, b) in enumerate(zip(v, back)) if a != b]))
    check("рецепти: усі %d застосовуються без змін" % len(lib), not bad, "; ".join(bad))


def t_log_flood():
    go_scope()
    log_records()
    time.sleep(5)
    n = sum(1 for _, kind, _ in log_records() if kind == 6)
    check("журнал в осцилографі не засмічується «довгим проходом» (Ж1)", n <= 6, "%d записів за 5 с" % n)


def t_u2_quiet():
    """u2.0: після першої команди форку телеметрія upstream ($DMM, $SCOPE...) мовчить."""
    if not U2:
        skip("u2.0: тиша телеметрії upstream", "не u2.0")
        return
    d.state()
    time.sleep(1.5)
    n = getattr(d.ser, "in_waiting", 0)
    junk = d.ser.read(n) if n else b""
    check("u2.0: за 1,5 с без команд прилад нічого не шле (телеметрія upstream вимкнена сесією)",
          not junk, ("%d Б: %r" % (len(junk), junk[:60])) if junk else "")


def t_loop():
    """Петля: вихід генератора → щуп CH1. Прямокутник і синус, вимірювання з усього буфера (2048)."""
    if not LOOP:
        skip("петля генератор → CH1", "запуск без --loop")
        return
    names = {n.upper(): i for i, n in d.gen_waves()}
    k_tb = {name: i for i, name in enumerate(L.TIMEBASES)}
    first = True
    try:
        for name, wave, freq, duty, tb, want_ns, want_duty in LOOP_CASES:
            if wave not in names:
                skip("петля, %s" % name, "генератор не має форми %s" % wave)
                continue
            go_gen()
            d.set_gen(True, names[wave], freq, duty, LOOP_AMP)
            time.sleep(0.5)
            go_scope()
            scope_cfg(tb=k_tb[tb], vdiv1=5, dc1=1, level=128 + 13)     # 1 В/под DC, рівень +0,5 В, AUTO
            time.sleep(1.5)
            a = d.scope_all()
            ch = a["channels"][0]
            save_frame(name, a["period_ns"], [ch["volts"], a["channels"][1]["volts"]])
            judge_frame(name, ch["volts"], a["period_ns"], ch["vdiv_mv"], want_ns, want_duty, 0.02, 3, LOOP_AMP)
            try:
                say("    прилад сам міряє (SCPI): частота %s, Vpp %s" % (d.command(":MEAS:FREQ? CHAN1"),
                                                                       d.command(":MEAS:VPP? CHAN1")))
            except L.LinkError:
                pass
            if first:
                snapshot("петля-" + name)
                first = False
    finally:
        go_gen()
        d.set_gen(False, names.get("RECT", 0), 1000, 50, LOOP_AMP)


section("ident", "Ідентифікація", t_ident)
section("u2quiet", "u2.0: телеметрія upstream вимкнена сесією", t_u2_quiet)
section("clock", "Годинник і цикл (Г1)", t_clock)
section("longkeys", "Довгі натискання (Г3, з ПК)", t_long_keys)
section("settings", "Меню налаштувань (Д3)", t_settings_nav)
section("dmm", "Мультиметр: режими з ПК", t_dmm)
section("genkeys", "Генератор: UP/DOWN з ПК", t_gen_keys)
section("genwaves", "Генератор: усі форми, поточна мова (А4/А5)",
        lambda: t_gen_waves("uk" if d.settings()["мова"] == 1 else "en"))
section("lang", "Мова і форми генератора іншою мовою (А5)", t_language)
section("avg", "Усереднення, значок СЕР (А2/В3/З8/З9)", t_average)
section("zero", "Карта нуля каналів (А6)", t_zero_map)
section("buffer", "Повний буфер і SCPI", t_buffer_scpi)
section("recipes", "Рецепти вимірювань", t_recipes)
section("logflood", "Журнал: довгі проходи (Ж1)", t_log_flood)
section("loop", "Петля генератор → CH1 (щуп, П15)", t_loop)

# --- відновлення ---------------------------------------------------------------------
say()
say("== Відновлення стану")
try:
    if not U2:
        set_setting("усереднення", start_settings["усереднення"], 5)
    if d.settings()["мова"] != start_settings["мова"]:
        set_setting("мова", start_settings["мова"], 3)
    if cfg_before:
        go_scope()
        d.set_scope_cfg(cfg_before)
    g = gen_before
    d.set_gen(g["running"], g["wave"], g["freq_hz"], g["duty"], g["amp_v"])
    go_dmm()
    d.set_dmm_mode(dmm_before if dmm_before <= 6 else 0)   # прозвонку (7) не відновлюємо - на u15 її немає
    if start["overlay"] == 2:
        go_settings()
    else:
        [go_dmm, go_scope, go_gen][min(start["mode"], 2)]()
    now = d.settings()
    check("налаштування повернуто як було", now == start_settings,
          "було %s, стало %s" % (start_settings, now))
except Exception as e:                                       # noqa: BLE001
    check("відновлення стану", False, "%s: %s" % (type(e).__name__, e))
d.close()
finish()
