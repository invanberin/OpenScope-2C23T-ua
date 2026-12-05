"""Обмежений режим: прилад із прошивкою upstream (rosenrot00/OpenScope-2C23T) без змін форку.

Протокол upstream (src/usb_msc.c, src/ui.c у v2026.12.4) - текстові рядки, що закінчуються \\r\\n:
  команди ПК:  VER?  MODE:<DMM|SCOPE|GEN|AUTO|DCV|...>  KEY:<MENU|OK|...|F2_LONG>
               GEN:RUN  GEN:STOP  GEN:FREQ:<Гц>  GEN:WAVE:<n>  GEN:AMP:<0.1 В>  GEN:DUTY:<%>  GEN:?  GEN:DUTY:?
               SCOPE:RUN  SCOPE:STOP  SCOPE:AUTO  SCOPE:TB:+/-  SCOPE:CH1:+/-  SCOPE:CH2:+/-  SCOPE:FREQ?
  рядки приладу (сам, без запиту):
               $DMM,<режим>,<значення>,<одиниця>,<OK|HOLD>
               $SCOPE,<розгортка>,<В/под CH1>,<В/под CH2>,<f1 Гц>,<Vpp1 мВ>,<f2>,<Vpp2>,<біг>,<CH1 увімк>,<CH2 увімк>
               $WAVE,<1|2>,<300 точок hex>   $GEN,<біг>,<Гц>,<форма>,<0.1 В>   $DUTY,<%>   $MODE,<DMM|SCOPE|GEN>
               $VER,<версія>,<плата>   $FREQ,<f1>,<f2>   $SHOT,...   $UPD,...

Клас UpstreamDevice має ті самі методи, що й openscope_link.Device, наскільки це дозволяє протокол;
решта кидає LinkError з поясненням. Стан збирається з рядків, що приходять безперервно.
"""
from i18n import tr
import re
import os
import time

import openscope_link as L
import serial

PROTOCOL = "upstream"
NOT_AVAILABLE = tr("недоступно з прошивкою upstream")

# назви режимів мультиметра upstream → номери як у DMM? форку (L.DMM_MODE_NAMES)
DMM_NAMES = {"AUTO": 0, "DCV": 1, "ACV": 2, "RES": 3, "DIODE": 4, "CAP": 5, "LIVE": 6, "CONT": 7,
             "TEMP": 8, "ACA": 9, "DCA": 10, "ACMA": 11, "DCMA": 12, "TEMPF": 13}
DMM_SET = ["AUTO", "DCV", "ACV", "RES", "DIODE", "CAP", "LIVE", "CONT"]      # номери 0..7, як DMM:MODE
# форми генератора upstream v2026.12.4 (siggen.h, порядок = номер у GEN:WAVE:)
WAVES = ["SINE", "SQUARE", "SAW", "HALF", "FULL", "POS STEP", "REV STEP", "EXP RISE", "EXP FALL", "DC",
         "MULTI AUDIO", "SINKER PULSE", "LORENTZ", "TRIANGLE", "NOISE", "ARBITRARY"]
POINTS = 300                     # $WAVE: видима частина, 25 точок на поділку × 12 поділок
POINTS_PER_DIV = 25
STALE_S = 1.5                    # дані старші - вважаються застарілими
_UNIT_NS = {"N": 1, "U": 1000, "M": 1000000, "S": 1000000000}


def timebase_ns(label):
    """'1M' → 1 мс на поділку в нс; '500N' → 500; '2S' → 2e9. None, якщо не розібрано."""
    m = re.fullmatch(r"(\d+)([NUMS])", label or "")
    return int(m.group(1)) * _UNIT_NS[m.group(2)] if m else None


def vdiv_mv(label):
    """'500M' → 500 мВ; '2V' → 2000 мВ. None, якщо не розібрано."""
    m = re.fullmatch(r"(\d+)([MV])", label or "")
    if not m:
        return None
    return int(m.group(1)) * (1 if m.group(2) == "M" else 1000)


class UpstreamDevice:
    protocol = PROTOCOL
    caps = {"scope_full": False, "scope_cfg": False, "screen": False, "log": False, "diag": False,
            "settings": False, "cal": False, "shot": True}

    def __init__(self, port, timeout=0.3, ser=None):
        if ser is None:
            ser = serial.Serial(port, 115200, timeout=timeout, write_timeout=1.0)
            try:
                ser.dtr = True
            except OSError:
                pass
            ser.reset_input_buffer()
        self.ser = ser
        self.buf = b""
        self.last_cmd = ""
        self.ver = None
        self.hw = ""
        self.mode = None                 # DMM / SCOPE / GEN з $MODE
        self.dmm_line = None             # (час, [поля])
        self.scope_meta = None           # (час, [поля])
        self.waves = {}                  # канал → (час, [raw])
        self.frame = 0
        self.gen_state = None            # (біг, Гц, форма, 0.1 В)
        self.duty = 50
        self.sent_gen = None
        self.last_gen_query = 0.0
        self.shot_reply = None           # поля $SHOT після останньої команди SHOT

    # ------------------------------------------------------------- рядки
    def close(self):
        try:
            self.ser.dtr = False
        except OSError:
            pass
        finally:
            self.ser.close()

    def _send(self, text):
        self.last_cmd = text
        self.ser.write(text.encode("ascii") + b"\r\n")

    def pump(self, wait_s=0.0):
        """Прочитати все, що прийшло (і чекати до wait_s, якщо нічого), розібрати рядки."""
        end = time.monotonic() + wait_s
        got = False
        while True:
            n = getattr(self.ser, "in_waiting", 0)
            chunk = self.ser.read(n or 1) if (n or (wait_s and not got)) else b""
            if chunk:
                got = True
                self.buf += chunk
                while b"\n" in self.buf:
                    line, self.buf = self.buf.split(b"\n", 1)
                    self.feed(line.decode("ascii", "replace").strip())
                if len(self.buf) > 8192:          # сміття без кінця рядка
                    self.buf = b""
            # дані йдуть безперервно, тому межа часу перевіряється завжди
            if time.monotonic() >= end or (not chunk and not wait_s):
                return
            if not chunk:
                time.sleep(0.01)

    def feed(self, line):
        """Розібрати один рядок приладу (без \\r\\n). Пошкоджений рядок (обрізаний, зіпсований байт) - пропускається:
        прилад шле дані безперервно, наступний рядок прийде за мить."""
        try:
            self._feed(line)
        except (ValueError, IndexError):
            pass

    def _feed(self, line):
        if not line.startswith("$"):
            return
        p = line[1:].split(",")
        now = time.monotonic()
        tag = p[0]
        if tag == "DMM" and len(p) >= 5:
            self.dmm_line = (now, p[1:5])
            self.mode = "DMM"
        elif tag == "SCOPE" and len(p) >= 11:
            self.scope_meta = (now, p[1:11])
            self.mode = "SCOPE"
        elif tag == "WAVE" and len(p) >= 3 and p[1] in ("1", "2"):
            hexs = p[2]
            raw = [int(hexs[i:i + 2], 16) for i in range(0, len(hexs) - 1, 2)]
            ch = int(p[1]) - 1
            self.waves[ch] = (now, raw)
            if ch == 0 or 0 not in self.waves or now - self.waves[0][0] > 0.05:
                self.frame += 1
        elif tag == "GEN" and len(p) >= 5:
            try:
                self.gen_state = tuple(int(x) for x in p[1:5])
            except ValueError:
                pass
        elif tag == "DUTY" and len(p) >= 2 and p[1].isdigit():
            self.duty = int(p[1])
        elif tag == "MODE" and len(p) >= 2:
            self.mode = p[1]
        elif tag == "SHOT" and len(p) >= 2:
            self.shot_reply = p[1:]
        elif tag == "VER" and len(p) >= 2:
            self.ver = p[1]
            self.hw = p[2] if len(p) > 2 else ""

    # ------------------------------------------------------------- пізнавання
    def identify(self, timeout=2.0):
        """Запитати VER? і дочекатися $VER. Повертає версію або кидає LinkError."""
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self._send("VER?")
            self.pump(0.5)
            if self.ver:
                return self.ver
        raise L.LinkError("device did not answer VER? in upstream format")

    def idn(self):
        return "FNIRSI,2C23T,upstream %s,%s" % (self.ver or "?", self.hw)

    def version(self):
        return self.ver or ""

    def resync(self):
        self.buf = b""
        self.pump(0.3)

    # ------------------------------------------------------------- мультиметр
    def dmm(self):
        self.pump()
        d = self.dmm_line
        if not d or time.monotonic() - d[0] > STALE_S:
            return {"mode": 0, "value": "", "unit": "", "real": False}
        name, value, unit, status = d[1]
        return {"mode": DMM_NAMES.get(name, 0), "value": value, "unit": unit, "real": status == "OK"}

    def set_dmm_mode(self, mode):
        if not 0 <= mode < len(DMM_SET):
            raise L.LinkError("BAD_MODE")
        self._send("MODE:" + DMM_SET[mode])

    def set_mode(self, name):
        """DMM, SCOPE або GEN."""
        self._send("MODE:" + name)

    def key(self, name):
        self._send("KEY:" + name)

    # ------------------------------------------------------------- осцилограф
    def scope(self):
        """Як Device.scope(): 300 видимих точок; напруги - приблизно (без зсуву положення)."""
        self.pump()
        now = time.monotonic()
        meta = self.scope_meta
        fresh = meta is not None and now - meta[0] <= STALE_S
        f = meta[1] if meta else ["", "", "", "0", "0", "0", "0", "0", "0", "0"]
        tb = timebase_ns(f[0]) or 0
        info = {"valid": False, "display": 0, "count": POINTS, "period_ns": int(tb / POINTS_PER_DIV),
                "frame": self.frame, "channels": [], "upstream": True, "timebase": f[0],
                "running": f[7] == "1"}
        any_wave = False
        for ch in range(2):
            en = fresh and f[8 + ch] == "1"
            mv = vdiv_mv(f[1 + ch]) or 0
            w = self.waves.get(ch)
            volts = []
            if en and w and now - w[0] <= STALE_S and mv:
                volts = [(b - 128) * mv / L.COUNTS_PER_DIV / 1000.0 for b in w[1]]
                any_wave = True
            info["channels"].append({"enabled": bool(en), "vdiv_mv": mv, "dc": True, "volts": volts,
                                     "vdiv_label": f[1 + ch],
                                     "dev_freq": _int(f[3 + ch * 2]), "dev_vpp_mv": _int(f[4 + ch * 2])})
        info["valid"] = fresh and any_wave
        return info

    def scope_run(self, on):
        self._send("SCOPE:RUN" if on else "SCOPE:STOP")

    def scope_auto(self):
        self._send("SCOPE:AUTO")

    def scope_timebase(self, step):
        self._send("SCOPE:TB:" + ("+" if step > 0 else "-"))

    def scope_vdiv(self, ch, step):
        self._send("SCOPE:CH%d:%s" % (ch + 1, "+" if step > 0 else "-"))

    # ------------------------------------------------------------- генератор
    def gen_waves(self):
        return list(enumerate(WAVES))

    def gen(self):
        now = time.monotonic()
        if now - self.last_gen_query > 1.0:
            self.last_gen_query = now
            self._send("GEN:?")
            self._send("GEN:DUTY:?")
        self.pump(0.15 if self.gen_state is None else 0.0)
        if self.gen_state is None:
            return None                  # прилад ще не відповів на GEN:?
        run, freq, wave, amp = self.gen_state
        return {"running": bool(run), "wave": wave, "freq_hz": freq, "duty": self.duty,
                "amp_v": amp / 10.0, "wave_count": len(WAVES)}

    def set_gen(self, running, wave, freq_hz, duty, amp_v):
        new = (1 if running else 0, int(wave), int(freq_hz), int(duty), int(round(amp_v * 10)))
        old = self.sent_gen or (None,) * 5
        if new[1] != old[1]:
            self._send("GEN:WAVE:%d" % new[1])
        if new[2] != old[2]:
            self._send("GEN:FREQ:%d" % new[2])
        if new[4] != old[4]:
            self._send("GEN:AMP:%d" % new[4])
        if new[3] != old[3]:
            self._send("GEN:DUTY:%d" % new[3])
        if new[0] != old[0]:
            self._send("GEN:RUN" if new[0] else "GEN:STOP")
        self.sent_gen = new

    # ------------------------------------------------------------- знімок екрана
    SHOT_ERRORS = {"FULL": tr("диск приладу заповнений"), "DIRFULL": tr("у корені диска немає місця для файлу"),
                   "BUSY": tr("ПК саме працює з диском приладу"), "NOFS": tr("диск приладу не читається")}

    def shot(self, timeout=8.0):
        """SHOT: прилад зберігає екран як IMG_NN.BMP на своєму диску. Повертає None (OK) або текст помилки."""
        self.shot_reply = None
        self._send("SHOT")
        end = time.monotonic() + timeout
        while self.shot_reply is None and time.monotonic() < end:
            self.pump(0.2)
        r = self.shot_reply
        if r is None:
            return tr("прилад не відповів на SHOT")
        if r[0] == "OK":
            return None
        return self.SHOT_ERRORS.get(r[1] if len(r) > 1 else "", tr("прилад не зміг зберегти знімок"))

    # ------------------------------------------------------------- немає в протоколі upstream
    def _na(self, *_a, **_k):
        raise L.LinkError(NOT_AVAILABLE)

    scope_all = scope_cfg = set_scope_cfg = screen = log = diag = timing = state = _na
    settings = cal_get = cal_set = cal_zero_start = cal_zero_status = command = _na


def shot_files(folders):
    """Файли знімків IMG_NN.BMP у корені дисків приладу: {шлях: розмір}."""
    out = {}
    for folder in folders:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for nm in names:
            up = nm.upper()
            if up.startswith("IMG_") and up.endswith(".BMP"):
                path = os.path.join(folder, nm)
                try:
                    out[path] = os.path.getsize(path)
                except OSError:
                    pass
    return out


def _int(text):
    try:
        return int(text)
    except (TypeError, ValueError):
        return 0
