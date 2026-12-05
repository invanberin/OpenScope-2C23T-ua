"""Protocol layer for the OpenScope-2C23T USB COM port (no GUI)."""
from i18n import tr
import serial

SCREEN_W, SCREEN_H = 320, 240
DMM_MODES = ["AUTO", "DCV", "ACV", "RES", "DIODE", "CAP", "LIVE", "CONT"]   # CONT (прозвонка) - прошивка u16+
# every mode number the firmware can report (only the first eight can be set over USB)
DMM_MODE_NAMES = DMM_MODES + ["TEMP", "AC-HI-CURR", "DC-HI-CURR", "AC-LO-CURR", "DC-LO-CURR",
                              "TEMP-F"]   # TEMP-F (°F) - лише u2.0; з ПК вибираються тільки DMM_MODES
TIMEBASES = ["50NS", "100NS", "200NS", "500NS", "1US", "2US", "5US", "10US", "20US", "50US",
             "100US", "200US", "500US", "1MS", "2MS", "5MS", "10MS", "20MS", "50MS", "100MS",
             "200MS", "500MS", "1S", "2S", "5S", "10S"]
COUNTS_PER_DIV = 20000.0 / 754.0   # raw counts per vertical division (firmware calibration)
VDIV_BASE_MV = [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000]
TRIGGER_MODES = ["AUTO", "NORMAL", "SINGLE"]
# Order of the numbers in SCOPECFG (see ui.h in the firmware):
#  0 timebase, 1 trigger mode, 2 trigger source (1|2), 3 trigger edge (0 rise, 1 fall),
#  4 trigger level (12..243), 5 horizontal position,
#  then per channel (CH1 from 6, CH2 from 11): enabled, probe x10, volts/div index, DC, position
CFG_FIELDS = 16
KEYS = ["MOVE", "F2", "F3", "F4", "AUTO", "MENU", "LEFT", "RIGHT", "UP", "DOWN",
        "OK", "CH1", "CH2", "SAVE"]


class LinkError(Exception):
    pass


class Device:
    protocol = "fork"
    caps = {"scope_full": True, "scope_cfg": True, "screen": True, "log": True, "diag": True,
            "settings": True, "cal": True, "shot": False}
    saw_upstream = False    # під час *IDN? приходили лише рядки upstream ("$...")

    def __init__(self, port, timeout=2.0):
        self.ser = serial.Serial(port, 115200, timeout=timeout, write_timeout=timeout)
        try:
            self.ser.dtr = True      # the firmware answers only while DTR is asserted
        except OSError:
            pass                     # pseudo-terminals (tests) have no modem lines
        self.ser.reset_input_buffer()

    def close(self):
        try:
            self.ser.dtr = False
        except OSError:
            pass
        finally:
            self.ser.close()

    TELEMETRY_SKIP = 600    # u2.0: up to 4 KB of upstream "$..." lines queued while the port was closed

    def _line(self, deadline=None):
        # Firmware u2.0 also carries upstream's unsolicited telemetry ("$DMM,...", "$MODE,...").
        # Our first command mutes it, but lines already queued in the device still arrive; no reply
        # of this protocol starts with "$", so such lines are skipped.
        import time
        for _ in range(self.TELEMETRY_SKIP):
            raw = self.ser.readline()
            if not raw.endswith(b"\n"):
                raise LinkError("timeout waiting for the device")
            line = raw[:-1].decode("ascii", "replace").rstrip("\r")
            if not line.startswith("$"):
                return line
            self.saw_upstream = True
            if deadline is not None and time.monotonic() > deadline:
                break
        raise LinkError("only upstream telemetry from the device")

    def _send(self, text):
        self.ser.write(text.encode("ascii") + b"\n")

    last_cmd = ""

    def command(self, text):
        self.last_cmd = text
        self._send(text)
        line = self._line()
        if line.startswith("ERR,"):
            raise LinkError(line[4:])
        return line

    def _read_exact(self, size, idle_s=1.5):
        """Read exactly size bytes. The timeout counts only pauses without any data,
        so a slow but steady transfer of a big block is never cut off."""
        import time
        buf = bytearray()
        last = time.monotonic()
        old = self.ser.timeout
        self.ser.timeout = 0.2                  # poll in short steps; idle_s is the real limit
        try:
            while len(buf) < size:
                chunk = self.ser.read(min(size - len(buf), 4096))
                if chunk:
                    buf += chunk
                    last = time.monotonic()
                elif time.monotonic() - last > idle_s:
                    raise LinkError("truncated binary block (%d of %d bytes)" % (len(buf), size))
        finally:
            self.ser.timeout = old
        return bytes(buf)

    def resync(self):
        """Drop whatever is left of an interrupted reply (until the line is quiet)."""
        import time
        quiet_since = time.monotonic()
        old = self.ser.timeout
        self.ser.timeout = 0.05
        try:
            while time.monotonic() - quiet_since < 0.4:
                if self.ser.read(4096):
                    quiet_since = time.monotonic()
        finally:
            self.ser.timeout = old

    def _binary(self, text):
        self.last_cmd = text
        self._send(text)
        header = self._line()
        if header.startswith("ERR,"):
            raise LinkError(header[4:])
        parts = header.split(",")
        if parts[0] != "BIN":
            raise LinkError("unexpected reply: " + header)
        size = int(parts[2])
        body = self._read_exact(size + 1)       # payload + trailing newline
        if body[-1:] != b"\n":
            raise LinkError("binary block without trailing newline")
        return parts, body[:-1]

    def idn(self):
        """Handshake. A packet left over from an earlier session may still arrive first,
        so skip junk until the identification line shows up. Gives up after ~3 s of "$" lines only: firmware without
        this protocol (upstream) streams its own lines forever."""
        import time
        deadline = time.monotonic() + 3.0
        for _ in range(4):
            self._send("*IDN?")
            for _ in range(4):
                try:
                    line = self._line(deadline)
                except LinkError:
                    break
                if line.startswith("F2C23T,"):
                    return line
            if time.monotonic() > deadline:
                break
        raise LinkError("device did not answer *IDN?")

    DIAG_NAMES = [tr("скидань шини"), tr("DTR опущено"), tr("DTR піднято"), "suspend", "wakeup",
                  tr("таймаутів запису"), tr("відкинуто записів"), tr("переповнень RX"), tr("помилок USB"),
                  # u10: реальний час за кадрами USB SOF
                  tr("частота ядра кГц"), tr("delay_ms(1) мкс"), tr("цикл сер. x0.1 мс"), tr("цикл макс. мс"), tr("проходів")]

    def diag(self):
        """USB event counters of the firmware (needs firmware u5 or newer)."""
        p = self.command("DIAG?").split(",")
        return ", ".join("%s=%s" % (n, v) for n, v in zip(self.DIAG_NAMES, p[1:]))

    def timing(self):
        """u10+: real main-loop timing measured against USB SOF frames, or None."""
        p = self.command("DIAG?").split(",")
        if len(p) < 15:
            return None
        khz, d1, avg10, mx, loops = (int(x) for x in p[10:15])
        return {"cpu_mhz": khz / 1000.0, "delay1_us": d1, "loop_avg_ms": avg10 / 10.0,
                "loop_max_ms": mx, "loops": loops}

    def state(self):
        p = self.command("STATE?").split(",")
        return {"mode": int(p[1]), "overlay": int(p[2]),
                "dmm_mode": int(p[3]), "scope_display": int(p[4])}

    def dmm(self):
        p = self.command("DMM?").split(",")
        return {"mode": int(p[1]), "value": p[2], "unit": p[3], "real": p[4] == "1"}

    def set_dmm_mode(self, mode):
        self.command("DMM:MODE %d" % mode)

    def key(self, name):
        self.command("KEY " + name)

    def scope_cfg(self):
        """Current oscilloscope settings: {'v': [16 numbers], 'running': bool, ...}."""
        p = self.command("SCOPECFG?").split(",")
        if p[0] != "SCOPECFG" or len(p) != CFG_FIELDS + 4:
            raise LinkError("unexpected SCOPECFG reply")
        n = [int(x) for x in p[1:]]
        return {"v": n[:CFG_FIELDS], "running": bool(n[CFG_FIELDS]),
                "timebase_count": n[CFG_FIELDS + 1], "vdiv_count": n[CFG_FIELDS + 2]}

    def set_scope_cfg(self, values):
        if len(values) != CFG_FIELDS:
            raise LinkError("need %d settings" % CFG_FIELDS)
        self.command("SCOPECFG " + ",".join(str(int(x)) for x in values))

    def screen(self):
        parts, data = self._binary("SCREEN?")
        if len(data) != SCREEN_W * SCREEN_H * 2:
            raise LinkError("bad screen size")
        return data                              # RGB565 little endian

    def scope(self):
        """Visible part of the capture (up to 300 points per channel)."""
        parts, data = self._binary("SCOPE?")
        return self._scope_info(parts, data)


    # ------------------------------------------------------------ u10
    def scope_all(self):
        """Whole capture buffer (2048 samples per channel), firmware u10+.
        Same dict as scope() plus view_start / view_count (the part shown on the
        instrument's screen) and trig (sample index of the trigger point)."""
        parts, data = self._binary("SCOPE:ALL?")
        if parts[1] != "SCOPEALL":
            raise LinkError("unexpected reply: " + ",".join(parts[:3]))
        info = self._scope_info(parts, data)
        info["view_start"], info["view_count"], info["trig"] = (int(x) for x in parts[18:21])
        info["full"] = True
        return info

    def _scope_info(self, parts, data):
        valid = parts[3] == "1"
        count = int(parts[5])
        info = {"valid": valid, "display": int(parts[4]), "count": count,
                "period_ns": int(parts[6]), "frame": int(parts[7]), "channels": []}
        for ch in range(2):
            en, vdiv, dc = (int(parts[8 + ch * 3 + i]) for i in range(3))
            samples = []
            if valid and en:
                raw = data[ch * count:(ch + 1) * count]
                samples = [(b - 128) * vdiv / COUNTS_PER_DIV / 1000.0 for b in raw]
            ent = {"enabled": bool(en), "vdiv_mv": vdiv, "dc": bool(dc), "volts": samples}
            if len(parts) >= 16:
                ent["dev_min"], ent["dev_max"] = int(parts[14 + ch * 2]), int(parts[15 + ch * 2])
            info["channels"].append(ent)
        return info

    def gen(self):
        """Generator state: running, wave, freq_hz, duty, amp_v."""
        p = self.command("GEN?").split(",")
        if p[0] != "GEN":
            raise LinkError("unexpected GEN reply")
        n = [int(x) for x in p[1:]]
        return {"running": bool(n[0]), "wave": n[1], "freq_hz": n[2], "duty": n[3],
                "amp_v": n[4] / 10.0, "wave_count": n[5]}

    def gen_waves(self):
        """[(number, name)] of the waveforms the generator accepts."""
        p = self.command("GEN:WAVES?").split(",")
        out = []
        for item in p[1:]:
            num, _, name = item.partition("=")
            out.append((int(num), name))
        return out

    SETTINGS_NAMES = ["звук", "екран", "старт", "сон", "usb", "мова", "усереднення"]
    AVG_VALUES = [tr("ВИМК"), "4", "16", "64"]

    def version(self):
        """u14+: firmware version text, e.g. v2026.10.1-u14."""
        p = self.command("VER?").split(",", 1)
        if p[0] != "VER":
            raise LinkError("unexpected VER reply")
        set_firmware(p[1])
        return p[1]

    def settings(self):
        """u14+: the settings menu values as numbers (see SETTINGS_NAMES)."""
        p = self.command("SETTINGS?").split(",")
        if p[0] != "SETTINGS":
            raise LinkError("unexpected SETTINGS reply")
        return dict(zip(self.SETTINGS_NAMES, (int(x) for x in p[1:])))

    # ------------------------------------------------------------ u15: calibration
    def cal_get(self):
        """Zero calibration table: {'bias': [[9], [9]], 'rate': [[9], [9]]} (DAC values per range)."""
        p = self.command("CAL?").split(",")
        if p[0] != "CAL" or len(p) != 37:
            raise LinkError("unexpected CAL reply")
        n = [int(x) for x in p[1:]]
        return {"bias": [n[0:9], n[9:18]], "rate": [n[18:27], n[27:36]]}

    def cal_set(self, table):
        vals = table["bias"][0] + table["bias"][1] + table["rate"][0] + table["rate"][1]
        self.command("CAL:SET " + ",".join(str(int(v)) for v in vals))

    def cal_zero_start(self):
        self.command("CAL:ZERO")

    CAL_STATES = [tr("не запускалось"), tr("іде"), tr("готово"), tr("готово з помилками"), tr("скасовано")]

    def cal_zero_status(self):
        p = self.command("CAL:ZERO?").split(",")
        if p[0] != "CALZERO" or len(p) != 40:
            raise LinkError("unexpected CAL:ZERO? reply")
        n = [int(x) for x in p[1:]]
        return {"state": n[0], "range": n[1], "error_mask": n[2],
                "before": [[v / 10.0 for v in n[3:12]], [v / 10.0 for v in n[12:21]]],
                "after": [[v / 10.0 for v in n[21:30]], [v / 10.0 for v in n[30:39]]]}

    def log(self):
        """u12+: device event log since the last call: (now_ms, dropped, [(ms, type, data)])."""
        import struct
        parts, data = self._binary("LOG?")
        if parts[1] != "LOG":
            raise LinkError("unexpected reply: " + ",".join(parts[:3]))
        recs = []
        for i in range(int(parts[3])):
            ms, word = struct.unpack_from("<II", data, i * 8)
            recs.append((ms, word >> 24, word & 0xFFFFFF))
        return int(parts[4]), int(parts[5]), recs

    def set_gen(self, running, wave, freq_hz, duty, amp_v):
        self.command("GEN %d,%d,%d,%d,%d" % (1 if running else 0, wave, int(freq_hz), int(duty),
                                            int(round(amp_v * 10))))


# ------------------------------------------------------------------ u12: device event log
# біти 8 і 9 названо за фізичними кнопками: на HW V0.4 біт KEY_UP дає кнопка ВНИЗ і навпаки (u13)
KEY_BITS = ["MOVE", "F2", "F3", "F4", "AUTO", "MENU", "LEFT", "RIGHT", "DOWN", "UP", "OK", "CH1",
            "CH2", "SAVE", "MOVE_LONG", "F2_LONG", "F3_LONG", "POWER", "REPEAT", "AUTO_LONG",
            "SAVE_LONG", "F4_LONG", "CH1_LONG"]
MODE_NAMES = [tr("МУЛЬТИМЕТР"), tr("ОСЦИЛОГРАФ"), tr("ГЕНЕРАТОР")]
OVERLAY_NAMES = ["", tr("МЕНЮ"), tr("НАЛАШТУВ.")]
SETTINGS_ROWS_U17 = [tr("ЗВУК"), tr("ЕКРАН"), tr("СТАРТ"), tr("СОН"), "USB", tr("МОВА"), tr("УСЕРЕДН."), tr("ЗАВАНТАЖУВАЧ"), tr("ІНФО")]
# u2.0 (на upstream v2026.12): рядки upstream, потім мова і USB; усереднення - у меню MATH осцилографа
SETTINGS_ROWS_U2 = [tr("ЗВУК"), tr("ЕКРАН"), tr("СТАРТ"), tr("СОН"), tr("РЕЗЕРВ"), tr("СКИДАННЯ"), tr("МОВА"), "USB", tr("ІНФО")]
SETTINGS_ROWS = SETTINGS_ROWS_U17
FIRMWARE_U2 = False     # True, коли VER? повернув версію u2.x


def is_u2(version):
    """Прошивка гілки u2.x (на upstream v2026.12), напр. v2026.12.4-u2.0."""
    return "-u2." in (version or "")


def set_firmware(version):
    """Вибрати таблиці під версію прошивки (Device.version() викликає це сама)."""
    global SETTINGS_ROWS, FIRMWARE_U2
    FIRMWARE_U2 = is_u2(version)
    SETTINGS_ROWS = SETTINGS_ROWS_U2 if FIRMWARE_U2 else SETTINGS_ROWS_U17
NAV_KEYS = ["?", tr("ВПРАВО"), tr("ВЛІВО"), tr("ВГОРУ"), tr("ВНИЗ")]
USB_MODE_NAMES = [tr("ДИСК+COM"), "COM", tr("ДИСК")]
USB_NAMES = [tr("скидання шини"), tr("DTR опущено"), tr("DTR піднято"), "suspend", "wakeup", tr("таймаут запису"),
             tr("відкинуто запис"), tr("переповнення RX"), tr("помилка USB")]


def key_names(mask):
    names = [n for i, n in enumerate(KEY_BITS) if mask & (1 << i)]
    return "+".join(names) if names else tr("немає")


def describe_log(kind, data):
    """Readable Ukrainian text for one device log record."""
    if kind == 1:
        return tr("СТАРТ прошивки")
    if kind == 2:
        return tr("кнопки сирі: %s (від попер. опитування %d мс)") % (key_names(data & 0x3FFFF), data >> 18)
    if kind == 3:
        return tr("кнопки після захисту: %s") % key_names(data)
    if kind == 4:
        return tr("ПОДІЯ кнопок: %s") % key_names(data)
    if kind == 5:
        return tr("кнопки з ПК: %s") % key_names(data)
    if kind == 6:
        skipped = data >> 12
        return tr("довгий прохід циклу: %d мс%s") % (data & 0xFFF, (tr(" (і ще %d таких за останню секунду)") % skipped)
                                                  if skipped else "")
    if kind == 7:
        mode, ov = data & 0xFF, data >> 8
        txt = MODE_NAMES[mode] if mode < len(MODE_NAMES) else str(mode)
        if ov:
            txt += " + " + (OVERLAY_NAMES[ov] if ov < len(OVERLAY_NAMES) else str(ov))
        return tr("режим: ") + txt
    if kind == 8:
        key, old, new = data >> 16, (data >> 8) & 0xFF, data & 0xFF
        row = lambda r: SETTINGS_ROWS[r] if r < len(SETTINGS_ROWS) else str(r)
        return tr("НАЛАШТУВ.: %s %s -> %s") % (NAV_KEYS[key] if key < len(NAV_KEYS) else key, row(old), row(new))
    if kind == 9:
        idx, val = data >> 16, data & 0xFFFF
        return "USB: %s = %d" % (USB_NAMES[idx] if idx < len(USB_NAMES) else idx, val)
    if kind == 10:
        return tr("усереднення: ") + [tr("вимкнено"), tr("працює"), tr("немає тригера")][data] if data < 3 else str(data)
    if kind == 11:
        return tr("генератор: форма %d, вихід %s") % (data & 0xFFFF, tr("УВІМК") if data >> 16 else tr("ВИМК"))
    if kind == 13:
        ev, rng, err = data >> 16, (data >> 8) & 0xFF, data & 0xFF
        if ev == 1:
            return tr("калібрування нуля: старт")
        names = {2: tr("діапазон %d з 9 готовий") % (rng + 1), 0x12: tr("кінець, усе гаразд"),
                 0x13: (tr("помилка на діапазоні %d, таблицю не змінено") % (rng + 1)) if FIRMWARE_U2
                 else tr("кінець з помилками"),
                 0x14: tr("скасовано, таблицю не змінено") if FIRMWARE_U2 else tr("скасовано кнопкою, таблицю повернуто")}
        txt = names.get(ev, tr("подія %d") % ev)
        return tr("калібрування нуля: %s%s") % (txt, (tr(", помилка каналів 0x%X") % err) if err else "")
    if kind == 12:
        return tr("батарея: %d %%, %d мВ%s") % ((data >> 16) & 0x7F, data & 0xFFFF, tr(", заряджання") if data >> 23 else "")
    if kind == 14:
        ev, val = data >> 20, data & 0xFFFFF
        if ev == 1:
            return tr("прозвонка: почався писк мікросхеми (PC9), %d мс після останнього кадру") % val
        if ev == 2:
            return (tr("прозвонка: кадр уперше показав контакт, %s") %
                    (tr("писку від мікросхеми не було") if val == 0xFFFF else tr("через %d мс після початку писку") % val))
        if ev == 3:
            return tr("прозвонка: кадр мікросхеми через %d мс%s") % (val & 0xFFFF, tr(", КОНТАКТ") if val >> 16 else "")
        if ev == 4:
            return tr("прозвонка: писк скінчився, тривав %d мс") % val
        if ev == 5:
            return tr("прозвонка: імпульсів у пачці писку: %d") % val
        if ev in (6, 7):                                    # u17: єдиний стан писку
            src = {1: "PC9", 2: tr("кадр ≤ 50 Ом")}.get(val >> 16, "?")
            ms = val & 0xFFFF
            if ev == 6:
                return tr("прозвонка: ПИСК почався (джерело %s)%s") % (
                    src, "" if ms == 0xFFFF else tr(", %d мс після попереднього") % ms)
            return tr("прозвонка: ПИСК скінчився (джерело %s), тривав %d мс") % (src, ms)
        return tr("прозвонка: подія %d, %d") % (ev, val)
    if kind == 15:
        return tr("режим USB застосовано: ") + (USB_MODE_NAMES[data] if data < len(USB_MODE_NAMES) else str(data))
    return tr("тип %d, дані 0x%06X") % (kind, data)


def save_csv(path, d, extra_cols=(), notes=()):
    """One capture (scope() or scope_all() dict) as CSV: time in seconds, volts per channel.
    extra_cols: [(column name, values)] added after the channels (e.g. the math trace);
    notes: extra '# ...' comment lines (e.g. measurements)."""
    period = d["period_ns"] * 1e-9
    t0 = -(d.get("trig") or 0) * period
    chans = [(i, c) for i, c in enumerate(d["channels"]) if c["enabled"] and c["volts"]]
    extra = [(name, vals) for name, vals in extra_cols if len(vals) >= d["count"]]
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write("# OpenScope 2C23T, %d samples, %g s/sample, t=0 at trigger\n" % (d["count"], period))
        for i, c in chans:
            f.write("# CH%d: %g V/div, %s\n" % (i + 1, c["vdiv_mv"] / 1000.0, "DC" if c["dc"] else "AC"))
        for line in notes:
            f.write("# %s\n" % line)
        f.write("time_s" + "".join(",CH%d_V" % (i + 1) for i, _ in chans) + "".join("," + n for n, _ in extra) + "\n")
        for k in range(d["count"]):
            f.write("%.9g" % (t0 + k * period) + "".join(",%.5g" % c["volts"][k] for _, c in chans)
                    + "".join(",%.5g" % v[k] for _, v in extra) + "\n")


def load_csv(path):
    """A CSV written by save_csv (or any 'time_s,CH1_V[,CH2_V]' table) back as a capture dict with the
    keys the client draws: valid, count, period_ns, trig, channels[{enabled, vdiv_mv, dc, volts}]."""
    vdiv, dc, rows, cols = {}, {}, [], None
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            if line.startswith("#"):
                p = line[1:].strip().split(":")
                if len(p) == 2 and p[0] in ("CH1", "CH2"):
                    try:
                        vdiv[p[0]] = float(p[1].split()[0]) * 1000.0
                        dc[p[0]] = "AC" not in p[1]
                    except (ValueError, IndexError):
                        pass
                continue
            if cols is None:
                cols = [c.strip() for c in line.split(",")]
                continue
            rows.append([float(x) for x in line.split(",")])
    if not cols or len(rows) < 2 or cols[0] != "time_s":
        raise ValueError("not an OpenScope CSV (needs a 'time_s' column and at least 2 rows)")
    period_ns = (rows[1][0] - rows[0][0]) * 1e9
    trig = min(range(len(rows)), key=lambda k: abs(rows[k][0]))
    chans = []
    for name in ("CH1", "CH2"):
        col = name + "_V"
        if col in cols:
            j = cols.index(col)
            v = [r[j] for r in rows]
            span = max(v) - min(v)
            vd = vdiv.get(name) or max(VDIV_BASE_MV[0], span * 1000 / 6)
            chans.append({"enabled": True, "vdiv_mv": int(round(vd)), "dc": dc.get(name, True), "volts": v})
        else:
            chans.append({"enabled": False, "vdiv_mv": 0, "dc": True, "volts": []})
    return {"valid": True, "count": len(rows), "period_ns": period_ns, "trig": trig, "full": True,
            "view_start": 0, "view_count": len(rows), "channels": chans}


def save_sigrok(path, d):
    """One capture as a sigrok session file (.sr) that PulseView opens: two analog
    channels in volts. PulseView can turn them into logic signals by a threshold and
    run its UART/I2C/SPI decoders on them."""
    import struct
    import zipfile
    chans = [(i, c) for i, c in enumerate(d["channels"]) if c["enabled"] and c["volts"]]
    rate = int(round(1e9 / d["period_ns"])) if d["period_ns"] else 1
    meta = ["[global]", "sigrok version=0.5.2", "", "[device 1]",
            "total probes=0", "samplerate=%d" % rate, "total analog=%d" % len(chans)]
    for n, (i, _) in enumerate(chans, 1):
        meta.append("analog%d=CH%d" % (n, i + 1))
    meta.append("unitsize=1")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("version", "2")
        z.writestr("metadata", "\n".join(meta) + "\n")
        for n, (_, c) in enumerate(chans, 1):
            z.writestr("analog-1-%d-1" % n, struct.pack("<%df" % len(c["volts"]), *c["volts"]))


def find_ports():
    from serial.tools import list_ports
    return [(p.device, p.description) for p in list_ports.comports()]


OPENSCOPE_VID, OPENSCOPE_PID = 0x2E3C, 0x5722     # USB-ідентифікатор прошивки OpenScope (режим COM)
# u2.0 у режимі ДИСК+COM лишає ідентифікатор upstream (0x5720, «Runtime Storage»); у режимі ДИСК порту немає
OPENSCOPE_PIDS = (OPENSCOPE_PID, 0x5720)


def auto_port():
    """Порт приладу: за VID/PID (Windows: COMx, Linux: /dev/ttyACMx) або за назвою «OpenScope»."""
    from serial.tools import list_ports
    ports = list(list_ports.comports())
    for p in ports:
        if p.vid == OPENSCOPE_VID and p.pid in OPENSCOPE_PIDS:
            return p.device
    for p in ports:
        if "OpenScope" in (p.description or "") or "OpenScope" in (p.product or ""):
            return p.device
    raise LinkError(tr("прилад не знайдено серед портів: ") +
                    (", ".join("%s (%s)" % (p.device, p.description) for p in ports) or tr("портів немає")) +
                    tr(". Перевірте кабель, режим USB COM або DISK+COM, і що програма на ПК закрита."))
