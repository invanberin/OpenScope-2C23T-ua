"""Вікно «Редактор довільної форми»: малювання мишею, готові форми, правки, CSV і запис на диск приладу."""
from i18n import tr
import os

from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPen, QShortcut
from PyQt6.QtWidgets import (QComboBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                             QListWidget, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget)

import arb_wave as A
import theme as T

UNDO_DEPTH = 50


class ArbCanvas(QWidget):
    """Один період форми. Ліва кнопка миші малює, права показує значення під курсором."""
    edited = pyqtSignal()          # після кожного штриха
    stroke_started = pyqtSignal()  # перед штрихом - для «Скасувати»

    PAD_L, PAD_R, PAD_T, PAD_B = 44, 10, 10, 22

    def __init__(self):
        super().__init__()
        self.setMinimumSize(340, 220)
        self.setMouseTracking(True)
        self.values = A.preset("sine", 256)
        self.last = None
        self.hover = None
        self.show_device = True

    def set_values(self, v):
        self.values = list(v)
        self.update()

    def plot_rect(self):
        return QRectF(self.PAD_L, self.PAD_T, max(self.width() - self.PAD_L - self.PAD_R, 10),
                      max(self.height() - self.PAD_T - self.PAD_B, 10))

    def to_point(self, pos):
        r = self.plot_rect()
        n = len(self.values)
        i = int((pos.x() - r.left()) / r.width() * n)
        y = 1.0 - (pos.y() - r.top()) / r.height()
        return min(max(i, 0), n - 1), min(max(y, 0.0), 1.0)

    def mousePressEvent(self, e):
        if e.button() != Qt.MouseButton.LeftButton or not self.values:
            return
        self.stroke_started.emit()
        i, y = self.to_point(e.position())
        self.values = A.draw_segment(self.values, i, y, i, y)
        self.last = (i, y)
        self.update()

    def mouseMoveEvent(self, e):
        if not self.values:
            return
        i, y = self.to_point(e.position())
        self.hover = (i, y)
        if self.last is not None and e.buttons() & Qt.MouseButton.LeftButton:
            self.values = A.draw_segment(self.values, self.last[0], self.last[1], i, y)
            self.last = (i, y)
        self.update()

    def mouseReleaseEvent(self, e):
        if self.last is not None:
            self.last = None
            self.edited.emit()

    def leaveEvent(self, _):
        self.hover = None
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(T.CANVAS))
        r = self.plot_rect()
        p.setFont(T.mono(9))
        for j in range(5):                      # 0, 64, 128, 191, 255
            y = r.bottom() - r.height() * j / 4
            p.setPen(QPen(QColor(T.GRID_MID if j == 2 else T.GRID), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(QColor(T.FAINT))
            p.drawText(QRectF(0, y - 8, self.PAD_L - 6, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                       str(round(255 * j / 4)))
        for k in range(1, 8):
            x = r.left() + r.width() * k / 8
            p.setPen(QPen(QColor(T.GRID), 1, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(x, r.top()), QPointF(x, r.bottom()))
        p.setPen(QPen(QColor(T.BORDER), 1))
        p.drawRect(r)
        n = len(self.values)
        p.setPen(QColor(T.FAINT))
        p.drawText(QRectF(r.left(), r.bottom() + 2, r.width(), 18), Qt.AlignmentFlag.AlignLeft, "0")
        p.drawText(QRectF(r.left(), r.bottom() + 2, r.width(), 18), Qt.AlignmentFlag.AlignRight,
                   tr("%d точок = 1 період") % n)
        if not n:
            return
        color = QColor(T.MODE["gen"])
        if self.show_device:                    # що прилад реально видасть: 2048 точок, кроки по 1/255
            out = A.device_output(A.to_bytes(self.values))
            path = QPainterPath()
            step = max(1, len(out) // int(max(r.width(), 1)))
            for k in range(0, len(out), step):
                pt = QPointF(r.left() + r.width() * k / len(out), r.bottom() - r.height() * out[k] / 255)
                path.lineTo(pt) if k else path.moveTo(pt)
            p.setPen(QPen(QColor(T.FAINT), 1))
            p.drawPath(path)
        path = QPainterPath()
        for i, v in enumerate(self.values):
            x = r.left() + r.width() * (i + 0.5) / n
            y = r.bottom() - r.height() * min(max(v, 0.0), 1.0)
            path.lineTo(x, y) if i else path.moveTo(x, y)
        p.setPen(QPen(color, 2))
        p.drawPath(path)
        if n <= 128:
            p.setBrush(color)
            p.setPen(Qt.PenStyle.NoPen)
            for i, v in enumerate(self.values):
                p.drawEllipse(QPointF(r.left() + r.width() * (i + 0.5) / n, r.bottom() - r.height() * v), 2.2, 2.2)
        if self.hover is not None:
            i, y = self.hover
            p.setPen(QColor(T.TEXT_BRIGHT))
            p.setFont(T.mono(10, True))
            p.drawText(QRectF(r.left() + 6, r.top() + 4, r.width() - 12, 18), Qt.AlignmentFlag.AlignRight,
                       tr("точка %d: %d   (курсор %d)") % (i, A.to_bytes([self.values[i]])[0], round(y * 255)))


class ArbEditor(QDialog):
    """Окреме вікно; settings - QSettings головного вікна (ключі arb/*)."""

    def __init__(self, parent=None, settings=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Редактор довільної форми генератора"))
        self.resize(1080, 640)
        self.settings = settings
        self.undo, self.redo = [], []
        purple = T.MODE["gen"]
        root = QHBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        # --- ліва колонка: готові форми і правки
        left = QVBoxLayout()
        left.setSpacing(8)
        pf, pv = T.panel(tr("Готова форма"), purple)
        self.preset = QComboBox()
        for key, (label, _) in A.PRESETS.items():
            self.preset.addItem(label, key)
        self.preset.currentIndexChanged.connect(self.rebuild_params)
        pv.addWidget(self.preset)
        self.params_grid = QGridLayout()
        self.params_grid.setHorizontalSpacing(8)
        pv.addLayout(self.params_grid)
        self.param_boxes = {}
        row = QHBoxLayout()
        row.addWidget(T.field_label(tr("Точок")))
        self.points = QSpinBox()
        self.points.setRange(2, A.MAX_SAMPLES)
        self.points.setValue(256)
        self.points.setToolTip(tr("Від 2 до 2048. Прилад розтягує форму на 2048 точок лінійною інтерполяцією."))
        row.addWidget(self.points, 1)
        pv.addLayout(row)
        b = QPushButton(tr("Створити форму"))
        b.clicked.connect(self.make_preset)
        pv.addWidget(b)
        b = QPushButton(tr("Перерахувати на N точок"))
        b.clicked.connect(lambda: self.apply(lambda v: A.resample(v, self.points.value())))
        pv.addWidget(b)
        left.addWidget(pf)

        ef, ev = T.panel(tr("Правки"), purple)
        grid = QGridLayout()
        grid.setSpacing(4)
        ops = ((tr("Згладити"), lambda v: A.smooth(v, max(1, len(v) // 128))),
               (tr("Розтягнути"), A.normalize),
               (tr("Інвертувати"), A.invert),
               (tr("Обернути в часі"), A.mirror),
               (tr("Зсув ←"), lambda v: A.shift(v, -max(1, len(v) // 32))),
               (tr("Зсув →"), lambda v: A.shift(v, max(1, len(v) // 32))))
        for k, (text, fn) in enumerate(ops):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, fn=fn: self.apply(fn))
            grid.addWidget(b, k // 2, k % 2)
        self.b_undo = QPushButton(tr("Скасувати"))
        self.b_undo.clicked.connect(self.do_undo)
        self.b_redo = QPushButton(tr("Повторити"))
        self.b_redo.clicked.connect(self.do_redo)
        grid.addWidget(self.b_undo, 3, 0)
        grid.addWidget(self.b_redo, 3, 1)
        ev.addLayout(grid)
        ev.addWidget(T.muted(tr("Малюйте лівою кнопкою миші прямо на графіку. Ctrl+Z / Ctrl+Y."), True))
        left.addWidget(ef)

        ff, fv = T.panel(tr("Файл на комп'ютері"), purple)
        row = QHBoxLayout()
        b = QPushButton(tr("Відкрити…"))
        b.clicked.connect(self.open_csv)
        row.addWidget(b)
        b = QPushButton(tr("Зберегти…"))
        b.clicked.connect(self.save_csv)
        row.addWidget(b)
        fv.addLayout(row)
        fv.addWidget(T.muted(tr("Відкриває і чужі CSV (дробові, від'ємні, кілька стовпців): береться останній "
                             "стовпець і розтягується на 0…255."), True))
        left.addWidget(ff)
        left.addStretch(1)
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(280)
        root.addWidget(lw)

        # --- середина: графік
        mid = QVBoxLayout()
        gf, gv = T.panel(tr("Один період"), purple)
        self.canvas = ArbCanvas()
        self.canvas.stroke_started.connect(self.push_undo)
        self.canvas.edited.connect(self.refresh)
        gv.addWidget(self.canvas, 1)
        self.info = T.muted("")
        gv.addWidget(self.info)
        gv.addWidget(T.muted(tr("Яскрава лінія - ваші точки; тьмяна - що видасть прилад (2048 точок, рівні 0…255)."),
                             True))
        mid.addWidget(gf, 1)
        root.addLayout(mid, 1)

        # --- права колонка: диск приладу
        right = QVBoxLayout()
        df, dv = T.panel(tr("Диск приладу"), purple)
        row = QHBoxLayout()
        self.disk = QComboBox()
        self.disk.setEditable(True)
        self.disk.setToolTip(tr("Корінь USB-диска приладу (режим USB ДИСК або ДИСК+COM)"))
        self.disk.currentTextChanged.connect(self.refresh_disk)
        row.addWidget(self.disk, 1)
        b = QPushButton("…")
        b.setToolTip(tr("Вибрати теку диска"))
        b.setFixedWidth(32)
        b.clicked.connect(self.pick_disk)
        row.addWidget(b)
        b = QPushButton("⟳")
        b.setToolTip(tr("Знайти диск знову"))
        b.setFixedWidth(32)
        b.clicked.connect(self.find_disks)
        row.addWidget(b)
        dv.addLayout(row)
        self.disk_files = QListWidget()
        self.disk_files.setMaximumHeight(170)
        self.disk_files.itemDoubleClicked.connect(self.load_from_disk)
        self.disk_files.setToolTip(tr("Подвійне клацання - відкрити файл з приладу в редакторі"))
        dv.addWidget(self.disk_files)
        self.disk_note = T.muted("", True)
        dv.addWidget(self.disk_note)
        row = QHBoxLayout()
        row.addWidget(T.field_label(tr("Ім'я")))
        self.name = QLineEdit()
        self.name.setMaxLength(8)
        self.name.setPlaceholderText(tr("до 8 символів"))
        self.name.textChanged.connect(self.check_ready)
        row.addWidget(self.name, 1)
        row.addWidget(QLabel(".csv"))
        dv.addLayout(row)
        self.b_write = QPushButton(tr("Записати на прилад"))
        self.b_write.setMinimumHeight(44)
        self.b_write.setStyleSheet("QPushButton { font-size:15px; font-weight:bold; }")
        self.b_write.clicked.connect(self.write_device)
        dv.addWidget(self.b_write)
        self.status = T.muted("", True)
        dv.addWidget(self.status)
        dv.addWidget(T.muted(
            tr("Далі на приладі: Генератор → форма ARBITRARY, стрілками вгору/вниз вибрати файл. Прилад "
            "перечитує диск, коли вибирають ARBITRARY.\n\n"
            "Обмеження прошивки: корінь диска, ім'я до 8 символів, до 8 файлів CSV. Диск, який "
            "форматує ПК, зазвичай FAT12 - його читає лише прошивка u2.0 (на основі v2026.12.4); у u16/u17 "
            "читання FAT12 немає. На приладі редактор ще не перевірено."), True))
        dv.addStretch(1)
        rw = QWidget()
        rw.setLayout(right)
        right.addWidget(df)
        rw.setFixedWidth(280)
        root.addWidget(rw)

        QShortcut(QKeySequence.StandardKey.Undo, self, self.do_undo)
        QShortcut(QKeySequence.StandardKey.Redo, self, self.do_redo)
        QShortcut(QKeySequence("Ctrl+Y"), self, self.do_redo)

        self.rebuild_params()
        last = self.get("arb/name", "")
        self.name.setText(last)
        self.find_disks()
        self.refresh()

    # --- налаштування
    def get(self, key, default):
        return self.settings.value(key, default) if self.settings is not None else default

    def put(self, key, value):
        if self.settings is not None:
            self.settings.setValue(key, value)

    # --- готові форми
    def rebuild_params(self):
        while self.params_grid.count():
            w = self.params_grid.takeAt(0).widget()
            if w:
                w.deleteLater()
        self.param_boxes = {}
        key = self.preset.currentData()
        for r, (pk, (label, lo, hi, default)) in enumerate(A.PRESETS[key][1].items()):
            self.params_grid.addWidget(T.field_label(label), r, 0)
            sb = QSpinBox()
            sb.setRange(lo, hi)
            sb.setValue(default)
            self.params_grid.addWidget(sb, r, 1)
            self.param_boxes[pk] = sb

    def make_preset(self):
        key = self.preset.currentData()
        params = {k: sb.value() for k, sb in self.param_boxes.items()}
        self.push_undo()
        self.canvas.set_values(A.preset(key, self.points.value(), **params))
        if not self.name.text():
            self.name.setText(key.replace("_", "")[:8].upper())
        self.refresh()

    # --- правки і скасування
    def push_undo(self):
        self.undo.append(list(self.canvas.values))
        del self.undo[:-UNDO_DEPTH]
        self.redo.clear()
        self.check_ready()

    def apply(self, fn):
        if not self.canvas.values:
            return
        self.push_undo()
        self.canvas.set_values(A.clamp01(fn(self.canvas.values)))
        self.refresh()

    def do_undo(self):
        if self.undo:
            self.redo.append(list(self.canvas.values))
            self.canvas.set_values(self.undo.pop())
            self.refresh()

    def do_redo(self):
        if self.redo:
            self.undo.append(list(self.canvas.values))
            self.canvas.set_values(self.redo.pop())
            self.refresh()

    def refresh(self):
        s = A.stats(self.canvas.values)
        if s["n"]:
            self.info.setText(tr("%d точок, рівні %d…%d з 0…255%s") % (
                s["n"], s["min"], s["max"], tr("  - пласка лінія") if s["flat"] else ""))
        self.points.blockSignals(True)
        self.points.setValue(max(2, s["n"]))
        self.points.blockSignals(False)
        self.check_ready()

    # --- файли на комп'ютері
    def open_csv(self):
        path, _ = QFileDialog.getOpenFileName(self, tr("Відкрити CSV"), self.get("arb/dir", ""),
                                              tr("CSV і текст (*.csv *.txt);;Усі файли (*)"))
        if path:
            self.load_path(path)

    def load_path(self, path):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                v, note = A.import_text(f.read())
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, tr("Не вдалося відкрити"), "%s\n\n%s" % (path, e))
            return
        self.push_undo()
        self.canvas.set_values(v)
        self.put("arb/dir", os.path.dirname(path))
        stem = os.path.splitext(os.path.basename(path))[0]
        if not A.check_name(stem):
            self.name.setText(stem)
        self.status.setText(tr("Відкрито %s: %s") % (os.path.basename(path), note))
        self.refresh()

    def save_csv(self):
        start = os.path.join(self.get("arb/dir", ""), (self.name.text() or "wave") + ".csv")
        path, _ = QFileDialog.getSaveFileName(self, tr("Зберегти CSV"), start, "CSV (*.csv)")
        if not path:
            return
        try:
            with open(path, "w", encoding="ascii", newline="\n") as f:
                f.write(A.csv_text(self.canvas.values))
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, tr("Не вдалося зберегти"), str(e))
            return
        self.put("arb/dir", os.path.dirname(path))
        self.status.setText(tr("Збережено: %s") % path)

    # --- диск приладу
    def find_disks(self):
        current = self.disk.currentText() or self.get("arb/disk", "")
        found = A.find_device_disks()
        self.disk.blockSignals(True)
        self.disk.clear()
        for d in found:
            self.disk.addItem(d)
        if current and current not in found and os.path.isdir(current):
            self.disk.addItem(current)
        if current and os.path.isdir(current):
            self.disk.setCurrentText(current)
        self.disk.blockSignals(False)
        self.refresh_disk()

    def pick_disk(self):
        path = QFileDialog.getExistingDirectory(self, tr("Корінь диска приладу"), self.disk.currentText())
        if path:
            self.disk.setCurrentText(path)

    def refresh_disk(self):
        folder = self.disk.currentText().strip()
        self.disk_files.clear()
        if not folder:
            self.disk_note.setText(tr("Диск приладу не знайдено. Увімкніть на приладі USB ДИСК або ДИСК+COM "
                                   "і натисніть ⟳, або виберіть теку вручну (…)."))
        elif not os.path.isdir(folder):
            self.disk_note.setText(tr("Теки немає: %s") % folder)
        else:
            files = A.disk_csv_files(folder)
            self.disk_files.addItems(files)
            extra = tr("  - прилад бачить лише перші %d") % A.MAX_FILES if len(files) > A.MAX_FILES else ""
            self.disk_note.setText(tr("Файлів CSV у корені: %d з %d%s") % (len(files), A.MAX_FILES, extra))
        self.check_ready()

    def load_from_disk(self, item):
        self.load_path(os.path.join(self.disk.currentText().strip(), item.text()))

    def check_ready(self):
        err = A.check_name(self.name.text())
        folder = self.disk.currentText().strip()
        ok = not err and bool(folder) and os.path.isdir(folder) and bool(self.canvas.values)
        self.b_write.setEnabled(ok)
        self.b_undo.setEnabled(bool(self.undo))
        self.b_redo.setEnabled(bool(self.redo))
        if err and self.name.text():
            self.status.setText(err)

    def write_device(self):
        folder = self.disk.currentText().strip()
        name = self.name.text()
        existing = [f.lower() for f in A.disk_csv_files(folder)]
        if (name + ".csv").lower() in existing:
            if QMessageBox.question(self, tr("Перезаписати?"), tr("На диску вже є %s.csv. Перезаписати його?") % name) \
                    != QMessageBox.StandardButton.Yes:
                return
        try:
            path = A.write_to_disk(folder, name, self.canvas.values)
        except (OSError, ValueError) as e:
            QMessageBox.warning(self, tr("Не записано"), str(e))
            return
        with open(path, encoding="ascii") as f:          # перевірка: прилад прочитає те саме
            same = A.firmware_parse(f.read()) == A.to_bytes(self.canvas.values)
        self.put("arb/disk", folder)
        self.put("arb/name", name)
        self.status.setText((tr("Записано %s (%d точок) і скинуто на диск. Перевірку пройдено.") if same else
                             tr("Записано %s, але файл читається інакше - спробуйте ще раз."))
                            % (os.path.basename(path), len(self.canvas.values)))
        self.refresh_disk()
