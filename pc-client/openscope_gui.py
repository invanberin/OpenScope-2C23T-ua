"""OpenScope-2C23T PC client: oscilloscope with settings and measurement recipes, multimeter with a
graph, generator control, screen mirror and remote keys, event log. Firmware u10+ adds the whole
capture buffer, CSV / PulseView export and generator control.

Вигляд (кольори, шрифти, спільні віджети) - у theme.py, за макетами Stitch (Дизайн_Stitch/3_від_Stitch).

Run:  python openscope_gui.py            (needs: pip install PyQt6 pyserial)
"""
import html
import math
import os
import queue
import sys
import time

from PyQt6.QtCore import QEvent, QObject, QRectF, QSettings, QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDoubleSpinBox, QFileDialog, QFormLayout,
                             QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow,
                             QMenu, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSlider,
                             QSpinBox, QStackedWidget, QTabBar, QTabWidget, QToolButton, QTreeWidget,
                             QTreeWidgetItem, QVBoxLayout, QWidget)

import i18n
i18n.init()                                        # мова - до імпорту модулів інтерфейсу
from i18n import tr
import arb_editor
import arb_wave
import bode_window
import dmm_stats
import bus_decode as BD
import openscope_link as link
import paths
import presets as recipes
import scope_math as SM
import upstream_link
import theme as T

COMPACT_WIDTH = 1200          # вужче за це - компактне компонування (ноутбук 900×560)
COMPACT_HEIGHT = 700


def vdiv_mv(idx, probe_x10):
    idx = max(0, min(idx, len(link.VDIV_BASE_MV) - 1))
    return link.VDIV_BASE_MV[idx] * (10 if probe_x10 else 1)


def mv_text(mv):
    return (tr("%g В") % (mv / 1000.0)) if mv >= 1000 else (tr("%d мВ") % mv)


def vdiv_label(idx, probe_x10):
    return mv_text(vdiv_mv(idx, probe_x10))


def tb_text(code):
    """'2US' -> '2 мкс'."""
    for suf, ua in (("NS", tr("нс")), ("US", tr("мкс")), ("MS", tr("мс")), ("S", tr("с"))):
        if code.endswith(suf):
            return "%s %s" % (code[:-len(suf)], ua)
    return code


def volts_text(v, digits=4):
    num, unit = T.si(v, tr("В"), digits)
    return num + " " + unit


def measure(volts, period_ns):
    """Vpp / max / min / mean / rms / frequency of one captured trace."""
    n = len(volts)
    if n < 2:
        return None
    vmax, vmin = max(volts), min(volts)
    mean = sum(volts) / n
    rms = math.sqrt(sum(v * v for v in volts) / n)
    mid = (vmax + vmin) / 2
    hyst = (vmax - vmin) * 0.1
    crossings, state = [], None
    for i, v in enumerate(volts):
        if state is None:
            state = v > mid
        elif not state and v > mid + hyst:
            state = True
            crossings.append(i)
        elif state and v < mid - hyst:
            state = False
    freq = 0.0
    if len(crossings) >= 2 and vmax - vmin > 0.02:
        freq = 1e9 / ((crossings[-1] - crossings[0]) * period_ns / (len(crossings) - 1))
    return {"vpp": vmax - vmin, "max": vmax, "min": vmin, "mean": mean, "rms": rms, "freq": freq}


PULSE_KEYS = (("period", "period_ns", 1e-9), ("width_pos", "width_pos_ns", 1e-9),
              ("width_neg", "width_neg_ns", 1e-9), ("rise", "rise_ns", 1e-9), ("fall", "fall_ns", 1e-9),
              ("duty", "duty", 1.0), ("overshoot", "overshoot", 1.0), ("acrms", "ac_rms", 1.0))


def pulse_meas(ch, period_ns):
    """Вимірювання з усього буфера (scope_math.pulse) в одиницях рецептів: с, %, В. 'pulse' - сирий результат."""
    k = (ch.get("vdiv_mv") or 0) / link.COUNTS_PER_DIV / 1000.0
    p = SM.pulse(ch["volts"], period_ns, min_span=8 * k) if period_ns else None
    out = {"pulse": p}
    for key, src, mul in PULSE_KEYS:
        v = p.get(src) if p else None
        out[key] = v * mul if v is not None else None
    return out


# =============================================================================
class Worker(QThread):
    """Owns the serial port: polls the instrument and runs queued commands."""
    status = pyqtSignal(str)
    info = pyqtSignal(dict)
    dmm = pyqtSignal(dict)
    screen = pyqtSignal(bytes)
    scope = pyqtSignal(dict)
    cfg = pyqtSignal(dict)
    gen = pyqtSignal(dict)
    waves = pyqtSignal(list)
    timing = pyqtSignal(object)
    devlog = pyqtSignal(object)
    failed = pyqtSignal(str)
    shot = pyqtSignal(dict)
    bode = pyqtSignal(dict)

    def __init__(self, port):
        super().__init__()
        self.port = port
        self.jobs = queue.Queue()
        self.want_screen = False
        self.want_scope = True
        self.running = True
        self.total_errors = 0
        self.last_frame_ms = 0
        self.full = None          # None - ще не знаємо, True - є SCOPE:ALL? (u10+), False - стара прошивка
        self.has_gen = None
        self.want_log = True
        self.has_log = None       # журнал подій приладу (u12+)

    def submit(self, fn):
        self.jobs.put(fn)

    @staticmethod
    def log(text):
        try:
            with open(paths.LINK_LOG, "a", encoding="utf-8") as f:
                f.write("%s  %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), text))
        except OSError:
            pass

    def log_diag(self, dev, when):
        try:
            self.log(tr("лічильники приладу (%s): %s") % (when, dev.diag()))
        except link.LinkError:
            pass                                             # older firmware has no DIAG?

    def read_scope(self, dev):
        if not dev.caps["scope_full"]:
            return dev.scope()
        if self.full is not False:
            try:
                d = dev.scope_all()
                self.full = True
                return d
            except link.LinkError as e:
                if "UNKNOWN_COMMAND" not in str(e):
                    raise
                self.full = False                            # прошивка до u10: лише видимі 300 точок
        return dev.scope()

    def open_device(self, protocol=None):
        """Відкрити порт: спершу протокол форку, якщо не відповів - протокол upstream (обмежено)."""
        if protocol in (None, "fork"):
            dev = link.Device(self.port)
            try:
                return dev, dev.idn()
            except link.LinkError:
                dev.close()
                if protocol == "fork":
                    raise
            self.status.emit(tr("Протокол форку не відповів, пробую протокол upstream…"))
        dev = upstream_link.UpstreamDevice(self.port)
        try:
            dev.identify()
        except link.LinkError:
            dev.close()
            raise link.LinkError(tr("прилад не відповів ні протоколом форку, ні протоколом upstream"))
        return dev, dev.idn()

    def run(self):
        try:
            dev, idn = self.open_device()
            self.protocol = dev.protocol
            self.status.emit(tr("Підключено: ") + idn)
            try:
                fw = dev.version()                           # u14+
            except link.LinkError:
                fw = ""
            self.info.emit({"idn": idn, "fw": fw, "protocol": dev.protocol})
            if dev.caps["diag"]:
                self.log_diag(dev, tr("початок сеансу"))
            try:
                self.waves.emit(dev.gen_waves())
                self.has_gen = True
            except link.LinkError:
                self.has_gen = False                         # прошивка до u10
        except Exception as e:                           # noqa: BLE001
            self.failed.emit(str(e))
            return
        tick, errors = 0, 0
        try:
            while self.running:
                try:
                    while not self.jobs.empty():
                        try:
                            self.jobs.get_nowait()(dev)
                        except link.LinkError as e:
                            self.status.emit(tr("Помилка пристрою: %s") % e)
                    self.dmm.emit(dev.dmm())
                    if tick % 6 == 0 and dev.caps["scope_cfg"]:
                        try:
                            self.cfg.emit(dev.scope_cfg())
                        except link.LinkError as e:
                            self.status.emit(tr("Налаштування недоступні: %s") % e)
                    if self.want_scope:
                        self.scope.emit(self.read_scope(dev))
                    if self.has_gen and tick % 5 == 2:
                        g = dev.gen()
                        if g is not None:
                            self.gen.emit(g)
                    if self.want_log and self.has_log is not False and dev.caps["log"]:
                        try:
                            self.devlog.emit(dev.log())
                            self.has_log = True
                        except link.LinkError as e:
                            if "UNKNOWN_COMMAND" not in str(e):
                                raise
                            self.has_log = False         # прошивка до u12
                    if self.want_screen and tick % 3 == 0 and dev.caps["screen"]:
                        t0 = time.monotonic()
                        self.screen.emit(dev.screen())
                        self.last_frame_ms = int((time.monotonic() - t0) * 1000)
                    if errors:
                        self.status.emit(tr("Зв'язок відновлено"))
                    errors = 0
                except (link.LinkError, link.serial.SerialException, OSError, ValueError, IndexError) as e:
                    # ValueError / IndexError: відповідь не розбирається (запізніла відповідь на попередню команду,
                    # зіпсований рядок) - це теж збій зв'язку, його лікує resync, а не розрив з'єднання
                    errors += 1
                    self.total_errors += 1
                    self.log(tr("ПОМИЛКА під час '%s': %s (поспіль: %d)") % (dev.last_cmd, e, errors))
                    self.status.emit(tr("Збій зв'язку (%s), відновлюю… [%d]") % (e, errors))
                    if errors >= 5:
                        raise
                    if errors == 1:
                        dev.resync()
                    else:
                        # still silent: close and reopen the port (a fresh DTR cycle resets
                        # both the Windows driver state and the instrument's USB buffers)
                        self.log(tr("перевідкриваю порт"))
                        try:
                            dev.close()
                        except Exception:                    # noqa: BLE001
                            pass
                        self.msleep(800)
                        try:
                            dev, _ = self.open_device(self.protocol)
                            self.log(tr("порт перевідкрито, зв'язок відновлено"))
                            if dev.caps["diag"]:
                                self.log_diag(dev, tr("після відновлення"))
                        except (link.LinkError, link.serial.SerialException, OSError) as e2:
                            self.log(tr("не вдалося перевідкрити: %s") % e2)
                tick += 1
                self.msleep(100)
        except Exception as e:                           # noqa: BLE001
            self.failed.emit(str(e))
        finally:
            try:
                dev.close()
            except Exception:                            # noqa: BLE001
                pass


# =============================================================================
class ScopeView(QWidget):
    """Oscilloscope display: 12×8 divisions like the instrument, info line on top."""
    TOP = 24

    def __init__(self):
        super().__init__()
        self.setMinimumSize(360, 200)
        self.data = None
        self.cfg = None
        self.meas = [None, None]
        self.show_all = False     # True - малювати весь буфер (2048), False - лише те, що на екрані приладу
        self.connected = False
        # курсори: 0 вимк, 1 час (X1/X2), 2 напруга (Y1/Y2) каналу cursor_ch; положення - частки сітки
        self.cursor_mode = 0
        self.cursor_ch = 0
        self.cur_x = [0.35, 0.65]
        self.cur_y = [0.3, 0.7]
        self.drag = None
        self.grid = None
        # підписи декодера: [{'start', 'end' (None - позначка в точці), 'text', 'short', 'color'}],
        # позиції - номери точок буфера
        self.annotations = []
        self.refs = [None, None]  # опорні кадри R1, R2: {'data', 'label', 'show'}
        self.math_mode = 0        # 0 вимк, 1 CH1+CH2, 2 CH1-CH2, 3 CH1×CH2, 4 XY
        self.math = None          # {'volts', 'vdiv', 'unit', 'name', 'meas'} траси M

    def set_math(self, mode):
        self.math_mode = mode
        self.set_data(self.data)

    @staticmethod
    def nice_div(span):
        """Найменша поділка 1-2-5, з якою розмах span вміщується у 8 поділок."""
        if span <= 0:
            return 1.0
        e = 10 ** math.floor(math.log10(span / 8))
        for m in (1, 2, 5, 10):
            if span / (m * e) <= 7.6:
                return m * e
        return 10 * e

    def calc_math(self, d):
        self.math = None
        if self.math_mode not in (1, 2, 3) or not d or not d.get("valid"):
            return
        a, b = d["channels"]
        if not (a["enabled"] and b["enabled"] and a["volts"] and b["volts"]):
            return
        n = min(len(a["volts"]), len(b["volts"]))
        op = {1: lambda x, y: x + y, 2: lambda x, y: x - y, 3: lambda x, y: x * y}[self.math_mode]
        v = [op(x, y) for x, y in zip(a["volts"][:n], b["volts"][:n])]
        hi, lo = max(v), min(v)
        unit = tr("В²") if self.math_mode == 3 else tr("В")
        span = 2 * max(abs(hi), abs(lo))
        name = ("CH1+CH2", "CH1−CH2", "CH1×CH2")[self.math_mode - 1]
        self.math = {"volts": v, "vdiv": self.nice_div(span), "unit": unit, "name": name,
                     "meas": {"vpp": hi - lo, "mean": sum(v) / n, "rms": math.sqrt(sum(x * x for x in v) / n)}}

    def set_data(self, d):
        self.data = d
        self.meas = [None, None, None]
        self.calc_math(d)
        if self.math:
            self.meas[2] = dict(self.math["meas"])
        if d and d["valid"]:
            for i, ch in enumerate(d["channels"]):
                if ch["enabled"] and ch["volts"]:
                    m = measure(ch["volts"], d["period_ns"])
                    if m and "dev_min" in ch:
                        # same numbers as the instrument: min/max over its whole capture buffer
                        k = ch["vdiv_mv"] / link.COUNTS_PER_DIV / 1000.0
                        if ch["dev_max"] - ch["dev_min"] < 8:
                            m["freq"] = 0.0          # розмах кілька відліків - це шум, не сигнал
                        m["vpp"] = max(ch["dev_max"] - ch["dev_min"], 0) * k
                        m["max"] = (ch["dev_max"] - 128) * k
                        m["min"] = (ch["dev_min"] - 128) * k
                    if m and "dev_vpp_mv" in ch:         # протокол upstream: розмах і частоту міряє прилад
                        m["vpp"] = ch["dev_vpp_mv"] / 1000.0
                        m["freq"] = float(ch["dev_freq"])
                    if m:
                        m.update(pulse_meas(ch, d["period_ns"]))
                    self.meas[i] = m
        self.update()

    def set_cfg(self, cfg):
        self.cfg = cfg
        self.update()

    def sample_rate(self):
        d = self.data
        if d and d.get("valid") and d.get("period_ns"):
            return 1e9 / d["period_ns"]
        return 0.0

    def shown(self):
        """(перша точка, кількість) того, що намальовано на сітці, або None."""
        d = self.data
        if not d or not d.get("valid"):
            return None
        n = max(len(ch["volts"]) for ch in d["channels"])
        if n < 2:
            return None
        if d.get("full") and not self.show_all and d["view_count"]:
            return d["view_start"], max(2, min(d["view_count"], n - d["view_start"]))
        return 0, n

    def ch_zero(self, i, gy, gh):
        # like the instrument: CH1 sits 28 px above and CH2 28 px below the
        # screen centre (190 px grid), plus the per-channel Y position
        pos = self.cfg["v"][10 + i * 5] if self.cfg else 0
        return gy + gh / 2 + ((-28 if i == 0 else 28) + pos) * gh / 190.0

    def ch_vdiv(self, i):
        """В/под каналу: з кадру, а без нього - з налаштувань."""
        d = self.data
        if d and d.get("valid") and d["channels"][i]["vdiv_mv"]:
            return d["channels"][i]["vdiv_mv"] / 1000.0
        if self.cfg:
            b = 6 + i * 5
            return vdiv_mv(self.cfg["v"][b + 2], self.cfg["v"][b + 1]) / 1000.0
        return None

    # ---------------------------------------------------------------- курсори
    def set_cursor_mode(self, mode, ch=0):
        self.cursor_mode, self.cursor_ch = mode, ch
        self.setCursor(Qt.CursorShape.SizeHorCursor if mode == 1 else
                       Qt.CursorShape.SizeVerCursor if mode == 2 else Qt.CursorShape.ArrowCursor)
        self.update()

    def mousePressEvent(self, e):
        if not self.cursor_mode or not self.grid or e.button() != Qt.MouseButton.LeftButton:
            return
        gx, gy, gw, gh = self.grid
        pos = e.position()
        if self.cursor_mode == 1:
            at, coord = [gx + gw * f for f in self.cur_x], pos.x()
        else:
            at, coord = [gy + gh * f for f in self.cur_y], pos.y()
        self.drag = min(range(2), key=lambda k: abs(at[k] - coord))   # найближчий курсор - під мишу
        self.move_cursor(pos)

    def mouseMoveEvent(self, e):
        if self.drag is not None:
            self.move_cursor(e.position())

    def mouseReleaseEvent(self, _e):
        self.drag = None

    def move_cursor(self, pos):
        gx, gy, gw, gh = self.grid
        if self.cursor_mode == 1:
            self.cur_x[self.drag] = min(max((pos.x() - gx) / gw, 0.0), 1.0)
        else:
            self.cur_y[self.drag] = min(max((pos.y() - gy) / gh, 0.0), 1.0)
        self.update()

    def cursor_lines(self, gy, gh):
        """Рядки табло курсорів: [(текст, колір)]."""
        def t_txt(t):
            num, unit = T.si(t, tr("с"), 4)
            return "%s%s %s" % ("+" if t > 0 else "", num, unit)

        d = self.data
        if self.math_mode == 4:
            return self.xy_cursor_lines()
        if self.cursor_mode == 1:
            rng = self.shown()
            if not rng:
                return [(tr("Курсори часу: немає кадру"), T.MUTED)]
            c = SM.time_cursors(self.cur_x, rng[0], rng[1], d["period_ns"], d.get("trig"))
            origin = tr("від тригера") if d.get("trig") is not None else tr("від початку")
            out = [("X1 %s   X2 %s  (%s)" % (t_txt(c["t"][0]), t_txt(c["t"][1]), origin), T.TEXT_BRIGHT),
                   ("ΔX %s   1/ΔX %s" % (t_txt(c["dt"]).lstrip("+"),
                                         " ".join(T.si(c["freq"], tr("Гц"), 4)) if c["freq"] else "---"), T.TEXT_BRIGHT)]
            for i, ch in enumerate(d["channels"]):
                if not ch["enabled"] or not ch["volts"]:
                    continue
                a, b = (SM.value_at(ch["volts"], q) for q in c["pos"])
                if a is None or b is None:
                    continue
                out.append(("CH%d  X1 %s   X2 %s   Δ %s" % (i + 1, volts_text(a), volts_text(b), volts_text(b - a)),
                            T.CH[i]))
            if self.math:
                a, b = (SM.value_at(self.math["volts"], q) for q in c["pos"])
                if a is not None and b is not None:
                    u = self.math["unit"]
                    out.append(("M    X1 %s   X2 %s   Δ %s" % (" ".join(T.si(a, u, 4)), " ".join(T.si(b, u, 4)),
                                                              " ".join(T.si(b - a, u, 4))), T.MATH))
            return out
        i = self.cursor_ch
        if i == 2:
            if not self.math:
                return [(tr("Курсори M: увімкніть математику (M = CH1 + CH2 тощо)"), T.MUTED)]
            m = self.math
            v = [(gy + gh / 2 - (gy + gh * f)) / (gh / 8) * m["vdiv"] for f in self.cur_y]
            return [("M  Y1 %s   Y2 %s" % (" ".join(T.si(v[0], m["unit"], 4)), " ".join(T.si(v[1], m["unit"], 4))),
                     T.MATH), ("ΔY %s" % " ".join(T.si(v[0] - v[1], m["unit"], 4)), T.MATH)]
        vdiv = self.ch_vdiv(i)
        if not vdiv:
            return [(tr("Курсори напруги: немає даних каналу"), T.MUTED)]
        z = self.ch_zero(i, gy, gh)
        v = [(z - (gy + gh * f)) / (gh / 8) * vdiv for f in self.cur_y]
        return [("CH%d  Y1 %s   Y2 %s" % (i + 1, volts_text(v[0]), volts_text(v[1])), T.CH[i]),
                ("ΔY %s" % volts_text(v[0] - v[1]), T.CH[i])]

    def xy_cursor_lines(self):
        """XY: вертикальні курсори - напруга CH1 (вісь X), горизонтальні - CH2 (вісь Y); нуль у центрі."""
        d = self.data
        if not d or not d.get("valid"):
            return [(tr("XY: немає кадру"), T.MUTED)]
        a, b = d["channels"]
        if self.cursor_mode == 1:
            if not a["vdiv_mv"]:
                return [(tr("XY: немає даних CH1"), T.MUTED)]
            v = [(f - 0.5) * 12 * a["vdiv_mv"] / 1000.0 for f in self.cur_x]
            return [("X (CH1)  X1 %s   X2 %s" % (volts_text(v[0]), volts_text(v[1])), T.CH[0]),
                    ("ΔX %s" % volts_text(v[1] - v[0]), T.CH[0])]
        if not b["vdiv_mv"]:
            return [(tr("XY: немає даних CH2"), T.MUTED)]
        v = [(0.5 - f) * 8 * b["vdiv_mv"] / 1000.0 for f in self.cur_y]
        return [("Y (CH2)  Y1 %s   Y2 %s" % (volts_text(v[0]), volts_text(v[1])), T.CH[1]),
                ("ΔY %s" % volts_text(v[0] - v[1]), T.CH[1])]

    def cursor_color(self):
        if self.cursor_mode == 1:
            return T.CH[0] if self.math_mode == 4 else T.TEXT_BRIGHT
        if self.math_mode == 4:
            return T.CH[1]
        return T.MATH if self.cursor_ch == 2 else T.CH[self.cursor_ch]

    def draw_math(self, p, gx, gy, gw, gh):
        """Траса M: нуль посередині сітки, своя шкала; підпис і вимірювання в правому нижньому куті."""
        m = self.math
        volts = m["volts"]
        d = self.data
        if d.get("full") and not self.show_all and d["view_count"]:
            volts = volts[d["view_start"]:d["view_start"] + d["view_count"]]
        n = len(volts)
        if n < 2:
            return
        zero = gy + gh / 2
        path = QPainterPath()
        for k, v in enumerate(volts):
            y = min(max(zero - v / m["vdiv"] * (gh / 8), gy), gy + gh)
            xx = gx + gw * k / (n - 1)
            if k:
                path.lineTo(xx, y)
            else:
                path.moveTo(xx, y)
        col = QColor(T.MATH)
        p.setPen(QPen(col, 1.4 if n <= 600 else 1.0))
        p.drawPath(path)
        p.setFont(T.mono(10, True))
        p.fillRect(2, int(zero) - 7, 14, 14, col)
        p.setPen(QColor(T.CANVAS))
        p.drawText(2, int(zero) - 7, 14, 14, Qt.AlignmentFlag.AlignCenter, "M")
        u = m["unit"]
        me = m["meas"]
        txt = tr("M = %s  %s %s/под   Vpp %s %s   сер. %s %s   RMS %s %s") % (
            m["name"], *T.si(m["vdiv"], u, 3), *T.si(me["vpp"], u, 3), *T.si(me["mean"], u, 3),
            *T.si(me["rms"], u, 3))
        p.setFont(T.mono(10, True))
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(txt) + 12
        bg = QColor(T.WINDOW)
        bg.setAlpha(215)
        p.fillRect(gx + gw - tw - 4, gy + gh - 22, tw, 18, bg)
        p.setPen(col)
        p.drawText(gx + gw - tw + 2, gy + gh - 9, txt)

    def draw_xy(self, p, gx, gy, gw, gh):
        """XY: CH1 по горизонталі, CH2 по вертикалі, нуль у центрі, шкали каналів (В/под)."""
        d = self.data
        a, b = d["channels"]
        p.setFont(T.mono(11, True))
        if not (a["enabled"] and b["enabled"] and a["volts"] and b["volts"] and a["vdiv_mv"] and b["vdiv_mv"]):
            p.setPen(QColor(T.MUTED))
            p.drawText(QRectF(gx, gy, gw, gh), Qt.AlignmentFlag.AlignCenter, tr("XY: потрібні обидва канали"))
            return
        n = min(len(a["volts"]), len(b["volts"]))
        sx = (gw / 12) / (a["vdiv_mv"] / 1000.0)
        sy = (gh / 8) / (b["vdiv_mv"] / 1000.0)
        cx, cy = gx + gw / 2, gy + gh / 2
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        for k in range(n):
            x = min(max(cx + a["volts"][k] * sx, gx), gx + gw)
            y = min(max(cy - b["volts"][k] * sy, gy), gy + gh)
            if k:
                path.lineTo(x, y)
            else:
                path.moveTo(x, y)
        p.setPen(QPen(QColor(T.MATH), 1.2))
        p.drawPath(path)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        p.setPen(QColor(T.CH[0]))
        p.drawText(gx + gw - 170, gy + gh - 8, tr("X: CH1 %s/под") % mv_text(a["vdiv_mv"]))
        p.setPen(QColor(T.CH[1]))
        p.drawText(gx + gw - 170, gy + 18, tr("Y: CH2 %s/под") % mv_text(b["vdiv_mv"]))

    def draw_refs(self, p, gx, gy, gw, gh):
        """Опорні кадри: тонкі лінії кольору R1 / R2 (CH1 суцільна, CH2 пунктир) у масштабі живих каналів і
        за часом від тригера, тож їх можна порівнювати з живим сигналом навіть після зміни розгортки."""
        d = self.data
        live = d and d.get("valid")
        legend = []
        for r, ref in enumerate(self.refs):
            if not ref or not ref["show"]:
                continue
            rd = ref["data"]
            win = self.shown() if live else None      # None: живих точок немає (обидва канали вимкнені)
            t0, span = SM.frame_window(d, *win) if win else SM.frame_window(rd)
            for i in range(2):
                pts = SM.ref_trace(rd, i, t0, span)
                if len(pts) < 2:
                    continue
                vdiv = (self.ch_vdiv(i) if live else None) or rd["channels"][i]["vdiv_mv"] / 1000.0 or 1.0
                zero = self.ch_zero(i, gy, gh)
                path = QPainterPath()
                for k, (fx, v) in enumerate(pts):
                    xy = (gx + gw * fx, min(max(zero - v / vdiv * (gh / 8), gy), gy + gh))
                    if k:
                        path.lineTo(*xy)
                    else:
                        path.moveTo(*xy)
                col = QColor(T.REF[r])
                col.setAlpha(190)
                p.setPen(QPen(col, 1.2, Qt.PenStyle.SolidLine if i == 0 else Qt.PenStyle.DashLine))
                p.drawPath(path)
            legend.append(("R%d %s" % (r + 1, ref["label"]), T.REF[r]))
        if legend:
            p.setFont(T.mono(10, True))
            fm = p.fontMetrics()
            y = gy + 14
            for text, color in legend:
                p.setPen(QColor(color))
                p.drawText(gx + gw - fm.horizontalAdvance(text) - 8, y, text)
                y += fm.height()

    def draw_annotations(self, p, gx, gy, gw, gh):
        """Смуга з декодованими байтами над нижнім краєм сітки."""
        rng = self.shown()
        if not rng:
            return
        s0, cnt = rng
        band_y, band_h = gy + gh - 42, 18
        p.setFont(T.mono(10, True))
        fm = p.fontMetrics()

        def x_of(pos):
            return gx + gw * (pos - s0) / (cnt - 1)

        for a in self.annotations:
            col = QColor(a["color"])
            if a.get("end") is None:                # START / STOP: вертикальна позначка з літерою
                x = x_of(a["start"])
                if not gx <= x <= gx + gw:
                    continue
                p.setPen(QPen(col, 1, Qt.PenStyle.DashLine))
                p.drawLine(int(x), gy, int(x), band_y + band_h)
                p.setPen(col)
                p.drawText(int(x) - 8, band_y, 16, band_h, Qt.AlignmentFlag.AlignCenter, a["text"])
                continue
            x1, x2 = x_of(a["start"]), x_of(a["end"])
            if x2 < gx or x1 > gx + gw:
                continue
            x1, x2 = max(x1, gx), min(x2, gx + gw)
            w = x2 - x1
            if w < 2:
                continue
            fill = QColor(col)
            fill.setAlpha(60)
            r = QRectF(x1, band_y, w, band_h)
            p.setPen(QPen(col, 1))
            p.setBrush(fill)
            p.drawRoundedRect(r, 3, 3)
            p.setBrush(Qt.BrushStyle.NoBrush)
            for text in (a["text"], a.get("short", "")):
                if text and fm.horizontalAdvance(text) + 4 <= w:
                    p.setPen(QColor(T.TEXT_BRIGHT))
                    p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
                    break

    def draw_cursors(self, p, gx, gy, gw, gh):
        p.setFont(T.mono(10, True))
        fm = p.fontMetrics()
        if self.cursor_mode == 1:
            col = QColor(self.cursor_color())
            for k, f in enumerate(self.cur_x):
                x = int(gx + gw * f)
                p.setPen(QPen(col, 1, Qt.PenStyle.DashLine))
                p.drawLine(x, gy, x, gy + gh)
                tag = "X%d" % (k + 1)
                tw = fm.horizontalAdvance(tag) + 6
                tx = min(max(x - tw // 2, gx), gx + gw - tw)
                p.fillRect(tx, gy + gh - 16, tw, 14, col)
                p.setPen(QColor(T.CANVAS))
                p.drawText(tx, gy + gh - 16, tw, 14, Qt.AlignmentFlag.AlignCenter, tag)
        else:
            col = QColor(self.cursor_color())
            for k, f in enumerate(self.cur_y):
                y = int(gy + gh * f)
                p.setPen(QPen(col, 1, Qt.PenStyle.DashLine))
                p.drawLine(gx, y, gx + gw, y)
                tag = "Y%d" % (k + 1)
                tw = fm.horizontalAdvance(tag) + 6
                ty = min(max(y - 7, gy), gy + gh - 14)
                p.fillRect(gx + gw - tw - 60, ty, tw, 14, col)
                p.setPen(QColor(T.CANVAS))
                p.drawText(gx + gw - tw - 60, ty, tw, 14, Qt.AlignmentFlag.AlignCenter, tag)
        lines = self.cursor_lines(gy, gh)
        p.setFont(T.mono(11, True))
        fm = p.fontMetrics()
        w = max(fm.horizontalAdvance(t) for t, _ in lines) + 16
        h = len(lines) * (fm.height() + 2) + 8
        bg = QColor(T.WINDOW)
        bg.setAlpha(225)
        p.fillRect(gx + 6, gy + 6, w, h, bg)
        p.setPen(QPen(QColor(T.BORDER_STRONG), 1))
        p.drawRect(gx + 6, gy + 6, w, h)
        y = gy + 10 + fm.ascent()
        for text, color in lines:
            p.setPen(QColor(color))
            p.drawText(gx + 14, y, text)
            y += fm.height() + 2

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.CANVAS))
        p.setPen(QPen(QColor(T.BORDER), 1))
        p.drawRect(0, 0, self.width() - 1, self.height() - 1)
        W, H = self.width(), self.height()
        top, bottom, left, right = self.TOP + 4, 6, 22, 6
        gx, gy, gw, gh = left, top, W - left - right, H - top - bottom
        cfg = self.cfg["v"] if self.cfg else None
        running = self.cfg["running"] if self.cfg else True

        # info line: settings of both channels, timebase, sample rate, RUN/HOLD; trigger on the right
        p.fillRect(1, 1, W - 2, self.TOP, QColor(T.WINDOW))
        p.setPen(QPen(QColor(T.BORDER), 1))
        p.drawLine(1, self.TOP, W - 2, self.TOP)
        p.setFont(T.mono(12, True))
        fm = p.fontMetrics()
        x = 8
        base = 17

        def put(text, color, sep=True):
            nonlocal x
            p.setPen(QColor(color))
            p.drawText(x, base, text)
            x += fm.horizontalAdvance(text)
            if sep:
                p.setPen(QColor(T.GRID_MID))
                p.drawText(x + 4, base, "|")
                x += fm.horizontalAdvance("|") + 8

        if cfg:
            for i in range(2):
                b = 6 + i * 5
                txt = "CH%d %s %s %s" % (i + 1, vdiv_label(cfg[b + 2], cfg[b + 1]), "DC" if cfg[b + 3] else "AC",
                                         "10X" if cfg[b + 1] else "1X") if cfg[b] else tr("CH%d ВИМК") % (i + 1)
                put(txt, T.CH[i] if cfg[b] else T.FAINT)
            put(tr("%s/под") % tb_text(link.TIMEBASES[min(cfg[0], len(link.TIMEBASES) - 1)]), T.TEXT)
            sr = self.sample_rate()
            if sr and W > 700:
                num, unit = T.si(sr, tr("Виб/с"), 3)
                put("%s %s" % (num, unit), T.TEXT)
            put("● RUN" if running else "■ HOLD", T.GOOD if running else T.BAD, sep=False)
            src = cfg[2] - 1
            lvl = (cfg[4] - 128) * vdiv_mv(cfg[8 + src * 5], cfg[7 + src * 5]) / link.COUNTS_PER_DIV / 1000.0
            trig = tr("Тригер: CH%d %s %s") % (src + 1, "↘" if cfg[3] else "↗", volts_text(lvl, 3))
            tw = fm.horizontalAdvance(trig)
            if W - tw - 10 > x + 10:
                p.setPen(QColor(T.CH[src]))
                p.drawText(W - tw - 10, base, trig)
        else:
            put(tr("OpenScope 2C23T · осцилограф"), T.MUTED, sep=False)

        # grid: 12 x 8 divisions, centre lines with ticks
        p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine))
        for i in range(1, 12):
            xx = gx + gw * i / 12
            p.drawLine(int(xx), gy, int(xx), gy + gh)
        for j in range(1, 8):
            y = gy + gh * j / 8
            p.drawLine(gx, int(y), gx + gw, int(y))
        p.setPen(QPen(QColor(T.GRID), 1))
        p.drawRect(gx, gy, gw, gh)
        p.setPen(QPen(QColor(T.GRID_MID), 1))
        p.drawLine(int(gx + gw / 2), gy, int(gx + gw / 2), gy + gh)
        p.drawLine(gx, int(gy + gh / 2), gx + gw, int(gy + gh / 2))
        for i in range(60):
            xx = gx + gw * i / 60
            p.drawLine(int(xx), int(gy + gh / 2 - 2), int(xx), int(gy + gh / 2 + 2))
        for j in range(40):
            y = gy + gh * j / 40
            p.drawLine(int(gx + gw / 2 - 2), int(y), int(gx + gw / 2 + 2), int(y))

        d = self.data
        self.grid = (gx, gy, gw, gh)

        def ch_zero(i):
            return self.ch_zero(i, gy, gh)

        if self.math_mode != 4 and any(r and r["show"] for r in self.refs):
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self.draw_refs(p, gx, gy, gw, gh)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        if not self.connected or not d or not d["valid"]:
            p.setPen(QColor(T.MUTED))
            p.setFont(T.sans(14, True))
            r = QRectF(gx, gy + gh / 2 - 62, gw, 30)
            if not self.connected:
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, tr("Прилад не підключено"))
                hint = tr("Підключи USB-кабель, вибери порт унизу й натисни «Підключитись»")
            else:
                p.drawText(r, Qt.AlignmentFlag.AlignCenter, tr("Немає даних осцилографа"))
                hint = tr("Прилад має бути в режимі осцилографа (Y-T, не ROLL), у стані RUN")
            p.setFont(T.sans(12))
            p.setPen(QColor(T.FAINT))
            p.drawText(QRectF(gx, gy + gh / 2 - 34, gw, 24), Qt.AlignmentFlag.AlignCenter, hint)
        elif self.math_mode == 4:
            self.draw_xy(p, gx, gy, gw, gh)
        else:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            if self.math:
                self.draw_math(p, gx, gy, gw, gh)
            for i, ch in enumerate(d["channels"]):
                if not ch["enabled"] or not ch["volts"]:
                    continue
                vdiv = ch["vdiv_mv"] / 1000.0
                volts = ch["volts"]
                if d.get("full") and not self.show_all and d["view_count"]:
                    volts = volts[d["view_start"]:d["view_start"] + d["view_count"]]
                n = len(volts)
                if n < 2:
                    continue
                path = QPainterPath()
                for k, v in enumerate(volts):
                    y = min(max(ch_zero(i) - v / vdiv * (gh / 8), gy), gy + gh)
                    xx = gx + gw * k / (n - 1)
                    if k:
                        path.lineTo(xx, y)
                    else:
                        path.moveTo(xx, y)
                p.setPen(QPen(QColor(T.CH[i]), 1.6 if n <= 600 else 1.0))
                p.drawPath(path)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # channel zero markers: small boxes with the channel number at the left edge
        p.setFont(T.mono(10, True))
        for i, color in enumerate(T.CH):
            if self.math_mode == 4 or (cfg and not cfg[6 + i * 5]):
                continue
            zy = int(min(max(ch_zero(i), gy + 7), gy + gh - 7))
            p.fillRect(2, zy - 7, 14, 14, QColor(color))
            p.setPen(QColor(T.CANVAS))
            p.drawText(2, zy - 7, 14, 14, Qt.AlignmentFlag.AlignCenter, str(i + 1))

        # trigger level: dashed line + tag "T 6.00 В" at the right edge
        if cfg and self.math_mode != 4:
            src = cfg[2] - 1
            vdiv_v = vdiv_mv(cfg[8 + src * 5], cfg[7 + src * 5]) / 1000.0
            lvl_v = (cfg[4] - 128) * vdiv_v / link.COUNTS_PER_DIV
            ty = ch_zero(src) - lvl_v / vdiv_v * (gh / 8)
            if gy <= ty <= gy + gh:
                col = QColor(T.CH[src])
                p.setPen(QPen(col, 1, Qt.PenStyle.DashLine))
                p.drawLine(gx, int(ty), gx + gw, int(ty))
                tag = "T " + volts_text(lvl_v, 3)
                p.setFont(T.mono(10, True))
                tw = p.fontMetrics().horizontalAdvance(tag) + 8
                p.fillRect(gx + gw - tw, int(ty) - 8, tw, 16, col)
                p.setPen(QColor(T.CANVAS))
                p.drawText(gx + gw - tw, int(ty) - 8, tw, 16, Qt.AlignmentFlag.AlignCenter, tag)

        if d and d.get("full") and d.get("valid"):
            p.setPen(QColor(T.FAINT))
            p.setFont(T.mono(10))
            txt = tr("%d точок · %s") % (d["count"], tr("весь буфер") if self.show_all else tr("вікно %d") % d["view_count"])
            p.drawText(gx + 6, gy + gh - 6, txt)

        if self.annotations:
            self.draw_annotations(p, gx, gy, gw, gh)
        if self.cursor_mode:
            self.draw_cursors(p, gx, gy, gw, gh)


class SpectrumView(QWidget):
    """Спектр (FFT) обох каналів з усього буфера захоплення: дБВ (0 дБВ = 1 В RMS) від частоти."""
    TOP = 22
    SPAN_DB = 100

    def __init__(self):
        super().__init__()
        self.setMinimumSize(360, 130)
        self.setMouseTracking(True)
        self.window_name = "Ганна"                 # внутрішня назва вікна (scope_math.WINDOWS); показ - tr()
        self.log_f = False
        self.acc = [SM.SpectrumAccumulator(), SM.SpectrumAccumulator()]
        self.specs = [None, None]
        self.peaks = [[], []]
        self.thd = [None, None]
        self.last_frame = None
        self.hover_x = None
        self.plot = None
        self.connected = False

    def set_window(self, name):
        self.window_name = name
        self.reset()

    def set_mode(self, mode):
        for a in self.acc:
            a.set_mode(mode)
        self.reset()

    def reset(self):
        for a in self.acc:
            a.reset()
        self.last_frame = None
        self.update()

    def set_data(self, d):
        if not d or not d.get("valid"):
            self.specs = [None, None]
            self.update()
            return
        frame = (d.get("frame"), d.get("count"), d.get("period_ns"))
        if frame == self.last_frame:
            return                              # той самий кадр (HOLD) - не додавати вдруге до усереднення
        self.last_frame = frame
        for i, ch in enumerate(d["channels"]):
            sp = SM.spectrum(ch["volts"], d["period_ns"], self.window_name) if ch["enabled"] else None
            if sp is None:
                self.specs[i], self.peaks[i], self.thd[i] = None, [], None
                self.acc[i].reset()
                continue
            sp = self.acc[i].add(sp)
            self.specs[i] = sp
            self.peaks[i] = SM.peaks(sp, 5, min_db=-70.0)
            self.thd[i] = SM.thd(sp, self.peaks[i][0][0]) if self.peaks[i] else None
        self.update()

    def leaveEvent(self, _e):
        self.hover_x = None
        self.update()

    def mouseMoveEvent(self, e):
        self.hover_x = e.position().x()
        self.update()

    def f_range(self):
        sp = next((s for s in self.specs if s), None)
        if not sp:
            return None
        fmax = sp["freqs"][-1]
        return (sp["df"] if self.log_f else 0.0), fmax

    def f_to_x(self, f, f0, f1, gx, gw):
        if self.log_f:
            f = max(f, f0)
            return gx + gw * math.log10(f / f0) / math.log10(f1 / f0)
        return gx + gw * (f - f0) / (f1 - f0)

    def x_to_f(self, x, f0, f1, gx, gw):
        r = min(max((x - gx) / gw, 0.0), 1.0)
        return f0 * (f1 / f0) ** r if self.log_f else f0 + r * (f1 - f0)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.CANVAS))
        p.setPen(QPen(QColor(T.BORDER), 1))
        p.drawRect(0, 0, self.width() - 1, self.height() - 1)
        W, H = self.width(), self.height()
        gx, gy = 46, self.TOP + 6
        gw, gh = W - gx - 10, H - gy - 22
        self.plot = (gx, gy, gw, gh)
        p.fillRect(1, 1, W - 2, self.TOP, QColor(T.WINDOW))
        p.setPen(QPen(QColor(T.BORDER), 1))
        p.drawLine(1, self.TOP, W - 2, self.TOP)
        p.setFont(T.mono(11, True))
        sp0 = next((s for s in self.specs if s), None)
        mode = self.acc[0].mode
        head = tr("Спектр · вікно %s · %s") % (tr(self.window_name), tr(mode))
        if sp0:
            used = max(a.frames_used() for a in self.acc)
            if mode.startswith("Усереднення"):
                head += " (%d/%s)" % (used, mode.split()[-1])
            head += tr(" · крок %s · %d точок") % (" ".join(T.si(sp0["df"], tr("Гц"), 3)), sp0["n"])
        p.setPen(QColor(T.TEXT))
        p.drawText(8, 16, head)
        head_end = 8 + p.fontMetrics().horizontalAdvance(head)

        rng = self.f_range()
        if not rng or rng[1] <= rng[0]:
            p.setPen(QColor(T.MUTED))
            p.setFont(T.sans(13, True))
            p.drawText(QRectF(gx, gy, gw, gh), Qt.AlignmentFlag.AlignCenter,
                       tr("Немає даних для спектра") if self.connected else tr("Прилад не підключено"))
            return
        f0, f1 = rng
        top_db = max([max(SM.dbv(v) for v in s["rms"]) for s in self.specs if s] + [-60.0])
        top = math.ceil((top_db + 5) / 10.0) * 10
        bottom = top - self.SPAN_DB

        def y_of(db):
            return gy + gh * (top - max(min(db, top), bottom)) / self.SPAN_DB

        # сітка: кожні 10 дБ; по частоті - 10 поділок або декади
        p.setFont(T.mono(9))
        fm = p.fontMetrics()
        for k in range(self.SPAN_DB // 10 + 1):
            db = top - k * 10
            y = int(y_of(db))
            p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine if k % self.SPAN_DB else Qt.PenStyle.SolidLine))
            p.drawLine(gx, y, gx + gw, y)
            if k % 2 == 0:
                p.setPen(QColor(T.FAINT))
                p.drawText(2, y - 7, gx - 6, 14, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                           "%d" % db)
        ticks = []
        if self.log_f:
            dec = 10 ** math.floor(math.log10(f0))
            while dec <= f1:
                for m in (1, 2, 5):
                    if f0 <= m * dec <= f1:
                        ticks.append((m * dec, m == 1))
                dec *= 10
        else:
            every = 1 if gw >= 700 else 2               # вузький графік - підпис через поділку
            ticks = [(f0 + (f1 - f0) * k / 10, k % every == 0) for k in range(11)]
        for f, label in ticks:
            x = int(self.f_to_x(f, f0, f1, gx, gw))
            p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine))
            p.drawLine(x, gy, x, gy + gh)
            if label:
                num, unit = T.si(f, tr("Гц"), 3)
                txt = num + " " + unit
                tw = fm.horizontalAdvance(txt)
                p.setPen(QColor(T.FAINT))
                p.drawText(int(min(max(x - tw / 2, gx), gx + gw - tw)), gy + gh + 14, txt)
        p.setPen(QPen(QColor(T.GRID), 1))
        p.drawRect(gx, gy, gw, gh)
        p.save()                                    # підпис осі рівня - вертикально ліворуч
        p.translate(11, gy + gh / 2)
        p.rotate(-90)
        p.setPen(QColor(T.FAINT))
        p.drawText(-40, -6, 80, 12, Qt.AlignmentFlag.AlignCenter, tr("дБВ"))
        p.restore()

        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        for i in (1, 0):
            sp = self.specs[i]
            if not sp:
                continue
            path = QPainterPath()
            first = True
            for f, v in zip(sp["freqs"], sp["rms"]):
                if f < f0:
                    continue
                x, y = self.f_to_x(f, f0, f1, gx, gw), y_of(SM.dbv(v))
                if first:
                    path.moveTo(x, y)
                    first = False
                else:
                    path.lineTo(x, y)
            p.setPen(QPen(QColor(T.CH[i]), 1.2))
            p.drawPath(path)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, False)

        # піки: номери над піками і таблиця праворуч угорі
        p.setFont(T.mono(9, True))
        lines = []
        for i in (0, 1):
            sp = self.specs[i]
            if not sp:
                continue
            col = QColor(T.CH[i])
            for k, (f, db, v) in enumerate(self.peaks[i][:3 if gh >= 200 else 1]):   # низький графік - лише головний
                x, y = int(self.f_to_x(f, f0, f1, gx, gw)), int(y_of(db))
                p.setPen(col)
                p.drawText(x - 6, y - 14, 12, 12, Qt.AlignmentFlag.AlignCenter, str(k + 1))
                lines.append((tr("CH%d %d: %s  %.1f дБВ  %s") % (i + 1, k + 1, " ".join(T.si(f, tr("Гц"), 5)), db,
                                                              volts_text(v, 3)), T.CH[i]))
            extra = "DC %s" % volts_text(sp["dc"], 3)
            if self.thd[i] is not None and len(self.peaks[i]) > 1:
                extra += "   THD %.2f %%" % (self.thd[i] * 100)
            lines.append(("CH%d " % (i + 1) + extra, T.CH[i]))
        if lines:
            p.setFont(T.mono(10, True))
            fm2 = p.fontMetrics()
            w = max(fm2.horizontalAdvance(t) for t, _ in lines) + 14
            h = len(lines) * (fm2.height() + 1) + 8
            bg = QColor(T.WINDOW)
            bg.setAlpha(215)
            bx = gx + gw - w - 6
            p.fillRect(bx, gy + 6, w, h, bg)
            y = gy + 10 + fm2.ascent()
            for text, color in lines:
                p.setPen(QColor(color))
                p.drawText(bx + 7, y, text)
                y += fm2.height() + 1

        # наведення мишею: частота і рівні під курсором
        if self.hover_x is not None and gx <= self.hover_x <= gx + gw:
            f = self.x_to_f(self.hover_x, f0, f1, gx, gw)
            p.setPen(QPen(QColor(T.GRID_MID), 1, Qt.PenStyle.DashLine))
            p.drawLine(int(self.hover_x), gy, int(self.hover_x), gy + gh)
            parts = [" ".join(T.si(f, tr("Гц"), 4))]
            for i, sp in enumerate(self.specs):
                if sp:
                    k = min(max(int(round(f / sp["df"])), 1), len(sp["rms"]) - 1)
                    parts.append(tr("CH%d %.1f дБВ") % (i + 1, SM.dbv(sp["rms"][k])))
            txt = "   ".join(parts)
            p.setFont(T.mono(11, True))
            tw = p.fontMetrics().horizontalAdvance(txt)
            p.setPen(QColor(T.TEXT_BRIGHT))
            if W - tw - 10 > head_end + 12:
                p.drawText(W - tw - 10, 16, txt)
            else:                                   # вузьке вікно: унизу графіка, щоб не налізти на заголовок
                bg = QColor(T.WINDOW)
                bg.setAlpha(215)
                p.fillRect(gx + 4, gy + gh - 20, tw + 8, 18, bg)
                p.drawText(gx + 8, gy + gh - 6, txt)


class DmmGraph(QWidget):
    """Readings of the multimeter over time."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(120)
        self.points = []
        self.color = T.MODE["dmm"]

    def set_points(self, pts):
        self.points = pts
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.CANVAS))
        W, H = self.width(), self.height()
        left, right, top, bottom = 72, 12, 10, 24
        gw, gh = W - left - right, H - top - bottom
        p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine))
        for j in range(5):
            y = top + gh * j / 4
            p.drawLine(left, int(y), left + gw, int(y))
        for i in range(11):
            xx = left + gw * i / 10
            p.drawLine(int(xx), top, int(xx), top + gh)
        p.setPen(QPen(QColor(T.GRID), 1))
        p.drawRect(left, top, gw, gh)
        if len(self.points) < 2:
            p.setPen(QColor(T.MUTED))
            p.setFont(T.sans(12))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, tr("Графік з'явиться після кількох вимірів"))
            return
        t_end = self.points[-1][0]
        t_start = max(self.points[0][0], t_end - 300)        # останні 5 хвилин
        pts = [(t, v) for t, v, _ in self.points if t >= t_start]
        unit = self.points[-1][2]
        vmin = min(v for _, v in pts)
        vmax = max(v for _, v in pts)
        if vmax - vmin < 1e-9:
            vmin, vmax = vmin - 0.5, vmax + 0.5
        span_t = max(t_end - t_start, 1e-6)
        p.setPen(QColor(T.MUTED))
        p.setFont(T.mono(10))
        for j in range(5):
            val = vmax - (vmax - vmin) * j / 4
            p.drawText(4, int(top + gh * j / 4 + 4), "%.5g %s" % (val, unit))
        p.drawText(left, H - 7, tr("-%.0f с") % span_t)
        p.drawText(left + gw - 30, H - 7, tr("зараз"))
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        path = QPainterPath()
        for k, (t, v) in enumerate(pts):
            xx = left + gw * (t - t_start) / span_t
            y = top + gh * (vmax - v) / (vmax - vmin)
            if k:
                path.lineTo(xx, y)
            else:
                path.moveTo(xx, y)
        p.setPen(QPen(QColor(self.color), 1.6))
        p.drawPath(path)


# --- generator waveform shapes (for the tiles and the preview) ---------------
def wave_value(name, x, duty=0.5):
    """Normalised value (-1..1) of a generator waveform at phase x (0..1), drawn like the instrument."""
    s = math.sin(2 * math.pi * x)
    if name == "SINE":
        return s
    if name == "RECT":
        return 0.9 if x < duty else -0.9
    if name == "SAW":
        return 2 * x - 1
    if name == "HALF":
        return 2 * max(s, 0) - 1
    if name == "FULL":
        return 2 * abs(s) - 1
    if name == "P STEP":
        return min(math.floor(x * 5), 4) / 2 - 1
    if name == "R STEP":
        return 1 - min(math.floor(x * 5), 4) / 2
    if name == "EXP UP":
        return (math.exp(4 * x) - 1) / (math.exp(4) - 1) * 2 - 1
    if name == "EXP DN":
        return math.exp(-5 * x) * 2 - 1
    if name == "DC":
        return 0.6
    if name == "MULTI AUD":
        return (s + 0.5 * math.sin(6 * math.pi * x) + 0.3 * math.sin(10 * math.pi * x)) / 1.4
    if name == "SINK PLS":
        t = (x - 0.5) * 24
        return (1.0 if abs(t) < 1e-9 else math.sin(t) / t) * 1.7 - 0.7
    if name == "LORENTZ":
        return 2 / (1 + ((x - 0.5) * 14) ** 2) - 1
    if name == "TRIANGLE":
        d = min(max(duty, 0.01), 0.99)
        return (x / d * 2 - 1) if x < d else (1 - (x - d) / (1 - d) * 2)
    if name == "NOISE":
        h = math.sin(int(x * 97) * 12.9898) * 43758.5453
        return (h - math.floor(h)) * 1.8 - 0.9
    if name == "ARBITRARY":
        return 0.8 * math.sin(2 * math.pi * x) * (1 if x < 0.5 else 0.4) + 0.2 * math.sin(14 * math.pi * x)
    return 0.0


def draw_wave(p, rect, name, color, duty=0.5, periods=1, width=1.6):
    path = QPainterPath()
    n = max(int(rect.width()), 2)
    for k in range(n + 1):
        ph = (k / n * periods) % 1.0
        y = rect.center().y() - wave_value(name, ph, duty) * rect.height() / 2
        xx = rect.left() + rect.width() * k / n
        if k:
            path.lineTo(xx, y)
        else:
            path.moveTo(xx, y)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setPen(QPen(QColor(color), width))
    p.drawPath(path)


def wave_icon(name, color, w=56, h=26):
    pm = QPixmap(w, h)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    draw_wave(p, QRectF(2, 3, w - 4, h - 6), name, color, width=1.4)
    p.end()
    return QIcon(pm)


class WavePreview(QWidget):
    """Large preview of the selected generator waveform (two periods)."""

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(140)
        self.name, self.duty, self.on = "SINE", 0.5, False

    def set_wave(self, name, duty, on):
        self.name, self.duty, self.on = name, duty, on
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.CANVAS))
        W, H = self.width(), self.height()
        p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine))
        for i in range(1, 8):
            p.drawLine(int(W * i / 8), 0, int(W * i / 8), H)
        for j in range(1, 4):
            p.drawLine(0, int(H * j / 4), W, int(H * j / 4))
        p.setPen(QPen(QColor(T.GRID_MID), 1))
        p.drawLine(0, H // 2, W, H // 2)
        p.setPen(QPen(QColor(T.BORDER), 1))
        p.drawRect(0, 0, W - 1, H - 1)
        color = T.MODE["gen"] if self.on else T.FAINT
        draw_wave(p, QRectF(10, 16, W - 20, H - 32), self.name, color, self.duty, periods=2, width=2.0)
        p.setFont(T.mono(11, True))
        p.setPen(QColor(color))
        p.drawText(10, 16, self.name)


class ModeTabBar(QTabBar):
    """Tab bar with a coloured strip on the selected tab, in the instrument's mode colour."""

    def __init__(self):
        super().__init__()
        self.colors = []
        self.setDrawBase(False)
        self.setExpanding(False)

    def paintEvent(self, e):
        super().paintEvent(e)
        i = self.currentIndex()
        if 0 <= i < len(self.colors):
            p = QPainter(self)
            r = self.tabRect(i)
            p.fillRect(r.left(), r.top(), r.width(), 2, QColor(self.colors[i]))


class StatusLine(QFrame):
    """One-line status bar: connection | firmware | frame time | errors | battery | message."""

    def __init__(self):
        super().__init__()
        self.setObjectName("StatusLine")
        self.setFixedHeight(24)
        h = QHBoxLayout(self)
        h.setContentsMargins(10, 0, 10, 0)
        h.setSpacing(0)
        self.conn = QLabel()
        self.fw = QLabel()
        self.frame = QLabel()
        self.errors = QLabel()
        self.battery = QLabel()
        self.msg = QLabel()
        self.msg.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.msg.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.parts = [self.conn, self.fw, self.frame, self.errors, self.battery]
        for w in self.parts:
            h.addWidget(w)
        h.addWidget(self.msg, 1)
        self.message = ""
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(lambda: self.showMessage(""))
        self.set_connected(False)

    def set_part(self, w, text, color=None):
        w.setText(("%s    " % text) if text else "")
        w.setStyleSheet("color:%s;" % color if color else "")

    def set_connected(self, on, port=""):
        if on:
            self.set_part(self.conn, tr("● Підключено %s") % port, T.GOOD)
        else:
            self.set_part(self.conn, tr("○ Не підключено"), T.MUTED)
            for w in self.parts[1:]:
                self.set_part(w, "")

    def showMessage(self, text, timeout_ms=0):
        self.message = text
        fm = self.msg.fontMetrics()
        self.msg.setText(fm.elidedText(text, Qt.TextElideMode.ElideMiddle, max(self.msg.width(), 200)))
        self.msg.setToolTip(text)
        if timeout_ms:
            self.timer.start(timeout_ms)

    def currentMessage(self):
        return self.message

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.showMessage(self.message)


class KeyFilter(QObject):
    """Клавіатура ПК як кнопки приладу - лише на вкладці «Екран і кнопки»."""
    KEYS = {Qt.Key.Key_Up: "UP", Qt.Key.Key_Down: "DOWN", Qt.Key.Key_Left: "LEFT", Qt.Key.Key_Right: "RIGHT",
            Qt.Key.Key_Return: "OK", Qt.Key.Key_Enter: "OK", Qt.Key.Key_M: "MENU", Qt.Key.Key_Escape: "MENU",
            Qt.Key.Key_A: "AUTO", Qt.Key.Key_S: "SAVE", Qt.Key.Key_1: "CH1", Qt.Key.Key_2: "CH2",
            Qt.Key.Key_F1: "MOVE", Qt.Key.Key_F2: "F2", Qt.Key.Key_F3: "F3", Qt.Key.Key_F4: "F4",
            Qt.Key.Key_Exclam: "CH1", Qt.Key.Key_At: "CH2"}

    def __init__(self, main):
        super().__init__(main)
        self.main = main

    def eventFilter(self, obj, e):
        if e.type() != QEvent.Type.KeyPress or self.main.tabs.currentWidget() is not self.main.screen_tab:
            return False
        if not self.main.isActiveWindow() or isinstance(QApplication.focusWidget(), (QLineEdit, QPlainTextEdit)):
            return False
        name = self.KEYS.get(Qt.Key(e.key()))
        if not name:
            return False
        if not e.isAutoRepeat():
            self.main.press(name, long=bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier))
        return True


def clear_layout(lay):
    while lay.count():
        it = lay.takeAt(0)
        if it.widget():
            it.widget().deleteLater()
        elif it.layout():
            clear_layout(it.layout())


def hbox(*widgets, spacing=6, stretch_at=None):
    h = QHBoxLayout()
    h.setSpacing(spacing)
    h.setContentsMargins(0, 0, 0, 0)
    for i, w in enumerate(widgets):
        if w is None:
            h.addStretch(1)
        elif isinstance(w, QWidget):
            h.addWidget(w, 1 if i == stretch_at else 0)
        else:
            h.addLayout(w)
    return h


# =============================================================================
class Main(QMainWindow):
    TABS = [(tr("Осцилограф"), "scope"), (tr("Рецепти вимірювань"), "recipes"), (tr("Мультиметр"), "dmm"),
            (tr("Генератор"), "gen"), (tr("Екран і кнопки"), "screen"), (tr("Журнал"), "log")]

    def __init__(self):
        super().__init__()
        self.setWindowTitle(tr("2C23T Control %s - програма для FNIRSI 2C23T") % paths.APP_VERSION)
        self.worker = None
        self.last_edit = 0.0
        self.cfg_cache = None
        self.compact = None
        self.dev_info = {}
        self.setStyleSheet(T.stylesheet())
        root = QWidget()
        self.setCentralWidget(root)
        self.setMinimumSize(900, 560)
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self.tabs = QTabWidget()
        self.tab_bar = ModeTabBar()
        self.tabs.setTabBar(self.tab_bar)
        self.tabs.setIconSize(QPixmap(12, 12).size())
        self.tabs.setContentsMargins(0, 6, 0, 0)
        v.addSpacing(6)
        v.addWidget(self.tabs, 1)
        builders = [self.build_scope_tab, self.build_recipes_tab, self.build_dmm_tab, self.build_gen_tab,
                    self.build_screen_tab, self.build_log_tab]
        for (title, key), build in zip(self.TABS, builders):
            w = build()
            self.tabs.addTab(w, T.dot_icon(T.MODE[key]), title)
            self.tab_bar.colors.append(T.MODE[key])
        self.recipes_tab = self.tabs.widget(1)
        self.screen_tab = self.tabs.widget(4)
        self.tabs.currentChanged.connect(lambda _i: (self.tab_bar.update(), QTimer.singleShot(0, self.show_screen),
                                                     self.sync_upstream_mode()))

        # «підвал»: підключення, стан зв'язку, батарея, повідомлення, тека останнього збереженого файлу
        foot = QFrame()
        foot.setObjectName("Footer")
        fl = QHBoxLayout(foot)
        fl.setContentsMargins(8, 4, 8, 4)
        fl.setSpacing(6)
        self.ports = QComboBox()
        self.ports.setMinimumWidth(200)
        self.ports.setToolTip(tr("COM-порт приладу"))
        refresh = QPushButton("⟳")
        refresh.setToolTip(tr("Оновити список портів"))
        refresh.clicked.connect(self.fill_ports)
        self.connect_btn = QPushButton(tr("Підключитись"))
        self.connect_btn.setObjectName("Connect")
        self.connect_btn.setMinimumWidth(110)
        self.connect_btn.clicked.connect(self.toggle)
        self.status_line = StatusLine()
        self.dev_lbl = QLabel()
        self.dev_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:11px;" % (T.MUTED, T.MONO))
        self.last_saved = ""
        self.saved_btn = T.folder_button(lambda: self.last_saved, "")
        self.saved_btn.setToolTip(tr("Відкрити теку з останнім збереженим файлом"))
        self.saved_btn.setEnabled(False)
        self.lang_box = QComboBox()
        for code, name in i18n.LANGS:
            self.lang_box.addItem(name, code)
        self.lang_box.setCurrentIndex([c for c, _n in i18n.LANGS].index(i18n.LANG))
        self.lang_box.setToolTip("Мова інтерфейсу / Interface language (після перезапуску / after restart)")
        self.lang_box.currentIndexChanged.connect(self.on_lang)
        for x in (self.ports, refresh, self.connect_btn):
            fl.addWidget(x)
        fl.addSpacing(6)
        fl.addWidget(self.status_line, 1)
        fl.addWidget(self.saved_btn)
        fl.addWidget(self.dev_lbl)
        fl.addWidget(self.lang_box)
        v.addWidget(foot)
        self.status_hold_until = 0.0
        self.settings = QSettings("OpenScope", "OpenScope-USB-PC")   # стара назва: щоб налаштування вікна не загубилися
        self.restore_scope_view()
        self.fill_ports()
        self.active_checks = []
        self.reload_recipes()
        self.set_conn_ui(False)
        QTimer.singleShot(0, self.auto_pick)

        self.send_timer = QTimer(self)
        self.send_timer.setSingleShot(True)
        self.send_timer.timeout.connect(self.send_cfg)
        self.key_filter = KeyFilter(self)
        QApplication.instance().installEventFilter(self.key_filter)

    def on_lang(self, idx):
        code = self.lang_box.itemData(idx)
        i18n.save_choice(code)
        QMessageBox.information(self, "2C23T Control",
                                "Мову інтерфейсу буде змінено після перезапуску програми." if code == "uk" else
                                "The interface language will change after the program is restarted.")

    def statusBar(self):                    # старі виклики showMessage() ідуть у новий рядок стану
        return self.status_line

    # ------------------------------------------------------------ scope tab
    def build_scope_tab(self):
        tab = QWidget()
        outer = QVBoxLayout(tab)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(6)

        # toolbar
        tb = QHBoxLayout()
        tb.setSpacing(6)
        self.run_btn = QPushButton(tr("Старт / Стоп"))
        self.run_btn.setObjectName("Run")
        self.run_btn.setToolTip(tr("Те саме, що кнопка OK на приладі"))
        self.run_btn.clicked.connect(lambda: self.press("OK"))
        auto = QPushButton("AUTO")
        auto.setToolTip(tr("Автоналаштування приладу (кнопка AUTO)"))
        auto.clicked.connect(lambda: self.press("AUTO"))
        self.read_btn = QPushButton(tr("Зчитати з приладу"))
        self.read_btn.clicked.connect(self.read_cfg)
        self.show_all = QPushButton(tr("Весь буфер (2048)"))
        self.show_all.setCheckable(True)
        self.show_all.setToolTip(tr("Показати всі 2048 точок захоплення, а не лише вікно екрана приладу (u10+)"))
        self.show_all.toggled.connect(self.on_show_all)
        self.buf_lbl = QLabel()
        self.buf_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:11px;" % (T.MUTED, T.MONO))
        self.cursor_box = QComboBox()
        for text in (tr("Курсори: вимк"), tr("Курсори: час"), tr("Курсори: напруга CH1"), tr("Курсори: напруга CH2"),
                     tr("Курсори: напруга M")):
            self.cursor_box.addItem(text)
        self.cursor_box.setToolTip(tr("Курсори на осцилограмі. Клацни або тягни мишею - найближчий курсор "
                                   "перейде під мишу. Час відлічується від тригера.\n"
                                   "«Напруга M» - по шкалі траси математики. У режимі XY курсори часу\n"
                                   "міряють CH1 (вісь X), курсори напруги - CH2 (вісь Y)."))
        self.cursor_box.currentIndexChanged.connect(self.on_cursor_mode)
        self.fft_btn = QPushButton(tr("Спектр (FFT)"))
        self.fft_btn.setCheckable(True)
        self.fft_btn.setToolTip(tr("Спектр обох каналів з усього буфера захоплення (2048 точок)"))
        self.fft_btn.toggled.connect(self.on_fft_toggled)
        self.dec_btn = QPushButton(tr("Декодер"))
        self.dec_btn.setCheckable(True)
        self.dec_btn.setToolTip(tr("Розібрати UART, I2C, SPI, 1-Wire або ШІМ / серво з осцилограми (увесь буфер, 2048 точок)"))
        self.dec_btn.toggled.connect(self.on_dec_toggled)
        self.more_btn = QPushButton(tr("Вимірювання+"))
        self.more_btn.setCheckable(True)
        self.more_btn.setToolTip(tr("Період, шпаруватість, фронти 10-90 %, викид, RMS змінної складової -\n"
                                 "з усього буфера захоплення (пораховано програмою)"))
        self.more_btn.toggled.connect(self.on_more_toggled)
        self.math_box = QComboBox()
        for text in self.MATH_MODES:
            self.math_box.addItem(text)
        self.math_box.setToolTip(tr("Математика каналів (третя траса M зі своєю шкалою) або режим XY"))
        self.math_box.currentIndexChanged.connect(self.on_math_mode)
        self.ref_btn = QToolButton()
        self.ref_btn.setText(tr("Опорні"))
        self.ref_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.ref_btn.setToolTip(tr("Опорні осцилограми R1 і R2: запам'ятати кадр і накласти на живий сигнал\n"
                                "для порівняння «до / після». Зберігаються між запусками програми."))
        self.ref_btn.setMenu(self.build_ref_menu())
        for w in (self.run_btn, auto, self.read_btn, self.show_all, self.cursor_box, self.fft_btn, self.dec_btn,
                  self.more_btn, self.math_box, self.ref_btn):
            if w in (self.read_btn, self.cursor_box):
                tb.addSpacing(8)
            tb.addWidget(w)
        tb.addStretch(1)
        tb.addWidget(self.buf_lbl)
        outer.addLayout(tb)
        # протокол upstream: налаштування осцилографа лише кроками, як кнопками приладу
        self.up_row = QWidget()
        ur = QHBoxLayout(self.up_row)
        ur.setContentsMargins(0, 0, 0, 0)
        ur.setSpacing(4)
        ur.addWidget(T.muted(tr("Прошивка upstream:")))
        for text, fn in ((tr("Розгортка −"), lambda: self.up_job(lambda d: d.scope_timebase(-1))),
                         (tr("Розгортка +"), lambda: self.up_job(lambda d: d.scope_timebase(1))),
                         (tr("CH1 В/под −"), lambda: self.up_job(lambda d: d.scope_vdiv(0, -1))),
                         (tr("CH1 В/под +"), lambda: self.up_job(lambda d: d.scope_vdiv(0, 1))),
                         (tr("CH2 В/под −"), lambda: self.up_job(lambda d: d.scope_vdiv(1, -1))),
                         (tr("CH2 В/под +"), lambda: self.up_job(lambda d: d.scope_vdiv(1, 1)))):
            b = QPushButton(text)
            b.clicked.connect(fn)
            ur.addWidget(b)
        ur.addStretch(1)
        self.up_row.hide()
        outer.addWidget(self.up_row)

        body = QHBoxLayout()
        body.setSpacing(8)
        outer.addLayout(body, 1)
        left = QVBoxLayout()
        left.setSpacing(6)
        self.scope_view = ScopeView()
        left.addWidget(self.scope_view, 3)
        left.addWidget(self.build_fft_box(), 2)
        left.addWidget(self.build_dec_box())

        # measurement tiles per channel
        tiles_row = QHBoxLayout()
        tiles_row.setSpacing(6)
        self.meas_tiles = []
        self.meas_heads = []
        self.meas_more = []
        for i in range(2):
            f, fl = T.panel(tr("Канал %d") % (i + 1), T.CH[i])
            fl.setContentsMargins(8, 6, 8, 8)
            head = QLabel("")
            head.setObjectName("Muted")
            f.layout().itemAt(0).layout().insertWidget(2, head)
            state = QLabel("")
            f.layout().itemAt(0).layout().addWidget(state)
            grid = QHBoxLayout()
            grid.setSpacing(4)
            tiles = {}
            for key, name in (("vpp", tr("Розмах (Vpp)")), ("freq", tr("Частота")), ("mean", tr("Середнє")),
                              ("min", tr("Мін")), ("max", tr("Макс"))):
                t = T.Tile(name, T.CH[i], big=18)
                tiles[key] = t
                grid.addWidget(t)
            fl.addLayout(grid)
            more = QWidget()
            g2 = QHBoxLayout(more)
            g2.setContentsMargins(0, 2, 0, 0)
            g2.setSpacing(4)
            mt = {}
            for key, name in self.MORE_MEAS:
                t = T.Tile(name, T.CH[i], big=12)
                mt[key] = t
                g2.addWidget(t)
            more.hide()
            fl.addWidget(more)
            self.meas_more.append((more, mt))
            self.meas_tiles.append(tiles)
            self.meas_heads.append((head, state))
            tiles_row.addWidget(f)
        left.addLayout(tiles_row)
        body.addLayout(left, 1)

        # right panel: recipe, timebase / trigger, channels
        self.recipe_panel = self.build_recipe_panel()
        self.trig_panel = self.build_trigger_panel()
        self.ch_panels = self.build_channel_panels()

        self.export_panel = self.build_export_panel()
        self.side_stack = QStackedWidget()
        full = QWidget()
        self.side_full = QVBoxLayout(full)
        self.side_full.setContentsMargins(0, 0, 2, 0)
        self.side_full.setSpacing(6)
        self.side_full.addStretch(1)
        self.side_tabs = QTabWidget()
        self.side_tabs.setObjectName("SubTabs")
        pages = []
        for title in (tr("Тригер"), tr("Канали"), tr("Рецепт")):
            pw = QWidget()
            pl = QVBoxLayout(pw)
            pl.setContentsMargins(0, 6, 0, 0)
            pl.setSpacing(6)
            pl.addStretch(1)
            sc = QScrollArea()
            sc.setWidget(pw)
            sc.setWidgetResizable(True)
            sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.side_tabs.addTab(sc, title)
            pages.append(pl)
        self.side_set, self.side_ch, self.side_rec = pages
        full_sc = QScrollArea()                    # прокрутка лише якщо вікно зовсім низьке
        full_sc.setWidget(full)
        full_sc.setWidgetResizable(True)
        full_sc.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.side_stack.addWidget(full_sc)
        self.side_stack.addWidget(self.side_tabs)
        body.addWidget(self.side_stack)

        edits = [self.w_tb, self.w_tmode, self.w_tsrc, self.w_tedge]
        sliders = [self.w_tlevel, self.w_hpos]
        for en, probe, vd, dc, pos in self.ch_w:
            edits += [probe, vd, dc]
            sliders.append(pos)
            en.toggled.connect(self.user_edit)
        for c in edits:
            c.activated.connect(self.user_edit)
        for s in sliders:
            s.valueChanged.connect(self.user_edit)
        for ch in self.ch_w:
            ch[1].activated.connect(self.fill_vdiv_items)
        self.fill_vdiv_items()
        self.update_value_labels()
        return tab

    REF_DIR = os.path.join(paths.DATA_DIR, "опорні")

    def build_ref_menu(self):
        m = QMenu(self)
        self.ref_show = []
        for r in range(2):
            name = "R%d" % (r + 1)
            if r:
                m.addSeparator()
            m.addAction(tr("Запам'ятати поточний кадр як %s") % name, lambda r=r: self.ref_capture(r))
            m.addAction(tr("Відкрити CSV як %s…") % name, lambda r=r: self.ref_open(r))
            act = QAction(tr("Показувати %s") % name, m)
            act.setCheckable(True)
            act.toggled.connect(lambda on, r=r: self.ref_toggle(r, on))
            m.addAction(act)
            m.addAction(tr("Прибрати %s") % name, lambda r=r: self.ref_clear(r))
            self.ref_show.append(act)
        return m

    def ref_path(self, r):
        return os.path.join(self.REF_DIR, "R%d.csv" % (r + 1))

    def ref_set(self, r, data, label, save=True):
        self.scope_view.refs[r] = {"data": data, "label": label, "show": True}
        self.ref_show[r].blockSignals(True)
        self.ref_show[r].setChecked(True)
        self.ref_show[r].blockSignals(False)
        if save:                                      # нова опорна (не відновлення при запуску) - показувати
            self.settings.setValue("scope/ref%d_show" % r, True)
            try:
                os.makedirs(self.REF_DIR, exist_ok=True)
                link.save_csv(self.ref_path(r), data, notes=["reference R%d: %s" % (r + 1, label)])
            except OSError as e:
                self.notify(tr("Опорну R%d не збережено на диск: %s") % (r + 1, e))
        self.update_ref_btn()
        self.scope_view.update()

    def ref_capture(self, r):
        d = self.scope_view.data
        if not d or not d.get("valid"):
            QMessageBox.information(self, tr("Опорна осцилограма"), tr("Немає кадру осцилографа (потрібен режим Y-T)."))
            return
        self.ref_set(r, d, time.strftime("%H:%M:%S"))
        self.notify(tr("Кадр запам'ятовано як R%d") % (r + 1))

    def ref_open(self, r):
        folder = self.settings.value("last_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, tr("Відкрити CSV як R%d") % (r + 1), folder, "CSV (*.csv)")
        if not path:
            return
        try:
            data = link.load_csv(path)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, tr("Опорна осцилограма"), tr("Не вдалося прочитати %s:\n%s") % (path, e))
            return
        self.ref_set(r, data, os.path.basename(path))

    def ref_toggle(self, r, on):
        if self.scope_view.refs[r]:
            self.scope_view.refs[r]["show"] = on
            self.settings.setValue("scope/ref%d_show" % r, on)
            self.update_ref_btn()
            self.scope_view.update()
        elif on:
            self.ref_show[r].setChecked(False)

    def ref_clear(self, r):
        self.scope_view.refs[r] = None
        self.ref_show[r].setChecked(False)
        try:
            os.remove(self.ref_path(r))               # копія опорної в теці даних програми
        except OSError:
            pass
        self.update_ref_btn()
        self.scope_view.update()

    def ref_restore(self):
        for r in range(2):
            path = self.ref_path(r)
            if not os.path.exists(path):
                continue
            try:
                data = link.load_csv(path)
            except (OSError, ValueError):
                continue
            label = time.strftime("%d.%m %H:%M", time.localtime(os.path.getmtime(path)))
            self.ref_set(r, data, label, save=False)
            show = str(self.settings.value("scope/ref%d_show" % r, "true")).lower() == "true"
            self.ref_show[r].setChecked(show)

    def update_ref_btn(self):
        on = [("R%d" % (r + 1)) for r, ref in enumerate(self.scope_view.refs) if ref and ref["show"]]
        self.ref_btn.setText(tr("Опорні: ") + " ".join(on) if on else tr("Опорні"))

    def build_fft_box(self):
        """Спектр під осцилограмою: вікно, усереднення, шкала частоти; прихований, поки не ввімкнуто."""
        self.fft_box = QWidget()
        v = QVBoxLayout(self.fft_box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.fft_window = QComboBox()
        for k, name in enumerate(SM.WINDOWS):
            self.fft_window.addItem(tr("Вікно: ") + tr(name), name)
            self.fft_window.setItemData(k, tr(SM.WINDOW_HINTS[name]), Qt.ItemDataRole.ToolTipRole)
        self.fft_window.setToolTip(tr("Вікно перед FFT. Ганна - загальне, Блекмана-Гарріса - слабкі гармоніки, "
                                   "Flat-top - точна амплітуда піків"))
        self.fft_mode = QComboBox()
        self.fft_mode.addItems([tr(m) for m in SM.MODES])
        self.fft_mode.setToolTip(tr("Усереднення зменшує шум (за потужністю, останні N кадрів); "
                                 "утримання максимуму ловить короткі сплески"))
        self.fft_scale = QComboBox()
        self.fft_scale.addItems([tr("Частота: лінійна"), tr("Частота: логарифмічна")])
        reset = QPushButton(tr("Скинути"))
        reset.setToolTip(tr("Почати усереднення / утримання максимуму заново"))
        self.spectrum_view = SpectrumView()
        reset.clicked.connect(self.spectrum_view.reset)
        self.fft_window.currentIndexChanged.connect(self.on_fft_options)
        self.fft_mode.currentIndexChanged.connect(self.on_fft_options)
        self.fft_scale.currentIndexChanged.connect(self.on_fft_options)
        for w in (self.fft_window, self.fft_mode, self.fft_scale, reset):
            row.addWidget(w)
        row.addStretch(1)
        v.addLayout(row)
        v.addWidget(self.spectrum_view, 1)
        self.fft_box.setVisible(False)
        return self.fft_box

    DEC_PROTOCOLS = ["UART", "I2C", "SPI", "1-Wire", tr("ШІМ / серво")]
    UART_FORMATS = [("8N1", 8, "N", 1), ("8E1", 8, "E", 1), ("8O1", 8, "O", 1), ("8N2", 8, "N", 2),
                    ("7E1", 7, "E", 1)]

    def build_dec_box(self):
        """Декодер шин під осцилограмою: налаштування, підсумок і список байтів; прихований, поки не ввімкнуто."""
        self.dec_box = QWidget()
        v = QVBoxLayout(self.dec_box)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(4)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.dec_proto = QComboBox()
        self.dec_proto.addItems(self.DEC_PROTOCOLS)
        self.dec_opts = QStackedWidget()

        def page(*widgets):
            w = QWidget()
            lay = QHBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(6)
            for x in widgets:
                lay.addWidget(x)
            lay.addStretch(1)
            self.dec_opts.addWidget(w)

        self.dec_uart_ch = QComboBox()
        self.dec_uart_ch.addItems([tr("Лінія: CH1"), tr("Лінія: CH2")])
        self.dec_baud = QComboBox()
        self.dec_baud.setEditable(True)
        self.dec_baud.addItems([tr("Авто")] + [str(b) for b in BD.STANDARD_BAUDS])
        self.dec_baud.setToolTip(tr("Швидкість, бод. «Авто» - за найкоротшими імпульсами; можна вписати свою"))
        self.dec_fmt = QComboBox()
        self.dec_fmt.addItems([f[0] for f in self.UART_FORMATS])
        self.dec_fmt.setToolTip(tr("Біти даних, парність (N - немає, E - парна, O - непарна), стоп-біти"))
        self.dec_inv = QCheckBox(tr("Інверсія"))
        self.dec_inv.setToolTip(tr("Рівень спокою низький (RS-232 після перетворювача без інверсії тощо)"))
        page(self.dec_uart_ch, self.dec_baud, self.dec_fmt, self.dec_inv)
        self.dec_i2c_map = QComboBox()
        self.dec_i2c_map.addItems(["SCL = CH1, SDA = CH2", "SCL = CH2, SDA = CH1"])
        page(self.dec_i2c_map)
        self.dec_spi_map = QComboBox()
        self.dec_spi_map.addItems([tr("Такт = CH1, дані = CH2"), tr("Такт = CH2, дані = CH1")])
        self.dec_spi_edge = QComboBox()
        self.dec_spi_edge.addItems([tr("Біт на зростанні"), tr("Біт на спаді")])
        self.dec_spi_edge.setToolTip(tr("Режими SPI 0 і 3 - на зростанні, 1 і 2 - на спаді"))
        self.dec_spi_order = QComboBox()
        self.dec_spi_order.addItems([tr("Старший біт першим"), tr("Молодший біт першим")])
        page(self.dec_spi_map, self.dec_spi_edge, self.dec_spi_order)
        self.dec_ow_ch = QComboBox()
        self.dec_ow_ch.addItems([tr("Лінія: CH1"), tr("Лінія: CH2")])
        self.dec_ow_ch.setToolTip(tr("1-Wire звичайної швидкості (DS18B20 тощо). Розгортка ≤ 100 мкс/под,\n"
                                  "щоб на найкоротший імпульс (~6 мкс) припадало кілька точок"))
        page(self.dec_ow_ch, T.muted(tr("скидання, присутність, байти; CRC ROM і scratchpad")))
        self.dec_pwm_ch = QComboBox()
        self.dec_pwm_ch.addItems([tr("Сигнал: CH1"), tr("Сигнал: CH2")])
        page(self.dec_pwm_ch, T.muted(tr("частота, шпаруватість, ширина імпульсу; серво - кут")))
        self.dec_thr = QDoubleSpinBox()
        self.dec_thr.setRange(0.0, 50.0)
        self.dec_thr.setSingleStep(0.1)
        self.dec_thr.setDecimals(2)
        self.dec_thr.setSuffix(tr(" В"))
        self.dec_thr.setSpecialValueText(tr("Поріг: авто"))
        self.dec_thr.setToolTip(tr("Поріг логічного рівня. «Авто» - посередині між мінімумом і максимумом сигналу"))
        row.addWidget(self.dec_proto)
        row.addWidget(self.dec_opts, 1)
        row.addWidget(self.dec_thr)
        v.addLayout(row)
        self.dec_summary = QLabel("")
        self.dec_summary.setStyleSheet("font-family:'%s'; font-size:12px;" % T.MONO)
        self.dec_summary.setWordWrap(True)
        v.addWidget(self.dec_summary)
        self.dec_list = QPlainTextEdit()
        self.dec_list.setReadOnly(True)
        self.dec_list.setMaximumHeight(110)
        self.dec_list.setStyleSheet("font-family:'%s'; font-size:12px;" % T.MONO)
        v.addWidget(self.dec_list)
        for w in (self.dec_proto, self.dec_uart_ch, self.dec_fmt, self.dec_i2c_map, self.dec_spi_map,
                  self.dec_spi_edge, self.dec_spi_order, self.dec_ow_ch, self.dec_pwm_ch):
            w.currentIndexChanged.connect(self.on_dec_options)
        self.dec_baud.currentTextChanged.connect(self.on_dec_options)
        self.dec_inv.toggled.connect(self.on_dec_options)
        self.dec_thr.valueChanged.connect(self.on_dec_options)
        self.dec_box.setVisible(False)
        return self.dec_box

    def on_dec_toggled(self, on):
        self.dec_box.setVisible(on)
        self.settings.setValue("scope/dec", on)
        self.run_decoder(self.scope_view.data)

    def dec_widgets(self):
        return {"proto": self.dec_proto, "uart_ch": self.dec_uart_ch, "fmt": self.dec_fmt,
                "i2c_map": self.dec_i2c_map, "spi_map": self.dec_spi_map, "spi_edge": self.dec_spi_edge,
                "spi_order": self.dec_spi_order, "ow_ch": self.dec_ow_ch, "pwm_ch": self.dec_pwm_ch}

    def on_dec_options(self, *_):
        self.dec_opts.setCurrentIndex(self.dec_proto.currentIndex())
        for key, w in self.dec_widgets().items():
            self.settings.setValue("scope/dec_" + key, w.currentIndex())
        self.settings.setValue("scope/dec_baud", self.dec_baud.currentText())
        self.settings.setValue("scope/dec_inv", self.dec_inv.isChecked())
        self.settings.setValue("scope/dec_thr", self.dec_thr.value())
        self.run_decoder(self.scope_view.data)

    def run_decoder(self, d):
        """Розібрати кадр вибраним декодером: підписи на осцилограмі, підсумок і список."""
        sv = self.scope_view
        if not self.dec_box.isVisible():
            if sv.annotations:
                sv.annotations = []
                sv.update()
            return
        anns, rows, summary, color = [], [], "", T.TEXT
        if not d or not d.get("valid"):
            summary, color = tr("Немає кадру осцилографа (потрібен режим Y-T)."), T.MUTED
        else:
            summary, color, anns, rows = self.decode_frame(d)
        sv.annotations = anns
        sv.update()
        self.dec_summary.setText(summary)
        self.dec_summary.setStyleSheet("color:%s; font-family:'%s'; font-size:12px;" % (color, T.MONO))
        text = "\n".join(rows)
        if text != self.dec_list.toPlainText():
            self.dec_list.setPlainText(text)

    def decode_frame(self, d):
        per = d["period_ns"]
        trig = d.get("trig")
        thr = self.dec_thr.value() or None

        def level(i):
            ch = d["channels"][i]
            if not ch["enabled"] or not ch["volts"]:
                return None, tr("CH%d вимкнено") % (i + 1)
            bits, t = BD.digitize(ch["volts"], thr)
            if bits is None:
                return None, tr("CH%d: немає перепадів (розмах замалий)") % (i + 1)
            if len(set(bits)) < 2:
                return None, tr("CH%d: рівень не перетинає поріг %s") % (i + 1, volts_text(t, 3))
            return bits, None

        def t_txt(pos):
            t = (pos - (trig if trig is not None else 0)) * per * 1e-9
            num, unit = T.si(t, tr("с"), 4)
            return "%10s" % ("%s%s %s" % ("+" if t > 0 else "", num, unit))

        proto = self.DEC_PROTOCOLS[self.dec_proto.currentIndex()]
        anns, rows = [], []
        if proto == "UART":
            ch = self.dec_uart_ch.currentIndex()
            bits, err = level(ch)
            if err:
                return err, T.WARN, [], []
            inv = self.dec_inv.isChecked()
            if inv:
                bits = [1 - b for b in bits]            # далі - як звичайний UART зі спокоєм у «1»
            txt = self.dec_baud.currentText().strip()
            auto = not txt.isdigit()
            baud = BD.estimate_baud(bits, per) if auto else int(txt)
            if not baud:
                return tr("UART: не вдалося визначити швидкість - замало перепадів. Вкажіть швидкість."), T.WARN, [], []
            name, nbits, parity, stop = self.UART_FORMATS[self.dec_fmt.currentIndex()]
            r = BD.decode_uart(bits, per, baud, nbits, parity, stop)
            head = tr("UART %d бод%s, %s, CH%d") % (baud, tr(" (авто)") if auto else "", name, ch + 1)
            if r["error"]:
                return "%s: %s" % (head, r["error"]), T.WARN, [], []
            text, errors = "", 0
            for f in r["frames"]:
                c = BD.ascii_char(f["value"])
                text += c if c else "·"
                errors += bool(f["error"])
                anns.append({"start": f["start"], "end": f["end"], "short": "%02X" % f["value"],
                             "text": "%02X '%s'" % (f["value"], c) if c else "0x%02X" % f["value"],
                             "color": T.BAD if f["error"] else T.GOOD})
                rows.append("%s  0x%02X  %3d  %s%s" % (t_txt(f["start"]), f["value"], f["value"],
                                                       ("'%s'" % c) if c else "   ",
                                                       (tr("   помилка: ") + f["error"]) if f["error"] else ""))
            summary = tr("%s · %.1f точки на біт · байтів %d, з помилками %d") % (head, r["spb"], len(r["frames"]), errors)
            if text:
                summary += tr(" · текст: ") + text
            return summary, (T.WARN if errors or r["spb"] < 5 else T.GOOD), anns, rows
        if proto == "1-Wire":
            return self.decode_onewire(level, t_txt, per)
        if proto == tr("ШІМ / серво"):
            return self.decode_pwm(level, t_txt, per)
        swap = (self.dec_i2c_map if proto == "I2C" else self.dec_spi_map).currentIndex() == 1
        a, err_a = level(1 if swap else 0)
        b, err_b = level(0 if swap else 1)
        if err_a or err_b:
            return "%s: %s" % (proto, err_a or err_b), T.WARN, [], []
        if proto == "I2C":
            ev = BD.decode_i2c(a, b)
            nbytes = nack = 0
            for e in ev:
                if e["kind"] in ("start", "stop"):
                    s_or_p = "S" if e["kind"] == "start" else "P"
                    anns.append({"start": e["pos"], "end": None, "text": s_or_p,
                                 "color": T.GOOD if s_or_p == "S" else T.BAD})
                    rows.append("%s  %s" % (t_txt(e["pos"]), "START" if s_or_p == "S" else "STOP"))
                    continue
                ack = "ACK" if e["ack"] else "NACK"
                nack += not e["ack"]
                if e["kind"] == "addr":
                    rw = "R" if e["read"] else "W"
                    anns.append({"start": e["start"], "end": e["end"], "text": "@%02X %s %s" % (e["addr"], rw, ack[0]),
                                 "short": "@%02X" % e["addr"], "color": T.ACCENT})
                    rows.append(tr("%s  адреса 0x%02X %s  %s") % (t_txt(e["start"]), e["addr"],
                                                             tr("читання") if e["read"] else tr("запис"), ack))
                else:
                    nbytes += 1
                    anns.append({"start": e["start"], "end": e["end"], "text": "%02X %s" % (e["value"], ack[0]),
                                 "short": "%02X" % e["value"], "color": T.GOOD if e["ack"] else T.WARN})
                    rows.append("%s  0x%02X  %3d  %s" % (t_txt(e["start"]), e["value"], e["value"], ack))
            if not ev:
                return tr("I2C: START не знайдено в буфері (передача почалась раніше або лінії переплутано)"), \
                    T.WARN, [], []
            return tr("I2C · подій %d · байтів даних %d · NACK %d") % (len(ev), nbytes, nack), T.GOOD, anns, rows
        rising = self.dec_spi_edge.currentIndex() == 0
        msb = self.dec_spi_order.currentIndex() == 0
        r = BD.decode_spi(a, b, rising=rising, msb_first=msb)
        for w in r["words"]:
            anns.append({"start": w["start"], "end": w["end"], "text": "%02X" % w["value"], "short": "%02X" % w["value"],
                         "color": T.GOOD})
            c = BD.ascii_char(w["value"])
            rows.append("%s  0x%02X  %3d  %s" % (t_txt(w["start"]), w["value"], w["value"], ("'%s'" % c) if c else ""))
        summary = tr("SPI · слів %d") % len(r["words"])
        if r["dropped"]:
            summary += tr(" · відкинуто неповних бітів %d (слово обрізане краєм буфера або паузою)") % r["dropped"]
        return summary, (T.GOOD if r["words"] else T.WARN), anns, rows

    def decode_onewire(self, level, t_txt, per):
        ch = self.dec_ow_ch.currentIndex()
        bits, err = level(ch)
        if err:
            return err, T.WARN, [], []
        r = BD.decode_onewire(bits, per)
        if r["error"]:
            return "1-Wire: " + r["error"], T.WARN, [], []
        anns, rows = [], []
        for e in r["events"]:
            if e["kind"] == "byte":
                tag = "%02X" % e["value"]
                anns.append({"start": e["start"], "end": e["end"], "short": tag,
                             "text": tag + (" " + e["name"] if e["name"] else ""), "color": T.GOOD})
                rows.append("%s  0x%02X  %3d  %s" % (t_txt(e["start"]), e["value"], e["value"], e["name"] or ""))
            else:
                reset = e["kind"] == "reset"
                anns.append({"start": e["start"], "end": e["end"], "short": "R" if reset else "P",
                             "text": tr("СКИДАННЯ") if reset else tr("ПРИСУТН."), "color": T.ACCENT if reset else T.MODE["gen"]})
                rows.append("%s  %s" % (t_txt(e["start"]), tr("СКИДАННЯ") if reset else tr("присутність пристрою")))
        rows += r["crc"]
        nbytes = sum(1 for e in r["events"] if e["kind"] == "byte")
        summary = tr("1-Wire, CH%d · скидань %d · байтів %d") % (ch + 1, len(r["transactions"]), nbytes)
        if r["dropped"]:
            summary += tr(" · неповних бітів %d") % r["dropped"]
        if r["crc"]:
            summary += " · " + "; ".join(r["crc"])
        bad = r["dropped"] or any(tr("ПОМИЛКА") in c for c in r["crc"])
        return summary, (T.WARN if bad else T.GOOD), anns, rows

    def decode_pwm(self, level, t_txt, per):
        ch = self.dec_pwm_ch.currentIndex()
        bits, err = level(ch)
        if err:
            return err, T.WARN, [], []
        r = BD.decode_pwm(bits, per)
        if r["error"]:
            return tr("ШІМ: ") + r["error"], T.WARN, [], []
        si = lambda v, u: " ".join(T.si(v, u, 4))           # noqa: E731
        anns, rows = [], []
        for pz in r["pulses"]:
            w = si(pz["high_s"], tr("с"))
            anns.append({"start": pz["start"], "end": pz["start"] + pz["high_s"] / (per * 1e-9), "short": w,
                         "text": "%s · %.1f %%" % (w, 100 * pz["high_s"] / pz["period_s"]), "color": T.GOOD})
            rows.append(tr("%s  імпульс %s   період %s   %.2f %%") % (t_txt(pz["start"]), w, si(pz["period_s"], tr("с")),
                                                               100 * pz["high_s"] / pz["period_s"]))
        f, dt, hi = r["freq"], r["duty"], r["high"]
        summary = (tr("ШІМ, CH%d · періодів %d · частота %s (%s ... %s) · шпаруватість %.2f %% (%.2f ... %.2f) · "
                   "імпульс %s") % (ch + 1, len(r["pulses"]), si(f[0], tr("Гц")), si(f[1], tr("Гц")), si(f[2], tr("Гц")),
                                   dt[0], dt[1], dt[2], si(hi[0], tr("с"))))
        if r["servo"]:
            summary += tr(" · серво: ≈ %.0f° (1,0 мс = 0°, 2,0 мс = 180°; межі залежать від серво)") % r["servo"]["angle"]
        return summary, T.GOOD, anns, rows

    def on_cursor_mode(self, idx):
        self.scope_view.set_cursor_mode(min(idx, 2), max(idx - 2, 0))
        self.settings.setValue("scope/cursors", idx)

    def on_fft_toggled(self, on):
        self.fft_box.setVisible(on)
        if on:
            self.spectrum_view.reset()
            self.spectrum_view.set_data(self.scope_view.data)
        self.settings.setValue("scope/fft", on)

    def on_fft_options(self, *_):
        sv = self.spectrum_view
        name = self.fft_window.currentData()
        if name != sv.window_name:
            sv.set_window(name)
        mode = SM.MODES[max(0, self.fft_mode.currentIndex())]
        if mode != sv.acc[0].mode:
            sv.set_mode(mode)
        sv.log_f = self.fft_scale.currentIndex() == 1
        sv.update()
        for key, w in (("window", self.fft_window), ("mode", self.fft_mode), ("scale", self.fft_scale)):
            self.settings.setValue("scope/fft_" + key, w.currentIndex())

    def restore_scope_view(self):
        """Курсори й спектр - як були минулого разу."""
        def num(key, limit):
            try:
                v = int(self.settings.value(key, 0))
            except (TypeError, ValueError):
                v = 0
            return v if 0 <= v < limit else 0
        self.fft_window.setCurrentIndex(num("scope/fft_window", self.fft_window.count()))
        self.fft_mode.setCurrentIndex(num("scope/fft_mode", self.fft_mode.count()))
        self.fft_scale.setCurrentIndex(num("scope/fft_scale", self.fft_scale.count()))
        self.on_fft_options()
        self.cursor_box.setCurrentIndex(num("scope/cursors", self.cursor_box.count()))
        self.fft_btn.setChecked(str(self.settings.value("scope/fft", "false")).lower() == "true")
        saved = {key: num("scope/dec_" + key, w.count()) for key, w in self.dec_widgets().items()}
        baud = str(self.settings.value("scope/dec_baud", tr("Авто")))
        inv = str(self.settings.value("scope/dec_inv", "false")).lower() == "true"
        try:
            thr = float(self.settings.value("scope/dec_thr", 0.0))
        except (TypeError, ValueError):
            thr = 0.0
        for key, w in self.dec_widgets().items():
            w.setCurrentIndex(saved[key])
        self.dec_baud.setCurrentText(baud if baud == tr("Авто") or baud.isdigit() else tr("Авто"))
        self.dec_inv.setChecked(inv)
        self.dec_thr.setValue(thr)
        self.on_dec_options()
        self.dec_btn.setChecked(str(self.settings.value("scope/dec", "false")).lower() == "true")
        self.more_btn.setChecked(str(self.settings.value("scope/more", "false")).lower() == "true")
        self.tol_low.blockSignals(True)
        self.tol_high.blockSignals(True)
        try:
            self.tol_low.setValue(float(self.settings.value("dmm/tol_low", 4.75)))
            self.tol_high.setValue(float(self.settings.value("dmm/tol_high", 5.25)))
        except (TypeError, ValueError):
            pass
        self.tol_low.blockSignals(False)
        self.tol_high.blockSignals(False)
        self.tol.low, self.tol.high = sorted((self.tol_low.value(), self.tol_high.value()))
        self.tol_beep.setChecked(str(self.settings.value("dmm/tol_beep", "false")).lower() == "true")
        self.tol_beep.toggled.connect(lambda on: self.settings.setValue("dmm/tol_beep", on))
        self.math_box.setCurrentIndex(num("scope/math", self.math_box.count()))
        self.ref_restore()

    MORE_MEAS = (("period", tr("Період")), ("duty", tr("Шпаруватість")), ("rise", tr("Наростання")), ("fall", tr("Спад")),
                 ("over", tr("Викид")), ("acrms", "RMS ~"))
    MATH_MODES = (tr("Математика: вимк"), "M = CH1 + CH2", "M = CH1 − CH2", "M = CH1 × CH2", "XY: CH1 → X, CH2 → Y")

    def on_more_toggled(self, on):
        for w, _t in self.meas_more:
            w.setVisible(on)
        self.settings.setValue("scope/more", on)

    def on_math_mode(self, idx):
        self.scope_view.set_math(idx)
        self.settings.setValue("scope/math", idx)

    def show_more_meas(self, i, d):
        """Другий рядок плиток каналу: вимірювання з усього буфера (scope_math.pulse)."""
        _w, t = self.meas_more[i]
        m = self.scope_view.meas[i]
        p = m.get("pulse") if m else None

        def put(key, value, unit, lim=False):
            if value is None:
                t[key].set("---")
            else:
                num, u = T.si(value, unit, 3)
                t[key].set(("< " if lim else "") + num, u)

        put("period", p and p["period_ns"] and p["period_ns"] * 1e-9, tr("с"))
        if p and p["duty"] is not None:
            t["duty"].set("%.1f" % p["duty"], "%")
        else:
            t["duty"].set("---")
        put("rise", p and p["rise_ns"] and p["rise_ns"] * 1e-9, tr("с"), bool(p and p["rise_lim"]))
        put("fall", p and p["fall_ns"] and p["fall_ns"] * 1e-9, tr("с"), bool(p and p["fall_lim"]))
        if p and p["overshoot"] is not None:
            t["over"].set("%.1f" % p["overshoot"], "%")
        else:
            t["over"].set("---")
        put("acrms", p and p["ac_rms"], tr("В"))
        tip = ""
        if p and p["width_pos_ns"] is not None:
            tip = tr("Ширина +: %s   Ширина −: %s") % (" ".join(T.si(p["width_pos_ns"] * 1e-9, tr("с"), 3)),
                                                 " ".join(T.si(p["width_neg_ns"] * 1e-9, tr("с"), 3)))
        t["duty"].setToolTip(tip)
        lim_tip = tr("«<» - фронт коротший за 2 відліки: швидший, ніж видно на цій розгортці")
        t["rise"].setToolTip(lim_tip)
        t["fall"].setToolTip(lim_tip)
        if p and p["preshoot"] is not None:
            t["over"].setToolTip(tr("Викид угору від рівня «верх»; вниз від «низу»: %.1f %%") % p["preshoot"])

    def build_export_panel(self):
        f, v = T.panel(tr("Експорт захоплення"), T.MODE["scope"])
        csv_btn = QPushButton("CSV")
        csv_btn.setToolTip(tr("Зберегти точки обох каналів у CSV (Excel, LibreOffice, Python)"))
        csv_btn.clicked.connect(lambda: self.export_capture("csv"))
        png_btn = QPushButton("PNG")
        png_btn.setToolTip(tr("Зберегти картинку осцилограми"))
        png_btn.clicked.connect(self.export_png)
        sr_btn = QPushButton("PulseView")
        sr_btn.setToolTip(tr("Зберегти сесію для PulseView / sigrok (декодери UART, I2C, SPI...)"))
        sr_btn.clicked.connect(lambda: self.export_capture("sr"))
        folder = T.folder_button(lambda: self.settings.value("last_dir", os.path.expanduser("~")), "")
        folder.setToolTip(tr("Відкрити теку, куди зберігалось востаннє"))
        v.addLayout(hbox(csv_btn, png_btn, sr_btn, folder))
        f.setToolTip(tr("Зберігаються всі 2048 точок буфера (прошивка u10+)"))
        return f

    def build_recipe_panel(self):
        pick = QPushButton(tr("Обрати рецепт…"))
        pick.clicked.connect(lambda: self.tabs.setCurrentWidget(self.recipes_tab))
        f, v = T.panel(tr("Рецепт виміру"), T.MODE["recipes"], pick)
        self.active_lbl = QLabel(tr("Не вибрано - налаштування вручну."))
        self.active_lbl.setWordWrap(True)
        self.verdict_badge = T.Badge()
        self.verdict_badge.hide()
        row = hbox(self.active_lbl, self.verdict_badge, stretch_at=0)
        row.setAlignment(self.verdict_badge, Qt.AlignmentFlag.AlignTop)
        v.addLayout(row)
        self.verdict_lbl = QLabel("")
        self.verdict_lbl.setWordWrap(True)
        self.verdict_lbl.setStyleSheet("font-family:'%s'; font-size:11px;" % T.MONO)
        self.verdict_lbl.hide()
        v.addWidget(self.verdict_lbl)
        return f

    def build_trigger_panel(self):
        f, v = T.panel(tr("Розгортка і тригер"), T.MODE["scope"])
        g = QGridLayout()
        g.setHorizontalSpacing(10)
        g.setVerticalSpacing(3)
        self.w_tb = QComboBox()
        self.w_tb.addItems([tr("%s/под") % tb_text(x) for x in link.TIMEBASES])
        self.w_tb.setMaxVisibleItems(26)
        self.w_tmode = T.Segmented([tr("АВТО"), tr("НОРМ"), tr("ОДН.")])
        self.w_tmode.setToolTip(tr("Режим тригера: AUTO / NORMAL / SINGLE"))
        self.w_tsrc = T.Segmented(["CH1", "CH2"], colors=T.CH)
        self.w_tedge = T.Segmented([tr("↗ зрост."), tr("↘ спад")])
        g.addWidget(T.field_label(tr("Час/под:")), 0, 0)
        g.addWidget(T.field_label(tr("Режим тригера:")), 0, 1)
        g.addWidget(self.w_tb, 1, 0)
        g.addWidget(self.w_tmode, 1, 1)
        g.addWidget(T.field_label(tr("Джерело:")), 2, 0)
        g.addWidget(T.field_label(tr("Фронт:")), 2, 1)
        g.addWidget(self.w_tsrc, 3, 0)
        g.addWidget(self.w_tedge, 3, 1)
        g.setColumnStretch(0, 1)
        g.setColumnStretch(1, 1)
        v.addLayout(g)
        self.w_tlevel = QSlider(Qt.Orientation.Horizontal)
        self.w_tlevel.setRange(12, 243)
        self.w_tlevel_val = QLabel()
        self.w_tlevel_val.setObjectName("Value")
        self.w_hpos = QSlider(Qt.Orientation.Horizontal)
        self.w_hpos.setRange(-120, 120)
        self.w_hpos_val = QLabel()
        self.w_hpos_val.setObjectName("Value")
        self.w_hpos.setToolTip(tr("Горизонтальний зсув у точках екрана приладу"))
        for name, val, sl in ((tr("Рівень тригера:"), self.w_tlevel_val, self.w_tlevel),
                              (tr("Зсув X:"), self.w_hpos_val, self.w_hpos)):
            v.addLayout(hbox(T.field_label(name), None, val))
            v.addWidget(sl)
        return f

    def build_channel_panels(self):
        self.ch_w = []
        self.pos_vals = []
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(6)
        self.ch_layout = h
        for i in range(2):
            en = QPushButton(tr("УВІМК"))
            en.setCheckable(True)
            en.setStyleSheet("QPushButton { padding:1px 6px; font-family:'%s'; font-size:10px; color:%s; }"
                             "QPushButton:checked { color:%s; border-color:%s; background:%s; font-weight:bold; }"
                             % (T.MONO, T.MUTED, T.CH[i], T.CH[i], T.CH_DIM[i]))
            en.toggled.connect(lambda on, b=en: b.setText(tr("УВІМК") if on else tr("ВИМК")))
            en.setChecked(True)
            f, v = T.panel(tr("Канал %d") % (i + 1), T.CH[i], en)
            v.setSpacing(3)
            probe = T.Segmented(["1X", "10X"], color=T.CH[i])
            dc = T.Segmented(["DC", "AC"], color=T.CH[i])
            vd = QComboBox()
            vd.setStyleSheet("QComboBox { color:%s; }" % T.CH[i])
            pos = QSlider(Qt.Orientation.Horizontal)
            pos.setRange(-200, 200)
            pv = QLabel()
            pv.setObjectName("Value")
            pv.setStyleSheet("color:%s;" % T.CH[i])
            v.addLayout(hbox(T.field_label(tr("Щуп:")), None, probe))
            v.addLayout(hbox(T.field_label(tr("Зв'язок:")), None, dc))
            v.addWidget(T.field_label(tr("Чутливість:")))
            v.addWidget(vd)
            v.addLayout(hbox(T.field_label(tr("Положення Y:")), None, pv))
            v.addWidget(pos)
            self.ch_w.append((en, probe, vd, dc, pos))
            self.pos_vals.append(pv)
            h.addWidget(f)
        return w

    def apply_compact(self, compact):
        if compact == self.compact:
            return
        self.compact = compact
        if compact:
            self.side_set.insertWidget(0, self.trig_panel)
            self.side_set.insertWidget(1, self.export_panel)
            self.side_ch.insertWidget(0, self.ch_panels)
            self.side_rec.insertWidget(0, self.recipe_panel)
            self.ch_layout.setDirection(QVBoxLayout.Direction.TopToBottom)
            self.side_stack.setCurrentIndex(1)
            self.side_stack.setFixedWidth(300)
        else:
            for i, w in enumerate((self.recipe_panel, self.trig_panel, self.ch_panels, self.export_panel)):
                self.side_full.insertWidget(i, w)
            self.ch_layout.setDirection(QVBoxLayout.Direction.LeftToRight)
            self.side_stack.setCurrentIndex(0)
            self.side_stack.setFixedWidth(340)
        for tiles in self.meas_tiles:
            tiles["min"].setVisible(not compact)
            tiles["max"].setVisible(not compact)
            for t in tiles.values():
                t.set_big(15 if compact else 18)
            tiles["vpp"].label.setText("Vpp" if compact else tiles["vpp"].full_label)
        for head, _state in self.meas_heads:
            head.setVisible(not compact)
        self.dec_list.setMaximumHeight(64 if compact else 110)   # у вузькому вікні осцилограмі - більше місця
        self.read_btn.setText(tr("Зчитати") if compact else tr("Зчитати з приладу"))
        self.show_all.setText(tr("Весь буфер") if compact else tr("Весь буфер (2048)"))
        self.buf_lbl.setVisible(not compact)
        for w in (self.status_line.frame, self.status_line.errors):
            w.setVisible(not compact)
        self.dmm_reading_size(compact)
        self.tabs.setTabText(1, tr("Рецепти") if compact else tr("Рецепти вимірювань"))
        self.tabs.setTabText(4, tr("Екран") if compact else tr("Екран і кнопки"))
        self.tab_bar.setStyleSheet("QTabBar::tab { padding:7px 12px 7px 10px; font-size:13px; }" if compact else "")
        for b in self.dmm_btns:
            b.setText(b.labels[1] if compact else b.labels[0])
            b.setMinimumHeight(34 if compact else 52)
        if compact:                                  # діагностика - під клавіатуру, щоб дзеркало не тіснити
            self.screen_right.insertWidget(3, self.diag_panel)
        else:
            self.screen_left.addWidget(self.diag_panel)
        cols = 6 if compact else 3
        short = [tr("Ядро"), "delay", tr("Цикл"), tr("Макс."), tr("Прох."), "USB"]
        for k, t in enumerate(self.diag_tiles.values()):
            self.diag_grid.addWidget(t, k // cols, k % cols)
            t.set_big(12 if compact else 15)
            t.label.setText(short[k] if compact else t.full_label)
            t.unit.setVisible(not compact)
        self.diag_lbl.setVisible(not compact)
        self.keypad_grid.setVerticalSpacing(6 if compact else 14)
        self.keypad_grid.setContentsMargins(16, 10 if compact else 18, 16, 10 if compact else 18)
        self.keys_legend.setVisible(not compact)
        self.g_preview_panel.setVisible(not compact)
        for w in (self.dmm_stats_note, self.rec_note):
            w.setVisible(not compact)

    def on_show_all(self, on):
        self.scope_view.show_all = on
        self.scope_view.update()

    def notify(self, text, seconds=6, saved=None):
        """Повідомлення в рядку стану на кілька секунд; saved - шлях збереженого файлу (кнопка «тека»)."""
        self.status_hold_until = time.monotonic() + seconds
        self.status_line.showMessage(text, seconds * 1000)
        if saved:
            self.last_saved = saved
            self.saved_btn.setEnabled(True)

    def save_path(self, title, name, filt):
        folder = self.settings.value("last_dir", os.path.expanduser("~"))
        path, _ = QFileDialog.getSaveFileName(self, title, os.path.join(folder, name), filt)
        if path:
            self.settings.setValue("last_dir", os.path.dirname(path))
        return path

    def export_capture(self, kind):
        d = self.scope_view.data
        if not d or not d.get("valid"):
            QMessageBox.information(self, tr("Експорт"), tr("Немає захопленого кадру. Прилад має бути в режимі "
                                    "осцилографа (Y-T)."))
            return
        stamp = time.strftime("%Y%m%d-%H%M%S")
        if kind == "csv":
            path = self.save_path(tr("Зберегти CSV"), "openscope-%s.csv" % stamp, "CSV (*.csv)")
        else:
            path = self.save_path(tr("Зберегти для PulseView"), "openscope-%s.sr" % stamp, tr("Сесія sigrok (*.sr)"))
        if not path:
            return
        try:
            if kind == "csv":
                link.save_csv(path, d, *self.csv_extras())
            else:
                link.save_sigrok(path, d)
        except OSError as e:
            QMessageBox.warning(self, tr("Помилка"), str(e))
            return
        note = "" if d.get("full") else tr(" (стара прошивка: лише видимі 300 точок)")
        self.notify(tr("Збережено %d точок: %s%s") % (d["count"], path, note), saved=path)

    def csv_extras(self):
        """Додаткове до CSV: стовпець траси M і рядки-коментарі з вимірюваннями (усі - з усього буфера)."""
        sv = self.scope_view
        cols = [("M_" + sv.math["name"].replace("−", "-").replace("×", "*") + "_" +
                 ("V2" if sv.math["unit"] == tr("В²") else "V"), sv.math["volts"])] if sv.math else []
        notes = []
        for i, m in enumerate(sv.meas):
            if not m:
                continue
            parts = ["%s=%.6g" % (k, m[k]) for k in ("vpp", "mean", "rms", "min", "max", "freq") if m.get(k) is not None]
            parts += ["%s=%.6g" % (k + ("_s" if k in ("period", "width_pos", "width_neg", "rise", "fall") else
                                        "_pct" if k in ("duty", "overshoot") else "_V"), m[k])
                      for k, _s, _m in PULSE_KEYS if m.get(k) is not None]
            notes.append("%s measurements: %s" % ("M" if i == 2 else "CH%d" % (i + 1), ", ".join(parts)))
        return cols, notes

    def export_png(self):
        path = self.save_path(tr("Зберегти знімок осцилограми"), "openscope-%s.png" % time.strftime("%Y%m%d-%H%M%S"),
                              "PNG (*.png)")
        if path:
            if self.scope_view.grab().save(path):
                self.notify(tr("Збережено знімок: ") + path, saved=path)
            else:
                QMessageBox.warning(self, tr("Помилка"), tr("Не вдалося записати ") + path)

    def fill_vdiv_items(self):
        for en, probe, vd, dc, pos in self.ch_w:
            cur = vd.currentIndex()
            x10 = probe.currentIndex() == 1
            vd.blockSignals(True)
            vd.clear()
            vd.addItems([tr("%s/под") % vdiv_label(i, x10) for i in range(len(link.VDIV_BASE_MV))])
            vd.setCurrentIndex(max(cur, 0))
            vd.blockSignals(False)

    def read_widgets(self):
        v = [self.w_tb.currentIndex(), self.w_tmode.currentIndex(), self.w_tsrc.currentIndex() + 1,
             self.w_tedge.currentIndex(), self.w_tlevel.value(), self.w_hpos.value()]
        for en, probe, vd, dc, pos in self.ch_w:
            v += [int(en.isChecked()), probe.currentIndex(), vd.currentIndex(),
                  1 if dc.currentIndex() == 0 else 0, pos.value()]
        return v

    def write_widgets(self, v):
        widgets = [self.w_tb, self.w_tmode, self.w_tsrc, self.w_tedge, self.w_tlevel, self.w_hpos]
        for en, probe, vd, dc, pos in self.ch_w:
            widgets += [en, probe, vd, dc, pos]
        for w in widgets:
            w.blockSignals(True)
        self.w_tb.setCurrentIndex(v[0])
        self.w_tmode.setCurrentIndex(v[1])
        self.w_tsrc.setCurrentIndex(v[2] - 1)
        self.w_tedge.setCurrentIndex(v[3])
        self.w_tlevel.setValue(v[4])
        self.w_hpos.setValue(v[5])
        for i, (en, probe, vd, dc, pos) in enumerate(self.ch_w):
            b = 6 + i * 5
            en.setChecked(bool(v[b]))
            en.setText(tr("УВІМК") if v[b] else tr("ВИМК"))
            probe.setCurrentIndex(v[b + 1])
            vd.setCurrentIndex(v[b + 2])
            dc.setCurrentIndex(0 if v[b + 3] else 1)
            pos.setValue(v[b + 4])
        for w in widgets:
            w.blockSignals(False)
        self.fill_vdiv_items()
        for i, (en, probe, vd, dc, pos) in enumerate(self.ch_w):
            vd.blockSignals(True)
            vd.setCurrentIndex(v[8 + i * 5])
            vd.blockSignals(False)
        self.update_value_labels()

    def update_value_labels(self):
        v = self.read_widgets()
        src = v[2] - 1
        lvl = (v[4] - 128) * vdiv_mv(v[8 + src * 5], v[7 + src * 5]) / link.COUNTS_PER_DIV / 1000.0
        self.w_tlevel_val.setText(volts_text(lvl, 3))
        self.w_tlevel_val.setStyleSheet("color:%s;" % T.CH[src])
        self.w_hpos_val.setText("%+d" % v[5])
        for i, pv in enumerate(self.pos_vals):
            pv.setText(tr("%+.1f под") % (v[10 + i * 5] / recipes.PX_PER_DIV))

    update_level_label = update_value_labels

    def user_edit(self, *_):
        if self.active_checks:
            self.active_checks = []
            self.active_lbl.setText(tr("Налаштування змінено вручну - рецепт не активний."))
            self.verdict_badge.hide()
            self.verdict_lbl.hide()
        self.last_edit = time.monotonic()
        self.update_value_labels()
        self.send_timer.start(250)             # send once the user stops fiddling

    def send_cfg(self):
        if self.worker:
            vals = self.read_widgets()
            self.worker.submit(lambda dev, x=vals: (dev.set_scope_cfg(x),))

    def read_cfg(self):
        if self.worker:
            self.last_edit = 0.0
            w = self.worker
            w.submit(lambda dev: w.cfg.emit(dev.scope_cfg()))

    def on_cfg(self, cfg):
        self.cfg_cache = cfg
        self.scope_view.set_cfg(cfg)
        running = cfg.get("running", True)
        self.run_btn.setProperty("stopped", not running)
        self.run_btn.setText(tr("■ Стоп") if running else tr("▶ Старт"))
        self.run_btn.style().unpolish(self.run_btn)
        self.run_btn.style().polish(self.run_btn)
        if time.monotonic() - self.last_edit > 2.0 and not self.send_timer.isActive():
            self.write_widgets(cfg["v"])

    def on_scope(self, d):
        self.scope_view.set_data(d)
        if self.fft_box.isVisible():
            self.spectrum_view.set_data(d)
        if self.dec_box.isVisible():
            self.run_decoder(d)
        cfg = self.cfg_cache["v"] if self.cfg_cache else None
        for i in range(2):
            m = self.scope_view.meas[i]
            tiles = self.meas_tiles[i]
            head, state = self.meas_heads[i]
            on = bool(d and d.get("valid") and d["channels"][i]["enabled"])
            if cfg:
                b = 6 + i * 5
                head.setText(tr("(%s/под, %s)") % (vdiv_label(cfg[b + 2], cfg[b + 1]), "DC" if cfg[b + 3] else "AC"))
            state.setText(tr("● АКТИВНИЙ") if on else tr("○ ВИМК"))
            state.setStyleSheet("color:%s; font-family:'%s'; font-size:10px; font-weight:bold;"
                                % (T.GOOD if on else T.FAINT, T.MONO))
            for key in ("vpp", "mean", "min", "max"):
                if m:
                    tiles[key].set(*T.si(m[key], tr("В"), 4))
                else:
                    tiles[key].set("---")
            if m and m["freq"] > 0:
                tiles["freq"].set(*T.si(m["freq"], tr("Гц"), 4))
            else:
                tiles["freq"].set("---")
            if self.more_btn.isChecked():
                self.show_more_meas(i, d)
        if d and d.get("upstream"):
            for i in range(2):
                self.meas_heads[i][0].setText(tr("(%s/под)") % d["channels"][i].get("vdiv_label", ""))
            self.buf_lbl.setText(tr("upstream: %d видимих точок, розгортка %s/под, %s") % (
                d["count"], d.get("timebase") or "?", tr("іде") if d.get("running") else tr("стоп")))
        elif d and d.get("valid"):
            sr = self.scope_view.sample_rate()
            num, unit = T.si(sr, tr("Виб/с"), 3) if sr else ("-", "")
            self.buf_lbl.setText(tr("Буфер: %d точок   АЦП: %s %s") % (d["count"], num, unit))
        self.update_verdict()

    # ----------------------------------------------------------- recipes tab
    CAT_COLORS = {"Загальні": T.MODE["scope"], "Живлення": T.CH[0], "DC-DC: бак / буст": T.MODE["recipes"],
                  "Цифрова логіка": T.CH[1], "Аудіо": T.MODE["gen"], "Автомобільна мережа 12 В": T.WARN,
                  "Повільні сигнали": T.MODE["dmm"], "Мої": T.TEXT}

    def build_recipes_tab(self):
        tab = QWidget()
        h = QHBoxLayout(tab)
        h.setContentsMargins(8, 8, 8, 8)
        h.setSpacing(8)
        lf, lv = T.panel(tr("Каталог рецептів"), T.MODE["recipes"])
        self.recipe_tree = QTreeWidget()
        self.recipe_tree.setHeaderHidden(True)
        self.recipe_tree.setIndentation(14)
        self.recipe_tree.currentItemChanged.connect(self.on_recipe_selected)
        lv.addWidget(self.recipe_tree, 1)
        lv.addWidget(T.muted(tr("★ - власні рецепти, файли в теці presets/."), True))
        lv.addWidget(T.folder_button(recipes.PRESET_DIR, tr("Тека рецептів")))
        lf.setMinimumWidth(260)
        lf.setMaximumWidth(380)
        h.addWidget(lf, 1)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.setContentsMargins(0, 0, 4, 0)
        # заголовок і опис
        hf, hv = T.panel()
        self.r_cat = QLabel("")
        self.r_cat.setStyleSheet("font-family:'%s'; font-size:11px; font-weight:bold;" % T.MONO)
        self.r_title = QLabel(tr("Оберіть рецепт ліворуч"))
        self.r_title.setFont(T.sans(20, True))
        self.r_title.setStyleSheet("color:%s;" % T.TEXT_BRIGHT)
        self.r_title.setWordWrap(True)
        self.r_desc = QLabel("")
        self.r_desc.setWordWrap(True)
        for w in (self.r_cat, self.r_title, self.r_desc):
            hv.addWidget(w)
        right.addWidget(hf)
        # що куди підключити
        self.r_connect_box = QFrame()
        self.r_connect_box.setObjectName("Callout")
        self.r_connect_box.setStyleSheet("QFrame#Callout { border-left-color:%s; }" % T.CH[0])
        cv = QVBoxLayout(self.r_connect_box)
        cv.setContentsMargins(12, 8, 10, 8)
        ct = QLabel(tr("ЩО КУДИ ПІДКЛЮЧИТИ"))
        ct.setObjectName("PanelTitle")
        ct.setStyleSheet("color:%s;" % T.CH[0])
        self.r_connect = QLabel("")
        self.r_connect.setWordWrap(True)
        cv.addWidget(ct)
        cv.addWidget(self.r_connect)
        right.addWidget(self.r_connect_box)
        # параметри + налаштування приладу поруч
        mid = QHBoxLayout()
        mid.setSpacing(8)
        self.r_params_box, pv = T.panel(tr("Параметри"), T.MODE["recipes"])
        self.r_form = QFormLayout()
        self.r_form.setHorizontalSpacing(12)
        self.r_form.setVerticalSpacing(6)
        self.r_form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        pv.addLayout(self.r_form)
        pv.addStretch(1)
        mid.addWidget(self.r_params_box, 1)
        sf, sv = T.panel(tr("Налаштування приладу"), T.MODE["scope"])
        self.r_summary = QGridLayout()
        self.r_summary.setSpacing(4)
        sv.addLayout(self.r_summary)
        sv.addStretch(1)
        mid.addWidget(sf, 1)
        right.addLayout(mid)
        # поради і перевірки
        self.r_tips_box, tv = T.panel(tr("Поради"), T.WARN)
        self.r_tips = QLabel("")
        self.r_tips.setWordWrap(True)
        self.r_tips.setStyleSheet("color:%s;" % T.WARN)
        tv.addWidget(self.r_tips)
        right.addWidget(self.r_tips_box)
        self.r_checks_box, kv = T.panel(tr("Що перевіряється"), T.GOOD)
        self.r_checks = QLabel("")
        self.r_checks.setWordWrap(True)
        self.r_checks.setStyleSheet("font-family:'%s'; font-size:11px;" % T.MONO)
        kv.addWidget(self.r_checks)
        right.addWidget(self.r_checks_box)
        right.addStretch(1)
        # кнопки
        self.r_apply = QPushButton(tr("▶  Застосувати до приладу"))
        self.r_apply.setObjectName("Primary")
        self.r_apply.clicked.connect(self.recipe_apply)
        save = QPushButton(tr("Зберегти поточні як мій…"))
        save.clicked.connect(self.recipe_save)
        self.r_delete = QPushButton(tr("Видалити мій"))
        self.r_delete.setObjectName("Danger")
        self.r_delete.clicked.connect(self.recipe_delete)
        right.addLayout(hbox(self.r_apply, save, None, self.r_delete))

        rw = QWidget()
        rw.setLayout(right)
        scroll = QScrollArea()
        scroll.setWidget(rw)
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        h.addWidget(scroll, 3)
        self.r_param_widgets = {}
        self.r_current = None
        for w in (self.r_connect_box, self.r_params_box, self.r_tips_box, self.r_checks_box):
            w.hide()
        self.r_apply.setEnabled(False)
        self.r_delete.setEnabled(False)
        return tab

    def reload_recipes(self, select_name=None):
        try:
            lib = recipes.load_library()
        except (OSError, ValueError, KeyError) as e:
            lib = []
            QMessageBox.warning(self, tr("Рецепти"), tr("Не вдалося прочитати бібліотеку рецептів: %s") % e)
        self.recipe_tree.clear()
        cats = {}
        select_item = None
        for r in lib + recipes.load_user():
            cat = r.get("category", "Інше")
            if cat not in cats:
                cats[cat] = QTreeWidgetItem([tr(cat)])
                cats[cat].setFlags(Qt.ItemFlag.ItemIsEnabled)
                cats[cat].setIcon(0, T.dot_icon(self.CAT_COLORS.get(cat, T.MUTED), 10))
                cats[cat].setFont(0, T.sans(12, True))
                self.recipe_tree.addTopLevelItem(cats[cat])
            it = QTreeWidgetItem([("★ " if "_file" in r else "") + r["name"]])
            it.setData(0, Qt.ItemDataRole.UserRole, r)
            cats[cat].addChild(it)
            if select_name and r["name"] == select_name:
                select_item = it
        for cat, it in cats.items():
            it.setText(0, "%s  (%d)" % (tr(cat), it.childCount()))
        self.recipe_tree.expandAll()
        if select_item:
            self.recipe_tree.setCurrentItem(select_item)

    def on_recipe_selected(self, item, _prev=None):
        r = item.data(0, Qt.ItemDataRole.UserRole) if item else None
        self.r_current = r
        while self.r_form.rowCount():
            self.r_form.removeRow(0)
        self.r_param_widgets = {}
        if not r:
            return
        cat = r.get("category", "")
        self.r_cat.setText(tr(cat).upper())
        self.r_cat.setStyleSheet("font-family:'%s'; font-size:11px; font-weight:bold; color:%s;"
                                 % (T.MONO, self.CAT_COLORS.get(cat, T.MUTED)))
        self.r_title.setText(r["name"])
        self.r_desc.setText(r.get("description", ""))
        self.r_connect.setText(r.get("connect", "-"))
        self.r_connect_box.setVisible(bool(r.get("connect")))
        self.r_delete.setEnabled("_file" in r)
        params = r.get("params", [])
        self.r_params_box.setVisible(bool(params))
        for q in params:
            w = QDoubleSpinBox()
            w.setRange(q.get("min", 0), q.get("max", 1e9))
            whole = float(q.get("step", 1)).is_integer() and float(q["default"]).is_integer()
            w.setDecimals(0 if whole else 2)
            w.setSingleStep(q.get("step", 1))
            w.setValue(q["default"])
            w.setMinimumWidth(90)
            w.valueChanged.connect(self.update_recipe_preview)
            self.r_form.addRow(T.field_label(q["label"]), w)
            self.r_param_widgets[q["key"]] = w
        self.update_recipe_preview()

    def recipe_params(self):
        return {k: w.value() for k, w in self.r_param_widgets.items()}

    def update_recipe_preview(self, *_):
        r = self.r_current
        if not r:
            return
        clear_layout(self.r_summary)
        try:
            v, summary, tips, checks = recipes.build(r, self.recipe_params())
        except (KeyError, ValueError, ZeroDivisionError) as e:
            self.r_summary.addWidget(QLabel(tr("Помилка в рецепті: %s") % e), 0, 0)
            self.r_apply.setEnabled(False)
            return
        self.r_apply.setEnabled(True)
        for k, part in enumerate(summary.split("; ")):
            chip = QLabel(part)
            chip.setWordWrap(True)
            color = T.CH[0] if part.startswith("CH1") else T.CH[1] if part.startswith("CH2") else T.TEXT
            chip.setStyleSheet("background:%s; border:1px solid %s; border-radius:2px; padding:3px 6px;"
                               "font-family:'%s'; font-size:11px; color:%s;" % (T.WELL, T.BORDER, T.MONO, color))
            self.r_summary.addWidget(chip, k, 0)
        gen = r.get("generator")
        if gen:
            tips = tips + [tr("Буде також увімкнено генератор приладу: форма %d, %g Гц, %g В.") % (
                gen["wave"], gen["freq_hz"], gen["amp_v"])]
        self.r_tips.setText("\n".join("⚠  " + t for t in tips))
        self.r_tips_box.setVisible(bool(tips))
        self.r_checks.setText("\n".join("%s · %s" % (recipes.ch_name(c["ch"]), c["text"]) + self.check_limit(c)
                                        for c in checks))
        self.r_checks_box.setVisible(bool(checks))

    @staticmethod
    def check_limit(c):
        f = lambda x: recipes.fmt_value(x, c["what"])          # noqa: E731
        if "max" in c and "min" in c:
            return "  %s ... %s" % (f(c["min"]), f(c["max"]))
        if "max" in c:
            return "  ≤ %s" % f(c["max"])
        if "min" in c:
            return "  ≥ %s" % f(c["min"])
        if "near" in c:
            return "  %s ± %g %%" % (f(c["near"]), c.get("tol_pct", 5))       # як у recipes.evaluate
        return ""

    def recipe_apply(self):
        r = self.r_current
        if not r:
            return
        if not self.worker:
            QMessageBox.information(self, tr("Рецепт"), tr("Спершу підключіться до приладу."))
            return
        v, summary, tips, checks = recipes.build(r, self.recipe_params())
        gen = r.get("generator")

        def job(dev, v=v, gen=gen):
            st = dev.state()
            if st["mode"] != 1 or st["overlay"] != 0:
                dev.key("F2_LONG")                       # прилад - в осцилограф
                time.sleep(1.0)
            dev.set_scope_cfg(v)
            if gen:
                dev.set_gen(gen.get("on", True), gen["wave"], gen["freq_hz"], gen.get("duty", 50), gen["amp_v"])
        self.worker.submit(job)
        self.write_widgets(v)
        self.last_edit = time.monotonic()
        self.active_checks = checks
        self.active_lbl.setText("<b>%s</b>" % html.escape(r["name"]))
        self.active_lbl.setToolTip(summary)
        self.verdict_badge.setVisible(bool(checks))
        self.verdict_badge.set_state(None, tr("ЧЕКАЮ ДАНИХ"))
        self.verdict_lbl.setVisible(False)
        self.tabs.setCurrentIndex(0)
        if self.compact:
            self.side_tabs.setCurrentIndex(2)
        self.notify(tr("Застосовано рецепт: ") + r["name"])

    def update_verdict(self):
        if not self.active_checks:
            return
        lines, states = [], []
        for ok, text in recipes.evaluate(self.active_checks, self.scope_view.meas):
            states.append(ok)
            mark, color = ("…", T.MUTED) if ok is None else ((tr("в нормі"), T.GOOD) if ok else (tr("поза нормою"), T.BAD))
            lines.append('<tr><td>• %s</td><td align="right" style="color:%s; padding-left:8px;"><b>%s</b></td></tr>'
                         % (html.escape(text), color, mark))
        self.verdict_lbl.setText('<table width="100%%">%s</table>' % "".join(lines))
        self.verdict_lbl.setVisible(True)
        if any(s is False for s in states):
            self.verdict_badge.set_state(False, tr("ПОЗА НОРМОЮ"))
        elif states and all(s for s in states):
            self.verdict_badge.set_state(True, tr("У НОРМІ"))
        else:
            self.verdict_badge.set_state(None, tr("ЧЕКАЮ ДАНИХ"))

    def recipe_save(self):
        name, ok = QInputDialog.getText(self, tr("Зберегти свій рецепт"),
                                        tr("Назва (налаштування беруться з вкладки «Осцилограф»):"))
        if not ok or not name.strip():
            return
        desc, _ = QInputDialog.getText(self, tr("Опис"), tr("Короткий опис, що міряємо (необов'язково):"))
        try:
            recipes.save_user(name, self.read_widgets(), desc)
        except OSError as e:
            QMessageBox.warning(self, tr("Помилка"), str(e))
            return
        self.reload_recipes(select_name=name.strip())

    def recipe_delete(self):
        r = self.r_current
        if not r or "_file" not in r:
            return
        if QMessageBox.question(self, tr("Видалити"), tr("Видалити свій рецепт «%s»?") % r["name"]) != \
                QMessageBox.StandardButton.Yes:
            return
        try:
            os.remove(r["_file"])
        except OSError as e:
            QMessageBox.warning(self, tr("Помилка"), str(e))
        self.reload_recipes()

    # ------------------------------------------------------------ DMM tab
    DMM_LABELS = [(tr("АВТО"), tr("автовибір")), ("DC V", tr("постійна")), ("AC V", tr("змінна")), ("Ω", tr("опір")),
                  (tr("ДІОД"), tr("падіння")), (tr("ЄМНІСТЬ"), tr("конденсатор")), ("LIVE", tr("фаза")),
                  (tr("ПРОЗВОНКА"), tr("писк ≤ 50 Ом"))]

    def build_dmm_tab(self):
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        green = T.MODE["dmm"]

        # режими - великі кнопки на всю ширину
        mf, mv = T.panel(tr("Режим мультиметра"), green)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.dmm_btns = []
        for i, (name, sub) in enumerate(self.DMM_LABELS):
            b = QPushButton("%s\n%s" % (name, sub))
            b.setCheckable(True)
            b.setMinimumHeight(52)
            b.labels = ("%s\n%s" % (name, sub), name)
            b.setToolTip(tr("Режим приладу %s") % link.DMM_MODES[i])
            b.setStyleSheet("QPushButton { font-size:15px; font-weight:bold; background:%s; border:1px solid %s;"
                            " border-radius:4px; color:%s; }"
                            "QPushButton:hover { border-color:%s; color:%s; }"
                            "QPushButton:checked { background:#0f3324; border:2px solid %s; color:%s; }"
                            % (T.WELL, T.BORDER_STRONG, T.TEXT, green, T.TEXT_BRIGHT, green, green))
            b.clicked.connect(lambda _=False, n=i: self.on_mode(n))
            row.addWidget(b)
            self.dmm_btns.append(b)
        mv.addLayout(row)
        lay.addWidget(mf)

        top = QHBoxLayout()
        top.setSpacing(8)
        # показ і статистика
        rf, rv = T.panel(tr("Показ"), green)
        rf.setStyleSheet("QFrame#Panel { background:%s; }" % T.CANVAS)
        self.dmm_mode_lbl = QLabel("-")
        self.dmm_mode_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:13px; font-weight:bold;"
                                        % (green, T.MONO))
        self.dmm_rel = QCheckBox(tr("Відносний (нуль = поточне)"))
        self.dmm_rel.toggled.connect(self.on_dmm_rel)
        rv.addLayout(hbox(self.dmm_mode_lbl, None, self.dmm_rel))
        self.reading = QLabel("---")
        self.reading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.reading.setStyleSheet("color:%s;" % green)
        rv.addWidget(self.reading, 1)
        self.dmm_note = QLabel("")
        self.dmm_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.dmm_note.setObjectName("Muted")
        rv.addWidget(self.dmm_note)
        sg = QHBoxLayout()
        sg.setSpacing(6)
        self.dmm_tiles = {}
        for key, name in (("min", tr("Мін")), ("max", tr("Макс")), ("avg", tr("Середнє")), ("sigma", "σ"), ("n", tr("Вимірів"))):
            t = T.Tile(name, T.TEXT if key == "n" else green, big=16)
            self.dmm_tiles[key] = t
            sg.addWidget(t)
        rv.addLayout(sg)
        self.dmm_stats_note = T.muted(tr("Статистика - за вимірами на графіку (з моменту зміни режиму або «Очистити»)."),
                                      True)
        rv.addWidget(self.dmm_stats_note)
        # допуск: межі в основних одиницях (прилад сам перемикає мВ/В, кОм/МОм)
        self.tol_on = QCheckBox(tr("Допуск"))
        self.tol_on.setToolTip(tr("Перевіряти кожен вимір: чи він між «від» і «до». Межі - в основних одиницях\n"
                               "(В, Ом, Ф, А), тож перемикання меж приладу (мВ ↔ В) їм не заважає."))
        self.tol_low = QDoubleSpinBox()
        self.tol_high = QDoubleSpinBox()
        for w in (self.tol_low, self.tol_high):
            w.setRange(-1e9, 1e9)
            w.setDecimals(6)
            w.setKeyboardTracking(False)
            w.valueChanged.connect(self.tol_changed)
        self.tol_unit = T.muted(tr("В"))
        self.tol_beep = QCheckBox(tr("Звук"))
        self.tol_beep.setToolTip(tr("Сигнал ПК, коли вимір виходить за межі (і далі раз на 2 с, поки поза допуском)"))
        self.tol_verdict = QLabel("")
        self.tol_verdict.setFont(T.mono(13, True))
        self.tol_on.toggled.connect(self.tol_changed)
        rv.addLayout(hbox(self.tol_on, T.muted(tr("від")), self.tol_low, T.muted(tr("до")), self.tol_high, self.tol_unit,
                          self.tol_beep, None, self.tol_verdict))
        self.tol = dmm_stats.Tolerance()
        self.tol_base_unit = None
        top.addWidget(rf, 3)

        # запис у файл
        cf, cv = T.panel(tr("Запис вимірів у файл"), T.BAD)
        self.rec_state = QLabel()
        self.rec_state.setFont(T.mono(15, True))
        self.rec_info = QLabel()
        self.rec_info.setStyleSheet("font-family:'%s'; font-size:12px;" % T.MONO)
        self.rec_start = QPushButton(tr("●  Почати запис"))
        self.rec_start.setMinimumHeight(38)
        self.rec_start.setStyleSheet("QPushButton { font-size:14px; font-weight:bold; color:%s; border-color:%s;"
                                     " background:%s; } QPushButton:disabled { color:%s; border-color:%s; }"
                                     % (T.BAD, T.BAD, T.BAD_DIM, T.FAINT, T.BORDER))
        self.rec_start.clicked.connect(self.dmm_rec_start)
        self.rec_stop = QPushButton(tr("■  Зупинити"))
        self.rec_stop.setMinimumHeight(38)
        self.rec_stop.setStyleSheet("QPushButton { font-size:14px; font-weight:bold; }")
        self.rec_stop.clicked.connect(self.dmm_rec_stop)
        self.rec_save = QPushButton(tr("Зберегти запис у CSV…"))
        self.rec_save.clicked.connect(self.dmm_save)
        self.rec_clear = QPushButton(tr("Очистити запис"))
        self.rec_clear.clicked.connect(self.dmm_rec_clear)
        cv.addWidget(self.rec_state)
        cv.addWidget(self.rec_info)
        cv.addLayout(hbox(self.rec_start, self.rec_stop))
        cv.addLayout(hbox(self.rec_save, self.rec_clear))
        self.rec_note = T.muted(tr("Пишеться кожен вимір приладу (~10 за секунду): дата й час, секунди від початку, "
                                "значення, одиниця, режим, а з увімкненим допуском - ще «у допуску» (1/0) і окремий "
                                "файл лише з виходами за межі. Запис іде, навіть якщо графік на паузі чи ти на іншій "
                                "вкладці. Файл CSV відкривається в Excel / LibreOffice."), True)
        cv.addWidget(self.rec_note)
        cv.addStretch(1)
        top.addWidget(cf, 2)
        lay.addLayout(top, 3)

        # графік (як був)
        self.dmm_pause = QCheckBox(tr("Пауза графіка"))
        clear = QPushButton(tr("Очистити графік"))
        clear.clicked.connect(self.dmm_clear)
        gf, gv = T.panel(tr("Графік (останні 5 хв)"), green, [self.dmm_pause, clear])
        self.dmm_graph = DmmGraph()
        gv.addWidget(self.dmm_graph, 1)
        lay.addWidget(gf, 2)
        self.dmm_hist = []           # (секунди від початку, значення, одиниця) - для графіка
        self.dmm_t0 = None
        self.dmm_rel_zero = None
        self.dmm_last_mode = None
        self.dmm_rec = []            # запис у файл: (час, секунди, значення-текст, одиниця, режим)
        self.dmm_rec_t0 = None
        self.dmm_rec_limits = None   # межі допуску під час запису (для заголовка CSV)
        self.dmm_recording = False
        self.dmm_reading_size(False)
        self.dmm_rec_update()
        return tab

    def dmm_reading_size(self, compact):
        self.reading.setFont(T.mono(34 if compact else 60, True))

    def dmm_rec_start(self):
        if not self.dmm_rec:
            self.dmm_rec_t0 = time.monotonic()
        self.dmm_recording = True
        self.dmm_rec_update()

    def dmm_rec_stop(self):
        self.dmm_recording = False
        self.dmm_rec_update()

    def dmm_rec_clear(self):
        if self.dmm_rec and QMessageBox.question(self, tr("Запис"), tr("Очистити %d записаних вимірів?") % len(self.dmm_rec)) \
                != QMessageBox.StandardButton.Yes:
            return
        self.dmm_rec = []
        self.dmm_rec_t0 = time.monotonic() if self.dmm_recording else None
        self.dmm_rec_update()

    def dmm_rec_update(self):
        n = len(self.dmm_rec)
        if self.dmm_recording:
            self.rec_state.setText(tr("● ЙДЕ ЗАПИС"))
            self.rec_state.setStyleSheet("color:%s;" % T.BAD)
        else:
            self.rec_state.setText(tr("■ ЗАПИС ЗУПИНЕНО") if n else tr("Запис не ведеться"))
            self.rec_state.setStyleSheet("color:%s;" % (T.TEXT if n else T.MUTED))
        dur = (self.dmm_rec[-1][1] if n else 0.0)
        self.rec_info.setText(tr("Записано: %d вимірів, %02d:%02d:%02d") % (n, dur // 3600, dur % 3600 // 60, dur % 60))
        self.rec_start.setEnabled(not self.dmm_recording)
        self.rec_start.setText(tr("●  Продовжити запис") if n and not self.dmm_recording else tr("●  Почати запис"))
        self.rec_stop.setEnabled(self.dmm_recording)
        self.rec_save.setEnabled(bool(n))
        self.rec_clear.setEnabled(bool(n))

    # ------------------------------------------------------- generator tab
    def build_gen_tab(self):
        tab = QWidget()
        lay = QHBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(8)
        purple = T.MODE["gen"]
        # вузька колонка форм: 2 стовпці
        wf, wv = T.panel(tr("Форма сигналу"), purple)
        self.g_tiles_grid = QGridLayout()
        self.g_tiles_grid.setSpacing(4)
        wv.addLayout(self.g_tiles_grid)
        wv.addStretch(1)
        self.g_tiles = []
        self.g_wave = QComboBox()                   # прихований: зберігає номер форми з прошивки
        self.g_wave.hide()
        wv.addWidget(self.g_wave)
        self.g_waves_note = T.muted(tr("Список форм прийде з приладу після підключення (прошивка u10+)."), True)
        wv.addWidget(self.g_waves_note)
        b = QPushButton(tr("Редактор довільної форми…"))
        b.setMinimumHeight(36)
        b.setToolTip(tr("Намалювати або вибрати форму і записати CSV на диск приладу (форма ARBITRARY)"))
        b.clicked.connect(self.open_arb_editor)
        wv.addWidget(b)
        self.bode_btn = QPushButton(tr("АЧХ (діаграма Боде)…"))
        self.bode_btn.setMinimumHeight(36)
        self.bode_btn.setToolTip(tr("Амплітудно- і фазочастотна характеристика схеми: генератор крокує частотою,\n"
                                 "CH1 - вхід схеми, CH2 - вихід"))
        self.bode_btn.clicked.connect(self.open_bode)
        wv.addWidget(self.bode_btn)
        self.bode_win = None
        self.stale_workers = []
        wf.setFixedWidth(330)
        lay.addWidget(wf)

        right = QVBoxLayout()
        right.setSpacing(8)
        pf, pv = T.panel(tr("Передперегляд"), purple)
        self.g_preview = WavePreview()
        self.g_preview.setMinimumHeight(120)
        pv.addWidget(self.g_preview)
        pf.setMaximumHeight(230)
        self.g_preview_panel = pf
        right.addWidget(pf, 2)

        self.g_wave_lbl = QLabel("SINE")
        self.g_wave_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:15px; font-weight:bold;" % (purple, T.MONO))
        box, rv = T.panel(tr("Налаштування генератора"), purple, self.g_wave_lbl)
        rv.setSpacing(10)
        big = "font-family:'%s'; font-size:22px; font-weight:bold; min-height:40px; padding:2px 8px;" % T.MONO
        self.g_freq = QDoubleSpinBox()
        self.g_freq.setRange(1, 2000000)
        self.g_freq.setDecimals(0)
        self.g_freq.setSuffix(tr(" Гц"))
        self.g_freq.setValue(1000)
        self.g_freq.setGroupSeparatorShown(True)
        self.g_duty = QSpinBox()
        self.g_duty.setRange(1, 100)
        self.g_duty.setSuffix(" %")
        self.g_amp = QDoubleSpinBox()
        self.g_amp.setRange(0.1, 3.3)
        self.g_amp.setSingleStep(0.1)
        self.g_amp.setDecimals(1)
        self.g_amp.setSuffix(tr(" В"))
        quick = {"freq": [(tr("100 Гц"), 100), (tr("1 кГц"), 1000), (tr("10 кГц"), 10000), (tr("100 кГц"), 100000), (tr("1 МГц"), 1000000)],
                 "amp": [(tr("0.5 В"), 0.5), (tr("1 В"), 1.0), (tr("2 В"), 2.0), (tr("3.3 В"), 3.3)],
                 "duty": [("10 %", 10), ("25 %", 25), ("50 %", 50), ("75 %", 75)]}
        form = QGridLayout()
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(4)
        self.g_duty_quick = []
        for r, (key, name, w, hint) in enumerate((("freq", tr("Частота"), self.g_freq, tr("1 Гц … 2 МГц")),
                                                  ("amp", tr("Амплітуда"), self.g_amp, tr("0.1 … 3.3 В")),
                                                  ("duty", tr("Шпаруватість"), self.g_duty, tr("лише RECT, TRIANGLE, SINK PLS")))):
            w.setStyleSheet("QAbstractSpinBox { %s } QAbstractSpinBox::up-button, QAbstractSpinBox::down-button "
                            "{ width:22px; }" % big)
            lbl = QLabel(name)
            lbl.setStyleSheet("font-size:15px; font-weight:bold; color:%s;" % T.TEXT_BRIGHT)
            form.addWidget(lbl, r * 2, 0)
            form.addWidget(w, r * 2, 1)
            form.addWidget(T.muted(hint), r * 2, 2)
            qrow = QHBoxLayout()
            qrow.setSpacing(4)
            for text, val in quick[key]:
                b = QPushButton(text)
                b.setStyleSheet("QPushButton { padding:2px 8px; font-family:'%s'; font-size:11px; }" % T.MONO)
                b.clicked.connect(lambda _=False, w=w, v=val: w.setValue(v))
                qrow.addWidget(b)
                if key == "duty":
                    self.g_duty_quick.append(b)
            qrow.addStretch(1)
            form.addLayout(qrow, r * 2 + 1, 1, 1, 2)
            form.setRowMinimumHeight(r * 2 + 1, 30)
        form.setColumnStretch(1, 1)
        rv.addLayout(form)
        rv.addStretch(1)
        self.g_out = QPushButton(tr("ВИХІД: ВИМК"))
        self.g_out.setCheckable(True)
        self.g_out.setMinimumHeight(60)
        self.g_out.setStyleSheet(
            "QPushButton { font-family:'%s'; font-size:20px; font-weight:bold; color:%s; background:%s;"
            " border:1px solid %s; }"
            "QPushButton:checked { color:#f1e6ff; background:#2e1a4a; border:2px solid %s; }"
            % (T.MONO, T.MUTED, T.WELL, T.BORDER_STRONG, purple))
        self.g_out.toggled.connect(lambda on: (self.g_out.setText(tr("ВИХІД: УВІМК") if on else tr("ВИХІД: ВИМК")),
                                               self.gen_edit()))
        rv.addWidget(self.g_out)
        self.g_note = T.muted(tr("Зміни надсилаються на прилад одразу. У режимі мультиметра генератор вимкнено "
                              "самим приладом."), True)
        rv.addWidget(self.g_note)
        right.addWidget(box, 5)
        lay.addLayout(right, 1)
        self.g_wave.activated.connect(self.gen_edit)
        for w in (self.g_freq, self.g_amp, self.g_duty):
            w.valueChanged.connect(self.gen_edit)
        self.gen_last_edit = 0.0
        self.gen_timer = QTimer(self)
        self.gen_timer.setSingleShot(True)
        self.gen_timer.timeout.connect(self.gen_send)
        box.setEnabled(False)
        self.gen_box = box
        self.update_gen_preview()
        return tab

    def open_bode(self):
        if self.bode_win is None:
            self.bode_win = bode_window.BodeWindow(self)
            if self.worker:
                self.worker.bode.connect(self.bode_win.on_event)
        self.bode_win.show()
        self.bode_win.raise_()

    def open_arb_editor(self):
        ed = getattr(self, "arb_editor", None)
        if ed is None:
            ed = self.arb_editor = arb_editor.ArbEditor(self, self.settings)
        ed.show()
        ed.raise_()
        ed.activateWindow()

    def on_waves(self, waves):
        self.g_wave.clear()
        clear_layout(self.g_tiles_grid)
        self.g_tiles = []
        cols = 2
        for k, (num, name) in enumerate(waves):
            self.g_wave.addItem(name, num)
            b = QToolButton()
            b.setText(" " + name)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setIcon(wave_icon(name, T.MODE["gen"], 48, 22))
            b.setIconSize(QPixmap(48, 22).size())
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            b.setMinimumHeight(36)
            b.setStyleSheet("QToolButton { background:%s; border:1px solid %s; border-radius:3px; color:%s;"
                            " font-family:'%s'; font-size:11px; padding:2px 4px; text-align:left; }"
                            "QToolButton:hover { border-color:%s; color:%s; }"
                            "QToolButton:checked { background:#21153a; border:1px solid %s; color:#f1e6ff;"
                            " font-weight:bold; }"
                            % (T.WELL, T.BORDER, T.TEXT, T.MONO, T.BORDER_STRONG, T.TEXT_BRIGHT, T.MODE["gen"]))
            b.clicked.connect(lambda _=False, i=k: self.pick_wave(i))
            self.g_tiles_grid.addWidget(b, k // cols, k % cols)
            self.g_tiles.append(b)
        self.g_waves_note.setVisible(not waves)
        self.gen_box.setEnabled(True)
        self.sync_wave_tiles()

    def pick_wave(self, i):
        self.g_wave.setCurrentIndex(i)
        self.gen_edit()

    def sync_wave_tiles(self):
        i = self.g_wave.currentIndex()
        if 0 <= i < len(self.g_tiles):
            self.g_tiles[i].setChecked(True)
        self.update_gen_preview()

    def update_gen_preview(self):
        name = self.g_wave.currentText() or "SINE"
        self.g_wave_lbl.setText(name)
        self.g_preview.set_wave(name, self.g_duty.value() / 100.0, self.g_out.isChecked())

    def on_gen(self, st):
        if time.monotonic() - self.gen_last_edit < 2.0 or self.gen_timer.isActive():
            return
        widgets = (self.g_wave, self.g_freq, self.g_duty, self.g_amp, self.g_out)
        for w in widgets:
            w.blockSignals(True)
        i = self.g_wave.findData(st["wave"])
        if i >= 0:
            self.g_wave.setCurrentIndex(i)
        self.g_freq.setValue(st["freq_hz"])
        self.g_duty.setValue(st["duty"])
        self.g_amp.setValue(st["amp_v"])
        self.g_out.setChecked(st["running"])
        self.g_out.setText(tr("ВИХІД: УВІМК") if st["running"] else tr("ВИХІД: ВИМК"))
        for w in widgets:
            w.blockSignals(False)
        self.update_duty_enabled()
        self.sync_wave_tiles()

    DUTY_WAVES = ("RECT", "TRIANGLE", "SINK PLS")     # як на приладі: лише в цих формах є шпаруватість

    def update_duty_enabled(self):
        on = self.g_wave.currentText() in self.DUTY_WAVES
        self.g_duty.setEnabled(on)
        for b in self.g_duty_quick:
            b.setEnabled(on)

    def gen_edit(self, *_):
        self.update_duty_enabled()
        self.update_gen_preview()
        self.gen_last_edit = time.monotonic()
        self.gen_timer.start(250)

    def gen_send(self):
        if not self.worker or self.g_wave.currentData() is None:
            return
        args = (self.g_out.isChecked(), self.g_wave.currentData(), self.g_freq.value(),
                self.g_duty.value(), self.g_amp.value())
        self.worker.submit(lambda dev, a=args: dev.set_gen(*a))

    # ------------------------------------------------------------- log tab
    LOG_DIR = paths.LOG_DIR
    LOG_TAGS = {1: (tr("СТАРТ"), T.GOOD), 2: (tr("КНОПКИ"), T.FAINT), 3: (tr("КНОПКИ"), T.MUTED), 4: (tr("КНОПКА"), T.MODE["scope"]),
                5: (tr("З ПК"), T.MODE["scope"]), 6: (tr("ЦИКЛ"), T.BAD), 7: (tr("РЕЖИМ"), T.CH[1]), 8: (tr("МЕНЮ"), T.MODE["recipes"]),
                9: ("USB", T.MUTED), 10: (tr("УСЕРЕДН."), T.CH[0]), 11: (tr("ГЕНЕР."), T.MODE["gen"]),
                12: (tr("БАТАРЕЯ"), T.MODE["dmm"]), 13: (tr("КАЛІБР."), T.WARN), 14: (tr("ПРОЗВОН."), T.MODE["dmm"])}

    def build_log_tab(self):
        tab = QWidget()
        lay = QVBoxLayout(tab)
        lay.setContentsMargins(8, 8, 8, 8)
        self.log_on = QCheckBox(tr("Записувати журнал приладу (u12+)"))
        self.log_on.setChecked(True)
        self.log_on.toggled.connect(self.set_log_flag)
        self.log_keys_raw = QCheckBox(tr("Показувати сирі стани кнопок"))
        self.log_keys_raw.setChecked(True)
        clear = QPushButton(tr("Очистити вікно"))
        f, v = T.panel(tr("Журнал подій приладу"), T.MODE["log"], [self.log_on, self.log_keys_raw, clear])
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        clear.clicked.connect(self.log_view.clear)
        v.addWidget(self.log_view, 1)
        pathf = QFrame()
        pathf.setObjectName("Well")
        pl = QHBoxLayout(pathf)
        pl.setContentsMargins(10, 6, 6, 6)
        self.log_path_lbl = QLabel(tr("Файл журналу створюється при підключенні."))
        self.log_path_lbl.setStyleSheet("font-size:13px;")
        self.log_path_lbl.setWordWrap(True)
        self.log_path_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        pl.addWidget(self.log_path_lbl, 1)
        pl.addWidget(T.folder_button(lambda: (os.makedirs(self.LOG_DIR, exist_ok=True), self.LOG_DIR)[1],
                                     tr("Тека журналів")))
        v.addWidget(pathf)
        lay.addWidget(f)
        self.log_file = None
        return tab

    def set_log_flag(self, on):
        if self.worker:
            self.worker.want_log = on

    def open_log_file(self):
        try:
            os.makedirs(self.LOG_DIR, exist_ok=True)
            path = os.path.join(self.LOG_DIR, tr("прилад-%s.log") % time.strftime("%Y%m%d-%H%M%S"))
            self.log_file = open(path, "a", encoding="utf-8")
            self.log_path_lbl.setText(tr("Пишеться у файл: ") + path)
        except OSError as e:
            self.log_file = None
            self.log_path_lbl.setText(tr("Не вдалося створити файл журналу: %s") % e)

    def log_line(self, text, show=True, tag=(tr("ПК"), T.TEXT)):
        stamp = "%s.%03d" % (time.strftime("%H:%M:%S"), int(time.time() * 1000) % 1000)
        if show:
            label = html.escape(tag[0].ljust(8)).replace(" ", "&nbsp;")
            self.log_view.appendHtml('<span style="color:%s">%s</span>&nbsp;&nbsp;<span style="color:%s"><b>%s</b>'
                                     '</span>&nbsp;&nbsp;%s' % (T.FAINT, stamp, tag[1], label, html.escape(text)))
        if self.log_file:
            self.log_file.write("%s %s  [%s] %s\n" % (time.strftime("%Y-%m-%d"), stamp, tag[0], text))
            self.log_file.flush()

    def on_devlog(self, payload):
        now_ms, dropped, recs = payload
        if dropped:
            self.log_line(tr("загублено %d записів - буфер приладу переповнився між читаннями") % dropped,
                          tag=(tr("УВАГА"), T.BAD))
        for ms, kind, data in recs:
            show = kind != 2 or self.log_keys_raw.isChecked()
            tag = self.LOG_TAGS.get(kind, (tr("ПОДІЯ"), T.MUTED))
            text = link.describe_log(kind, data)
            self.log_line(tr("прилад %9.3f с  %s") % (ms / 1000.0, text), show, tag)
            if kind == 12:
                charging = bool(data >> 23)
                pct, mv = (data >> 16) & 0x7F, data & 0xFFFF
                self.status_line.set_part(self.status_line.battery, tr("Батарея: заряджається, %d мВ") % mv
                                          if charging else tr("Батарея %d %%") % pct,
                                          T.WARN if charging else None)
            elif kind == 4:
                self.set_last_key(tr("%s (на приладі)") % link.key_names(data))

    # -------------------------------------------------- screen / keys tab
    # кнопки приладу: (підпис на корпусі, значок, ім'я для команди KEY, клавіша ПК)
    PAD_TOP = [("MOVE", "⇆", "MOVE", "F1"), ("SELECT", "⇔", "F2", "F2"), ("TRIGGER", "⚙", "F3", "F3"),
               ("PRM", "☰", "F4", "F4")]

    def build_screen_tab(self):
        tab = QWidget()
        h = QHBoxLayout(tab)
        h.setContentsMargins(8, 8, 8, 8)
        h.setSpacing(8)

        # ліва половина: дзеркало і діагностика
        left = QVBoxLayout()
        left.setSpacing(8)
        self.screen_on = QCheckBox(tr("Живе дзеркало"))
        self.screen_on.setToolTip(tr("Приблизно 2 кадри/с; поки увімкнено, прилад трохи повільніший"))
        self.screen_on.toggled.connect(self.set_screen_flag)
        self.frame_lbl = QLabel("")
        self.frame_lbl.setStyleSheet("color:%s; font-family:'%s'; font-size:11px;" % (T.MUTED, T.MONO))
        png = QPushButton("PNG")
        png.setToolTip(tr("Зберегти знімок екрана приладу (×2, без згладжування)"))
        png.clicked.connect(self.save_screen_png)
        self.shot_btn = QPushButton(tr("Знімок екрана"))
        self.shot_btn.setToolTip(tr("Прошивка upstream: прилад зберігає екран як IMG_NN.BMP на своєму диску,\n"
                                 "програма показує його тут. Потрібен режим USB ДИСК+COM."))
        self.shot_btn.clicked.connect(self.take_shot)
        self.shot_btn.hide()
        mf, mv = T.panel(tr("Дзеркало екрана приладу"), T.MODE["scope"],
                         [self.frame_lbl, self.shot_btn, self.screen_on, png])
        self.screen_lbl = QLabel(tr("Дзеркало вимкнено - увімкни «Живе дзеркало»"))
        self.screen_lbl.setMinimumSize(320, 240)
        self.screen_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.screen_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.screen_lbl.setStyleSheet("background:%s; color:%s; border:1px solid %s;" % (T.CANVAS, T.MUTED, T.BORDER))
        mv.addWidget(self.screen_lbl, 1)
        self.scale_lbl = T.muted("LCD 320×240")
        mv.addWidget(self.scale_lbl)
        left.addWidget(mf, 1)

        diag_btn = QPushButton(tr("▷ Виміряти цикл"))
        diag_btn.clicked.connect(self.ask_timing)
        df, dv = T.panel(tr("Діагностика (u10+)"), T.MODE["recipes"], diag_btn)
        dg = QGridLayout()
        dg.setSpacing(5)
        self.diag_grid = dg
        self.diag_tiles = {}
        for k, (key_, name) in enumerate((("cpu", tr("Частота ядра")), ("delay", "delay_ms(1)"), ("avg", tr("Цикл, сер.")),
                                          ("max", tr("Цикл, макс.")), ("loops", tr("Проходів")), ("usb", tr("Помилки USB")))):
            t = T.Tile(name, T.TEXT, big=15)
            self.diag_tiles[key_] = t
            dg.addWidget(t, k // 3, k % 3)
        dv.addLayout(dg)
        self.diag_lbl = T.muted(tr("Для чистого виміру вимкни дзеркало на кілька секунд. Розрахунок циклу - 20 мс, "
                                "delay_ms(1) має бути 1000 мкс."), True)
        dv.addWidget(self.diag_lbl)
        left.addWidget(df)
        self.diag_panel, self.screen_left = df, left
        h.addLayout(left, 1)

        # права половина: клавіатура як на приладі
        kf, kv = T.panel(tr("Кнопки приладу"), T.MODE["recipes"])
        body = QFrame()
        body.setStyleSheet("QFrame#Body { background:#24272b; border:1px solid #3a3f45; border-radius:18px; }")
        body.setObjectName("Body")
        g = QGridLayout(body)
        self.keypad_grid = g
        g.setContentsMargins(16, 18, 16, 18)
        g.setHorizontalSpacing(12)
        g.setVerticalSpacing(14)
        key_css = ("QPushButton { background:#33373c; border:1px solid #4a5057; border-radius:9px; color:#f2f4f5;"
                   " font-family:'%s'; font-size:13px; font-weight:bold; padding:2px; }"
                   "QPushButton:hover { background:#3d4248; border-color:#6a727b; }"
                   "QPushButton:pressed { background:#4b5158; }" % T.SANS)

        def key(label, name, hint, w=84, hgt=46, extra=""):
            b = QPushButton(label)
            b.setFixedSize(w, hgt)
            b.setStyleSheet(key_css + extra)
            b.setToolTip(tr("%s - клавіша ПК: %s (на цій вкладці)") % (label.replace("\n", " "), hint))
            b.clicked.connect(lambda _=False, n=name: self.press(n))
            return b

        for c, (label, icon, name, hint) in enumerate(self.PAD_TOP):
            g.addWidget(key("%s\n%s" % (icon, label), name, hint, hgt=54), 0, c, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(key("CH1", "CH1", "1"), 1, 0, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(key("AUTO", "AUTO", "A"), 2, 0, Qt.AlignmentFlag.AlignCenter)
        power = QPushButton("⏻")
        power.setFixedSize(54, 54)
        power.setEnabled(False)
        power.setToolTip(tr("Живлення - з ПК не натискається (після вимкнення зв'язок по USB зникне)"))
        power.setStyleSheet("QPushButton { background:#2a2d31; border:3px solid #e0393e; border-radius:26px;"
                            " color:#e0393e; font-size:22px; }")
        g.addWidget(power, 3, 0, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(key("CH2", "CH2", "2"), 1, 3, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(key("SAVE", "SAVE", "S"), 2, 3, Qt.AlignmentFlag.AlignCenter)
        menu = QPushButton("MENU")
        menu.setFixedSize(56, 56)
        menu.setToolTip(tr("MENU - клавіша ПК: M або Esc (на цій вкладці)"))
        menu.setStyleSheet("QPushButton { background:#2a2d31; border:3px solid #f08a24; border-radius:26px;"
                           " color:#f08a24; font-size:12px; font-weight:bold; padding:0; }"
                           "QPushButton:hover { background:#3a2c1e; } QPushButton:pressed { background:#4a3420; }")
        menu.clicked.connect(lambda: self.press("MENU"))
        g.addWidget(menu, 3, 3, Qt.AlignmentFlag.AlignCenter)

        # хрестик у синій рамці, OK у центрі
        pad = QFrame()
        pad.setObjectName("Pad")
        pad.setStyleSheet("QFrame#Pad { background:#1d2024; border:4px solid #3fa0e6; border-radius:26px; }")
        pg = QGridLayout(pad)
        pg.setContentsMargins(8, 8, 8, 8)
        pg.setSpacing(4)
        arrow = ("QPushButton { background:#2c3035; border:1px solid #454b52; border-radius:8px; color:#ffffff;"
                 " font-size:20px; }")
        pg.addWidget(key("▲", "UP", "↑", 112, 40, arrow), 0, 0, 1, 3, Qt.AlignmentFlag.AlignCenter)
        pg.addWidget(key("◀", "LEFT", "←", 38, 72, arrow), 1, 0, Qt.AlignmentFlag.AlignCenter)
        pg.addWidget(key("‖▶", "OK", "Enter", 72, 72,
                         "QPushButton { background:#1f8be0; border:1px solid #6cbcf5; border-radius:10px;"
                         " color:#ffffff; font-size:24px; } QPushButton:hover { background:#2f9cf0; }"),
                     1, 1, Qt.AlignmentFlag.AlignCenter)
        pg.addWidget(key("▶", "RIGHT", "→", 38, 72, arrow), 1, 2, Qt.AlignmentFlag.AlignCenter)
        pg.addWidget(key("▼", "DOWN", "↓", 112, 40, arrow), 2, 0, 1, 3, Qt.AlignmentFlag.AlignCenter)
        g.addWidget(pad, 1, 1, 3, 2, Qt.AlignmentFlag.AlignCenter)
        kv.addStretch(1)
        kv.addWidget(body, 0, Qt.AlignmentFlag.AlignHCenter)
        kv.addStretch(1)
        self.last_key_lbl = QLabel(tr("Останнє: -"))
        self.last_key_lbl.setStyleSheet("background:%s; border:1px solid %s; padding:4px 8px; font-family:'%s';"
                                        "font-size:12px;" % (T.WELL, T.BORDER, T.MONO))
        kv.addWidget(self.last_key_lbl)
        self.keys_legend = T.muted(tr("Клавіші ПК (коли відкрита ця вкладка): стрілки, Enter = OK (старт/стоп), M або "
                                   "Esc = MENU, A = AUTO, S = SAVE, 1 / 2 = CH1 / CH2, F1…F4 = MOVE, SELECT, "
                                   "TRIGGER, PRM.\nДовге натискання: Shift + клік або Shift + клавіша."), True)
        kv.addWidget(self.keys_legend)
        self.screen_right = kv
        h.addWidget(kf, 1)
        return tab

    def set_last_key(self, text):
        self.last_key_lbl.setText(tr("Останнє: %s   %s") % (text, time.strftime("%H:%M:%S")))

    def save_screen_png(self):
        img = getattr(self, "last_screen", None)
        if img is None:
            QMessageBox.information(self, tr("Знімок"), tr("Ще немає кадру - увімкни «Живе дзеркало»."))
            return
        path = self.save_path(tr("Зберегти екран приладу"), tr("прилад-%s.png") % time.strftime("%Y%m%d-%H%M%S"),
                              "PNG (*.png)")
        if path and img.scaled(640, 480, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.FastTransformation).save(path):
            self.notify(tr("Збережено знімок екрана: ") + path, saved=path)

    def ask_timing(self):
        if self.worker:
            w = self.worker

            def job(dev):
                t = dev.timing()
                if t is not None:
                    p = dev.command("DIAG?").split(",")
                    t["usb_errors"] = int(p[9]) if len(p) > 9 else 0
                w.timing.emit(t)
            w.submit(job)

    def on_timing(self, t):
        if not t:
            self.diag_lbl.setText(tr("Прошивка не повідомляє час циклу (потрібна u10+)."))
            return
        if not t["cpu_mhz"]:
            self.diag_lbl.setText(tr("Немає кадрів USB SOF - виміряти не вдалося."))
            return
        d = self.diag_tiles
        d["cpu"].set("%.1f" % t["cpu_mhz"], tr("МГц"))
        d["delay"].set("%d" % t["delay1_us"], tr("мкс"))
        d["avg"].set("%.1f" % t["loop_avg_ms"], tr("мс"))
        d["max"].set("%d" % t["loop_max_ms"], tr("мс"))
        d["loops"].set("%d" % t["loops"])
        d["usb"].set("%d" % t.get("usb_errors", 0))
        ok = abs(t["delay1_us"] - 1000) <= 20 and t["loop_avg_ms"] <= 25
        d["delay"].value.setStyleSheet("color:%s;" % (T.GOOD if abs(t["delay1_us"] - 1000) <= 20 else T.BAD))
        self.diag_lbl.setText(tr("Виміряно о %s. %s") % (time.strftime("%H:%M:%S"),
                                                    tr("Усе в нормі.") if ok else tr("Є відхилення від розрахунку.")))
        Worker.log(tr("цикл приладу: %s") % t)

    # ---------------------------------------------------------------- ports
    def fill_ports(self):
        self.ports.clear()
        for dev, desc in link.find_ports():
            self.ports.addItem("%s: %s" % (dev, desc), dev)

    def auto_pick(self):
        try:
            dev = link.auto_port()               # за VID/PID: і «OpenScope COM», і ДИСК+COM u2.0 («Runtime Storage»)
        except Exception:                        # noqa: BLE001
            return
        i = self.ports.findData(dev)
        if i >= 0:
            self.ports.setCurrentIndex(i)

    def set_conn_ui(self, on):
        self.connect_btn.setText(tr("Відключитись") if on else tr("Підключитись"))
        self.connect_btn.setProperty("connected", on)
        self.connect_btn.style().unpolish(self.connect_btn)
        self.connect_btn.style().polish(self.connect_btn)
        self.scope_view.connected = on
        self.spectrum_view.connected = on
        self.spectrum_view.update()
        self.scope_view.update()
        if not on:
            self.dev_lbl.setText("")

    def on_info(self, info):
        self.dev_info = info
        parts = info["idn"].split(",")
        fw = info.get("fw") or ""
        self.dev_lbl.setText("FNIRSI 2C23T · %s%s" % (parts[2] if len(parts) > 2 else "", ("  ·  " + fw) if fw else ""))
        self.status_line.set_part(self.status_line.fw, ("FW " + fw.rsplit("-", 1)[-1]) if fw else "")
        self.set_upstream_ui(info.get("protocol") == "upstream")
        if self.upstream:
            self.dev_lbl.setText(tr("FNIRSI 2C23T · прошивка upstream %s · обмежений режим") % fw)
            self.dev_lbl.setToolTip(
                tr("Прошивка без протоколу форку: доступні мультиметр, генератор, кнопки, осцилограф (300 точок, "
                "налаштування кроками). Немає: повного буфера, налаштувань осцилографа, рецептів, дзеркала, журналу."))
            self.status_line.showMessage(tr("Прошивка upstream: обмежений режим"), 10000)
            self.sync_upstream_mode()

    upstream = False
    UP_TAB_MODES = {"scope": "SCOPE", "dmm": "DMM", "gen": "GEN"}

    def set_upstream_ui(self, on):
        """Протокол upstream: вимкнути те, чого в ньому немає, показати кроки осцилографа."""
        self.upstream = on
        why = tr("Недоступно з прошивкою upstream (потрібен протокол форку)") if on else ""
        widgets = (self.read_btn, self.show_all, self.side_stack, self.r_apply, self.screen_on, self.log_on,
                   self.bode_btn)
        if not hasattr(self, "_tips"):
            self._tips = [w.toolTip() for w in widgets]
        for w, tip in zip(widgets, self._tips):
            w.setEnabled(not on)
            w.setToolTip(why or tip)
        if not on:
            self.dev_lbl.setToolTip("")
        if on and self.show_all.isChecked():
            self.show_all.setChecked(False)
        self.up_row.setVisible(on)
        self.shot_btn.setVisible(on)
        if on and getattr(self, "last_screen", None) is None:
            self.screen_lbl.setText(tr("Прошивка upstream: живого дзеркала немає - натисни «Знімок екрана»"))

    def up_job(self, fn):
        if self.worker and self.upstream:
            self.worker.submit(fn)

    def sync_upstream_mode(self):
        """У протоколі upstream дані йдуть лише з активного режиму: перемкнути прилад під вкладку."""
        if not (self.upstream and self.worker):
            return
        keys = [k for _t, k in self.TABS]
        i = self.tabs.currentIndex()
        mode = self.UP_TAB_MODES.get(keys[i]) if 0 <= i < len(keys) else None
        if mode:
            self.worker.submit(lambda dev, m=mode: dev.set_mode(m))

    def toggle(self):
        if self.worker:
            self.disconnect_dev()
            return
        port = self.ports.currentData()
        if not port:
            self.status_line.showMessage(tr("Порт не вибрано"))
            return
        self.worker = Worker(port)
        self.worker.want_screen = self.screen_on.isChecked()
        self.worker.status.connect(self.status_line.showMessage)
        self.worker.info.connect(self.on_info)
        self.worker.dmm.connect(self.on_dmm)
        self.worker.screen.connect(self.on_screen)
        self.worker.scope.connect(self.on_scope)
        self.worker.cfg.connect(self.on_cfg)
        self.worker.gen.connect(self.on_gen)
        self.worker.waves.connect(self.on_waves)
        self.worker.timing.connect(self.on_timing)
        self.worker.devlog.connect(self.on_devlog)
        self.worker.want_log = self.log_on.isChecked()
        self.worker.failed.connect(self.on_failed)
        self.worker.shot.connect(self.on_shot)
        if self.bode_win:
            self.worker.bode.connect(self.bode_win.on_event)
        if self.log_file is None:
            self.open_log_file()
        self.log_line(tr("--- підключення до %s") % port)
        self.worker.start()
        self.set_conn_ui(True)
        name = self.ports.currentText().split(":")[0]
        self.status_line.set_connected(True, name)

    def disconnect_dev(self):
        if self.worker:
            busy = bool(self.bode_win and self.bode_win.running)    # АЧХ доміряє точку й поверне налаштування
            if self.bode_win:
                self.bode_win.stop_now()
            self.worker.running = False
            if not self.worker.wait(12000 if busy else 3000):
                # потік ще в завданні (повертає налаштування приладу): тримаємо посилання, доки не закінчить, -
                # знищений робочий QThread валить усю програму
                w = self.worker
                self.stale_workers.append(w)
                w.finished.connect(lambda w=w: self.stale_workers.remove(w) if w in self.stale_workers else None)
            self.worker = None
            self.log_line(tr("--- відключено"))
        self.set_conn_ui(False)
        self.set_upstream_ui(False)
        self.status_line.set_connected(False)
        self.status_line.showMessage(tr("Не підключено"))

    def on_failed(self, msg):
        self.disconnect_dev()
        self.status_line.showMessage(tr("Зв'язок втрачено: ") + msg)

    # ---------------------------------------------------------------- slots
    def set_screen_flag(self, on):
        if self.worker:
            self.worker.want_screen = on

    def on_dmm(self, d):
        names = link.DMM_MODE_NAMES
        name = names[d["mode"]] if d["mode"] < len(names) else str(d["mode"])
        if d["mode"] != self.dmm_last_mode:
            if self.dmm_last_mode is not None:
                self.dmm_rel_zero = None
                self.dmm_clear()                     # інший режим - графік і статистику починаємо заново
            self.dmm_last_mode = d["mode"]
        self.dmm_mode_lbl.setText(name)
        self.reading.setText("%s %s" % (d["value"], d["unit"]))
        self.dmm_note.setText("" if d["real"] else tr("(ще немає виміру)"))
        for i, b in enumerate(self.dmm_btns):
            b.setChecked(i == d["mode"])
        if self.dmm_recording and d["real"]:
            now = time.monotonic()
            self.dmm_rec.append([time.strftime("%Y-%m-%d %H:%M:%S"), now - self.dmm_rec_t0, d["value"], d["unit"], name,
                                 None])                # у допуску - нижче, після перевірки
            if len(self.dmm_rec) % 10 == 1:
                self.dmm_rec_update()
        try:
            value = float(d["value"])
        except ValueError:
            return                                   # OL, OPEN, ---- тощо
        if not d["real"]:
            return
        now = time.monotonic()
        if self.dmm_rel.isChecked():
            if self.dmm_rel_zero is None:
                self.dmm_rel_zero = value
            value -= self.dmm_rel_zero
            decimals = len(d["value"].split(".")[1]) if "." in d["value"] else 0
            self.reading.setText("Δ %+.*f %s" % (decimals, value, d["unit"]))
        if self.tol_on.isChecked():                  # і на паузі графіка: запис іде далі, допуск теж
            ok = self.tol_check(value, d["unit"], now)
            if self.dmm_recording and self.dmm_rec and self.dmm_rec[-1][2] == d["value"]:
                self.dmm_rec[-1][5] = ok
                self.dmm_rec_limits = (self.tol.low, self.tol.high, tr(self.tol_base_unit or ""))
        if self.dmm_pause.isChecked():
            return
        if self.dmm_hist and self.dmm_hist[-1][2] != d["unit"]:
            self.dmm_clear()                         # інша одиниця - починаємо графік заново
        if self.dmm_t0 is None:
            self.dmm_t0 = now
        self.dmm_hist.append((now - self.dmm_t0, value, d["unit"]))
        if len(self.dmm_hist) > 20000:
            del self.dmm_hist[:1000]
        vals = [v for _, v, _ in self.dmm_hist]
        u = d["unit"]
        self.dmm_tiles["min"].set("%.5g" % min(vals), u)
        self.dmm_tiles["max"].set("%.5g" % max(vals), u)
        avg = sum(vals) / len(vals)
        self.dmm_tiles["avg"].set("%.5g" % avg, u)
        sig = math.sqrt(sum((v - avg) ** 2 for v in vals) / (len(vals) - 1)) if len(vals) > 1 else 0.0
        self.dmm_tiles["sigma"].set("%.3g" % sig, u)
        self.dmm_tiles["n"].set("%d" % len(vals))
        self.dmm_graph.set_points(self.dmm_hist)

    def tol_changed(self, *_):
        lo, hi = self.tol_low.value(), self.tol_high.value()
        self.tol.low, self.tol.high = min(lo, hi), max(lo, hi)
        self.tol.reset()
        self.settings.setValue("dmm/tol_low", lo)
        self.settings.setValue("dmm/tol_high", hi)
        self.tol_verdict.setText(tr("чекаю на вимір…") if self.tol_on.isChecked() else "")
        self.tol_verdict.setStyleSheet("color:%s;" % T.MUTED)

    def tol_check(self, value, unit, now):
        v, base = dmm_stats.to_base(value, unit)
        if base != self.tol_base_unit:                     # інша величина - лічильники з нуля
            self.tol_base_unit = base
            self.tol_unit.setText(tr(base))
            self.tol.reset()
        ok, beep = self.tol.check(v, now)
        self.tol_verdict.setText(tr("%s   поза: %d з %d") % (tr("✔ У ДОПУСКУ") if ok else tr("✘ ПОЗА ДОПУСКОМ"),
                                                        self.tol.outside, self.tol.checked))
        self.tol_verdict.setStyleSheet("color:%s;" % (T.GOOD if ok else T.BAD))
        if beep and self.tol_beep.isChecked():
            QApplication.beep()
        return ok

    def on_dmm_rel(self, on):
        self.dmm_rel_zero = None
        self.dmm_clear()

    def dmm_clear(self):
        self.dmm_hist = []
        self.dmm_t0 = None
        for t in self.dmm_tiles.values():
            t.set("---")
        self.dmm_graph.set_points([])

    def dmm_save(self):
        if not self.dmm_rec:
            QMessageBox.information(self, tr("Мультиметр"), tr("Запис порожній - натисни «Почати запис»."))
            return
        path = self.save_path(tr("Зберегти запис мультиметра"), tr("мультиметр-%s.csv") % time.strftime("%Y%m%d-%H%M%S"),
                              "CSV (*.csv)")
        if not path:
            return
        try:
            out = dmm_stats.write_log(path, self.dmm_rec, self.dmm_rec_limits)
        except OSError as e:
            QMessageBox.warning(self, tr("Помилка"), str(e))
            return
        extra = ""
        if out:
            n_out = sum(1 for r in self.dmm_rec if r[5] is False)
            extra = tr("; поза допуском %d - окремо в %s") % (n_out, os.path.basename(out))
        self.notify(tr("Збережено %d вимірів: %s%s") % (len(self.dmm_rec), path, extra), saved=path)

    def on_screen(self, data):
        img = QImage(data, link.SCREEN_W, link.SCREEN_H, link.SCREEN_W * 2,
                     QImage.Format.Format_RGB16).copy()
        self.last_screen = img
        self.show_screen()
        if self.worker:
            ms = self.worker.last_frame_ms
            self.frame_lbl.setText(tr("кадр %d мс") % ms)
            self.status_line.set_part(self.status_line.frame, tr("Кадр %d мс") % ms)
            self.status_line.set_part(self.status_line.errors, tr("Збоїв %d") % self.worker.total_errors,
                                      T.BAD if self.worker.total_errors else None)

    def take_shot(self):
        if not (self.worker and self.upstream):
            return
        self.shot_btn.setEnabled(False)
        self.frame_lbl.setText(tr("знімок…"))
        w = self.worker

        def job(dev):
            disks = arb_wave.find_device_disks()
            before = upstream_link.shot_files(disks)
            err = dev.shot()
            path = None
            if not err:
                end = time.monotonic() + 4.0              # ОС бачить новий файл не одразу
                while path is None and time.monotonic() < end:
                    after = upstream_link.shot_files(arb_wave.find_device_disks())
                    new = [p for p, size in after.items() if before.get(p) != size and size > 66]
                    if new:
                        path = max(new)
                    else:
                        time.sleep(0.3)
            w.shot.emit({"err": err, "path": path, "disks": disks})

        w.submit(job)

    def on_shot(self, r):
        self.shot_btn.setEnabled(True)
        if r["err"]:
            self.frame_lbl.setText("")
            self.status_line.showMessage(tr("Знімок не зроблено: %s") % r["err"], 8000)
            return
        img = QImage(r["path"]) if r["path"] else QImage()
        if img.isNull():
            self.frame_lbl.setText(tr("збережено на приладі"))
            self.status_line.showMessage(
                tr("Прилад зберіг знімок IMG_NN.BMP на своєму диску, але програма його не бачить%s. "
                "Відкрий диск приладу (можливо, після перепідключення USB).") %
                ("" if r["disks"] else tr(": диск приладу не змонтовано")), 12000)
            return
        self.last_screen = img.convertToFormat(QImage.Format.Format_RGB16)
        self.show_screen()
        self.frame_lbl.setText(os.path.basename(r["path"]))
        self.status_line.showMessage(tr("Знімок: %s") % r["path"], 8000)

    def show_screen(self):
        img = getattr(self, "last_screen", None)
        if img is None:
            return
        size = self.screen_lbl.size()
        k = min(size.width() / link.SCREEN_W, size.height() / link.SCREEN_H)
        if k >= 1:
            k = int(k)                              # ціле збільшення - чіткі пікселі, як на приладі
        w, h = max(int(link.SCREEN_W * k), 1), max(int(link.SCREEN_H * k), 1)
        self.screen_lbl.setPixmap(QPixmap.fromImage(img).scaled(
            w, h, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.FastTransformation))
        self.scale_lbl.setText(tr("LCD 320×240 · збільшення ×%s · без згладжування") % (("%d" % k) if k >= 1 else "%.2f" % k))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.apply_compact(self.width() < COMPACT_WIDTH or self.height() < COMPACT_HEIGHT)
        QTimer.singleShot(0, self.show_screen)          # після того, як розкладка змінить розмір дзеркала

    def on_mode(self, idx):
        if self.worker:
            self.worker.submit(lambda dev, m=idx: dev.set_dmm_mode(m))

    LONG_KEYS = ("MOVE", "F2", "F3", "F4", "AUTO", "SAVE", "CH1")

    def press(self, name, long=None):
        if long is None:
            long = bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier)
        if long and name in self.LONG_KEYS:
            name += "_LONG"
        self.set_last_key(tr("%s (з ПК)") % name)
        if not self.worker:
            return
        self.worker.submit(lambda dev, n=name: dev.key(n))

    def closeEvent(self, e):
        QApplication.instance().removeEventFilter(self.key_filter)
        self.disconnect_dev()
        if self.bode_win:
            self.bode_win.close()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    T.setup_fonts()
    w = Main()
    w.resize(1366, 768)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
