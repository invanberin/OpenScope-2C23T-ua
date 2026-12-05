"""Вікно АЧХ (діаграма Боде): налаштування розгортки частоти, графіки підсилення й фази, CSV і PNG.

Вимірювання йде в потоці зв'язку з приладом (Worker) як одне довге завдання: для кожної частоти генератор
(синус) → осцилограф (CH1 - вхід схеми, CH2 - вихід) → bode.point(). Логіка без Qt - у bode.py.
"""
from i18n import tr
import math
import os
import time

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QColor, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (QDoubleSpinBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSpinBox,
                             QVBoxLayout, QWidget)

import bode as B
import openscope_link as link
import theme as T


class BodePlot(QWidget):
    """Два графіки один під одним: підсилення, дБ і фаза, градуси; частота - логарифмічна шкала."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(520, 360)
        self.points = []
        self.f_range = (10.0, 100000.0)

    def set_points(self, points, f_range=None):
        self.points = points
        if f_range:
            self.f_range = f_range
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(T.CANVAS))
        W, H = self.width(), self.height()
        left, right, top, gap, bottom = 58, 14, 10, 26, 26
        ph = (H - top - gap - bottom) / 2
        f0, f1 = self.f_range
        lf0, lf1 = math.log10(f0), math.log10(max(f1, f0 * 1.01))
        gw = W - left - right

        def x_of(f):
            return left + gw * (math.log10(f) - lf0) / (lf1 - lf0)

        pts = [q for q in self.points if q["gain_db"] is not None]
        gains = [q["gain_db"] for q in pts]
        g_hi = max([0.0] + gains)
        g_lo = min([-40.0] + gains)
        g_hi = math.ceil(g_hi / 10) * 10
        g_lo = math.floor(g_lo / 10) * 10
        panes = [(top, g_lo, g_hi, 10 if g_hi - g_lo <= 60 else 20, tr("дБ"), T.CH[1], "gain_db"),
                 (top + ph + gap, -180.0, 180.0, 45, "°", T.MATH, "phase_deg")]
        p.setFont(T.mono(9))
        fm = p.fontMetrics()
        for y0, lo, hi, step, unit, color, key in panes:
            p.setPen(QPen(QColor(T.GRID), 1))
            p.drawRect(int(left), int(y0), int(gw), int(ph))
            # частота: декади й проміжні 2, 5
            d = math.floor(lf0)
            while d <= lf1:
                for m in (1, 2, 5):
                    f = m * 10 ** d
                    if f0 <= f <= f1:
                        x = x_of(f)
                        p.setPen(QPen(QColor(T.GRID_MID if m == 1 else T.GRID), 1,
                                      Qt.PenStyle.SolidLine if m == 1 else Qt.PenStyle.DotLine))
                        p.drawLine(int(x), int(y0), int(x), int(y0 + ph))
                        if y0 > top and m in (1, 2, 5):
                            p.setPen(QColor(T.MUTED))
                            txt = " ".join(T.si(f, tr("Гц"), 3))
                            p.drawText(int(x - fm.horizontalAdvance(txt) / 2), int(y0 + ph + 14), txt)
                d += 1
            v = lo
            while v <= hi + 1e-9:
                y = y0 + ph * (hi - v) / (hi - lo)
                p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine))
                p.drawLine(int(left), int(y), int(left + gw), int(y))
                p.setPen(QColor(T.MUTED))
                p.drawText(4, int(y + 4), "%+g %s" % (v, unit) if v else "0 %s" % unit)
                v += step
            vals = [(x_of(q["freq"]), q[key]) for q in pts if q[key] is not None]
            if vals:
                path = QPainterPath()
                for k, (x, val) in enumerate(vals):
                    y = y0 + ph * (hi - min(max(val, lo), hi)) / (hi - lo)
                    if k:
                        path.lineTo(x, y)
                    else:
                        path.moveTo(x, y)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                p.setPen(QPen(QColor(color), 1.8))
                p.drawPath(path)
                p.setBrush(QColor(color))
                for x, val in vals:
                    y = y0 + ph * (hi - min(max(val, lo), hi)) / (hi - lo)
                    p.drawEllipse(QRectF(x - 2.5, y - 2.5, 5, 5))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            p.setPen(QColor(color))
            p.setFont(T.mono(10, True))
            p.drawText(int(left + 8), int(y0 + 16), tr("Підсилення CH2/CH1") if key == "gain_db" else tr("Фаза CH2 − CH1"))
            p.setFont(T.mono(9))
        fc = B.corner(pts)
        if fc:
            x = x_of(fc)
            p.setPen(QPen(QColor(T.WARN), 1, Qt.PenStyle.DashLine))
            p.drawLine(int(x), int(top), int(x), int(top + ph))
            p.setPen(QColor(T.WARN))
            p.setFont(T.mono(10, True))
            p.drawText(int(min(x + 6, W - 150)), int(top + ph - 8), tr("−3 дБ: %s") % " ".join(T.si(fc, tr("Гц"), 3)))
        if not self.points:
            p.setPen(QColor(T.MUTED))
            p.setFont(T.sans(12))
            p.drawText(QRectF(left, top, gw, ph), Qt.AlignmentFlag.AlignCenter,
                       tr("Вихід генератора → вхід схеми і CH1, вихід схеми → CH2. Потім «Почати»."))


class BodeWindow(QWidget):
    """Окреме вікно АЧХ. main - головне вікно (worker, settings, notify)."""

    def __init__(self, main):
        super().__init__(None, Qt.WindowType.Window)
        self.main = main
        self.setWindowTitle(tr("АЧХ (діаграма Боде) - 2C23T Control"))
        self.setStyleSheet(T.stylesheet())
        self.resize(900, 620)
        self.points = []
        self.running = False
        self.flag = [False]      # [зупинити] - свій для кожного проходу, щоб старий прохід не ожив від нового
        self.last_error = None
        v = QVBoxLayout(self)
        v.setContentsMargins(8, 8, 8, 8)
        st = main.settings

        def num(key, default):
            try:
                return float(st.value("bode/" + key, default))
            except (TypeError, ValueError):
                return default

        self.f_start = QSpinBox()
        self.f_stop = QSpinBox()
        for w, val in ((self.f_start, num("start", 100)), (self.f_stop, num("stop", 100000))):
            w.setRange(1, 2000000)
            w.setSuffix(tr(" Гц"))
            w.setValue(int(val))
        self.per_dec = QSpinBox()
        self.per_dec.setRange(2, 30)
        self.per_dec.setValue(int(num("per_decade", 8)))
        self.per_dec.setSuffix(tr(" точок/декаду"))
        self.amp = QDoubleSpinBox()
        self.amp.setRange(0.1, 3.3)
        self.amp.setSingleStep(0.1)
        self.amp.setDecimals(1)
        self.amp.setValue(num("amp", 2.0))
        self.amp.setSuffix(tr(" В"))
        self.amp.setToolTip(tr("Амплітуда генератора (розмах від 0). Для підсилювачів - менша, щоб вихід не обмежувався"))
        self.go_btn = QPushButton(tr("▶ Почати"))
        self.go_btn.setObjectName("Connect")
        self.go_btn.clicked.connect(self.start_stop)
        self.csv_btn = QPushButton("CSV…")
        self.csv_btn.clicked.connect(self.save_csv)
        self.png_btn = QPushButton("PNG…")
        self.png_btn.clicked.connect(self.save_png)
        row = QHBoxLayout()
        for w in (T.muted(tr("від")), self.f_start, T.muted(tr("до")), self.f_stop, self.per_dec, T.muted(tr("амплітуда")),
                  self.amp, self.go_btn):
            row.addWidget(w)
        row.addStretch(1)
        row.addWidget(self.csv_btn)
        row.addWidget(self.png_btn)
        v.addLayout(row)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.info.setStyleSheet("font-family:'%s'; font-size:12px; color:%s;" % (T.MONO, T.TEXT))
        v.addWidget(self.info)
        self.plot = BodePlot()
        v.addWidget(self.plot, 1)
        v.addWidget(T.muted(tr("Прилад сам перемикається між генератором і осцилографом для кожної частоти (~3-4 с на "
                            "точку) і підбирає В/под каналів. Генератор дає синус від 0 до амплітуди - постійна "
                            "складова не заважає: на час вимірювання обидва канали в режимі AC (на десятках Гц "
                            "вхід AC сам трохи послаблює сигнал - на обох каналах однаково, не перевірено). "
                            "Межа зверху - частота генератора приладу й ~50 Мвиб/с АЦП. Налаштування осцилографа "
                            "після вимірювання повертаються. На приладі не перевірено."), True))
        for w in (self.f_start, self.f_stop, self.per_dec, self.amp):
            w.valueChanged.connect(self.update_plan)
        self.update_plan()
        self.update_buttons()

    def freqs(self):
        return B.frequencies(self.f_start.value(), self.f_stop.value(), self.per_dec.value())

    def update_plan(self, *_):
        fs = self.freqs()
        bad = [f for f in fs if B.pick_timebase(f)[0] is None]
        txt = tr("%d частот, орієнтовно %d с.") % (len(fs), len(fs) * 4)
        if bad:
            txt += tr(" Завеликі для осцилографа (буде пропущено): від %s.") % " ".join(T.si(bad[0], tr("Гц"), 3))
        if not self.running:
            self.info.setText(txt)
        st = self.main.settings
        for key, w in (("start", self.f_start), ("stop", self.f_stop), ("per_decade", self.per_dec), ("amp", self.amp)):
            st.setValue("bode/" + key, w.value())

    def update_buttons(self):
        self.go_btn.setText(tr("■ Зупинити") if self.running else tr("▶ Почати"))
        for w in (self.f_start, self.f_stop, self.per_dec, self.amp):
            w.setEnabled(not self.running)
        self.csv_btn.setEnabled(bool(self.points) and not self.running)
        self.png_btn.setEnabled(bool(self.points))

    def start_stop(self):
        if self.running:
            self.flag[0] = True
            self.info.setText(tr("Зупиняю після поточної частоти…"))
            return
        w = self.main.worker
        if not w:
            QMessageBox.information(self, tr("АЧХ"), tr("Спершу підключіться до приладу."))
            return
        if self.main.dev_info.get("protocol") == "upstream":
            QMessageBox.information(self, tr("АЧХ"), tr("З прошивкою upstream АЧХ недоступна: потрібні повний буфер і "
                                                 "налаштування осцилографа з ПК (прошивка u17 або u2.0)."))
            return
        fs = self.freqs()
        self.points = []
        self.plot.set_points([], (fs[0], fs[-1]))
        self.running, self.last_error = True, None
        self.flag = flag = [False]
        self.update_buttons()
        amp = self.amp.value()
        w.submit(lambda dev: self.job(dev, w, fs, amp, flag))

    # ------------------------------------------------------------ у потоці Worker
    @staticmethod
    def _wait(flag, seconds):
        """Пауза, яку перериває «Зупинити» / від'єднання (на низьких частотах кадр - секунди). True - зупинено."""
        end = time.monotonic() + seconds
        while not flag[0]:
            left = end - time.monotonic()
            if left <= 0:
                return False
            time.sleep(min(0.1, left))
        return True

    def job(self, dev, worker, fs, amp, flag=None):
        emit = worker.bode.emit
        flag = flag if flag is not None else [False]
        wait = BodeWindow._wait
        try:
            waves = {n.upper(): i for i, n in dev.gen_waves()}
            sine = waves.get("SINE", 0)
            saved = dev.scope_cfg()["v"]
            v = list(saved)
            v[1], v[2], v[3] = 0, 1, 0                  # AUTO, тригер CH1, фронт
            v[6], v[11] = 1, 1                          # обидва канали
            v[9], v[14] = 0, 0                          # AC: зсув генератора 0...амплітуда не заважає дрібній В/под
            v[4] = 128                                  # рівень тригера - нуль
            for n, f in enumerate(fs):
                if flag[0]:
                    break
                tb, _spp = B.pick_timebase(f)
                if tb is None:
                    emit({"skip": f, "n": n, "total": len(fs), "why": tr("завелика частота для осцилографа")})
                    continue
                dev.key("F3_LONG")
                wait(flag, 0.8)
                dev.set_gen(True, sine, f, 50, amp)
                wait(flag, 0.3)
                dev.key("F2_LONG")
                if wait(flag, 0.9):
                    break
                v[0] = tb
                frame_s = 2048 * B.sample_ns(tb) * 1e-9
                pt, a = None, None
                locked = set()                          # канал, що зашкалив після зменшення В/под - більше не чіпати
                lowered = set()
                for _attempt in range(6):
                    dev.set_scope_cfg(v)
                    if wait(flag, 0.4 + 2.5 * frame_s):
                        break
                    a = dev.scope_all()
                    change = False
                    for i, idx in ((0, 8), (1, 13)):
                        c = a["channels"][i]
                        if not c["volts"] or i in locked:
                            continue
                        clipped = c.get("dev_min", 128) <= 2 or c.get("dev_max", 128) >= 253
                        j = B.better_vdiv(v[idx], c["vdiv_mv"], min(c["volts"]), max(c["volts"]), clipped)
                        if j is not None and j != v[idx]:
                            if j > v[idx] and i in lowered:
                                locked.add(i)
                            if j < v[idx]:
                                lowered.add(i)
                            v[idx] = j
                            change = True
                    if not change and a["channels"][0]["volts"] and a["channels"][1]["volts"]:
                        pt = B.point(a["channels"][0]["volts"], a["channels"][1]["volts"], a["period_ns"], f)
                        break
                if flag[0]:
                    break
                clipped = [k + 1 for k, c in enumerate(a["channels"] if a else [])
                           if c.get("dev_min", 128) <= 2 or c.get("dev_max", 128) >= 253]
                if pt and clipped:              # найбільша В/под або канал заблоковано, а сигнал усе ще за межами
                    emit({"skip": f, "n": n, "total": len(fs),
                          "why": tr("сигнал зашкалює на CH%s - зменште амплітуду") % "+CH".join(map(str, clipped))})
                    continue
                emit({"point": pt, "f": f, "n": n, "total": len(fs)} if pt else
                     {"skip": f, "n": n, "total": len(fs), "why": tr("не вдалося підібрати В/под або немає даних каналів")})
        except Exception as e:                       # noqa: BLE001
            emit({"error": str(e)})
        finally:
            try:
                dev.key("F3_LONG")
                time.sleep(0.8)
                dev.set_gen(False, 0, 1000, 50, amp)
                dev.key("F2_LONG")
                time.sleep(0.9)
                dev.set_scope_cfg(saved)
            except Exception:                        # noqa: BLE001
                pass
            emit({"done": True, "stopped": flag[0]})

    # ------------------------------------------------------------ у потоці GUI
    def on_event(self, e):
        if "point" in e:
            self.points.append(e["point"])
            self.plot.set_points(self.points)
            q = e["point"]
            self.info.setText(tr("%d / %d: %s - %+.2f дБ, %+.1f°") % (
                e["n"] + 1, e["total"], " ".join(T.si(q["freq"], tr("Гц"), 4)), q["gain_db"] or 0, q["phase_deg"] or 0))
        elif "skip" in e:
            self.info.setText(tr("%d / %d: %s пропущено - %s") % (e["n"] + 1, e["total"],
                                                             " ".join(T.si(e["skip"], tr("Гц"), 3)), e["why"]))
        elif "error" in e:
            self.last_error = e["error"]
            self.info.setText(tr("Помилка: ") + e["error"])
        elif "done" in e:
            self.running = False
            fc = B.corner(self.points)
            if self.last_error:
                head = tr("Перервано помилкою: %s. Точок: %d") % (self.last_error, len(self.points))
            elif e.get("stopped"):
                head = tr("Зупинено: %d точок") % len(self.points)
            else:
                head = tr("Готово: %d точок") % len(self.points)
            self.info.setText(head + ((tr(", −3 дБ на %s") % " ".join(T.si(fc, tr("Гц"), 3))) if fc else "") +
                              tr(". Генератор вимкнено, налаштування осцилографа повернуто."))
            self.update_buttons()
        if "point" in e or "skip" in e:
            self.update_buttons()

    def stop_now(self):
        """Від'єднання від приладу посеред вимірювання."""
        self.flag[0] = True
        if self.running:
            self.running = False
            self.update_buttons()

    def save_csv(self):
        path = self.main.save_path(tr("Зберегти АЧХ"), tr("АЧХ-%s.csv") % time.strftime("%Y%m%d-%H%M%S"), "CSV (*.csv)")
        if path:
            try:
                B.save_csv(path, self.points, "amplitude %.1f V" % self.amp.value())
            except OSError as e:
                QMessageBox.warning(self, tr("Помилка"), str(e))
                return
            self.main.notify(tr("Збережено АЧХ: ") + path, saved=path)

    def save_png(self):
        path = self.main.save_path(tr("Зберегти графік АЧХ"), tr("АЧХ-%s.png") % time.strftime("%Y%m%d-%H%M%S"),
                                   "PNG (*.png)")
        if path and self.plot.grab().save(path):
            self.main.notify(tr("Збережено графік АЧХ: ") + path, saved=os.path.abspath(path))
