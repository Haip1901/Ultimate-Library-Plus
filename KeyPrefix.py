"""Ultimate Library Plus - PyQt6 interface in Fluent Design style (Windows 11).

The processing logic lives in kp_core.py (keep them in the same folder to run / build).
"""
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import webbrowser
from collections import OrderedDict, deque
from types import SimpleNamespace

from PyQt6.QtCore import (QAbstractAnimation, QAbstractTableModel, QModelIndex, QEasingCurve, QItemSelectionModel, QObject, QPointF, QPropertyAnimation,
                          QRectF, QSize, Qt, QThread, QTimer, QUrl, QVariantAnimation, pyqtSignal, pyqtSlot)
from PyQt6.QtGui import (QColor, QDesktopServices, QFontMetrics, QImageReader, QPalette, QPixmap, QFont, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QSyntaxHighlighter, QTextCharFormat,
                         QTextCursor, QTextOption)
from PyQt6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices
from PyQt6.QtWidgets import (QAbstractButton, QAbstractItemView, QApplication, QCheckBox, QHeaderView, QTableView, QDialog, QFileDialog, QFrame,
                             QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
                             QListWidgetItem, QMenu, QMessageBox, QPushButton, QSplitter, QTableWidget, QTableWidgetItem,
                             QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                             QTreeWidget, QTreeWidgetItem,
                             QScrollArea, QTextEdit, QVBoxLayout, QWidget)

import kp_audio as audiomod
import kp_core as core
import kp_tag as tagmod
import kp_theme as themes
import kp_wave as wavemod

# ====================================================================== theme
PALETTES = {
    "dark": dict(
        bg="#202020", card="#2b2b2b", border="#3a3a3a", text="#ffffff", text2="#d0d0d0",
        text3="#9a9a9a", accent="#60cdff", accent_hover="#7ad6ff", accent_press="#4fb5e6",
        on_accent="#000000", btn="#343434", btn_hover="#3d3d3d", btn_press="#2b2b2b",
        btn_border="#454545", field="#2d2d2d", field_focus="#1f1f1f", log_bg="#1a1a1a",
        ok="#6ccb5f", warn="#fce100", err="#ff99a4", track="#454545", dis_text="#6f6f6f",
        dis_bg="#2a2a2a", scroll="#6b6b6b", scroll_hover="#9d9d9d"),
    "light": dict(
        bg="#f3f3f3", card="#ffffff", border="#e2e2e2", text="#1a1a1a", text2="#4a4a4a",
        text3="#7a7a7a", accent="#0067c0", accent_hover="#1a76c7", accent_press="#3a87cc",
        on_accent="#ffffff", btn="#fdfdfd", btn_hover="#f5f5f5", btn_press="#ececec",
        btn_border="#d6d6d6", field="#fbfbfb", field_focus="#ffffff", log_bg="#fafafa",
        ok="#0f7b0f", warn="#9d5d00", err="#c42b1c", track="#d4d4d4", dis_text="#a3a3a3",
        dis_bg="#efefef", scroll="#a8a8a8", scroll_hover="#6e6e6e"),
}


class Theme(QObject):
    changed = pyqtSignal()

    def __init__(self):
        super().__init__()
        self.mode = "dark"
        self.c = PALETTES["dark"]

    def set_mode(self, mode, seed=None):
        if mode not in PALETTES:
            mode = "dark"
        self.mode = mode
        self.c = themes.palette(PALETTES[mode], seed, mode)  # seed None: default colors
        self.changed.emit()


THEME = Theme()


def C(name):
    return QColor(THEME.c[name])


def mix(a, b, t):
    t = max(0.0, min(1.0, float(t)))
    return QColor(int(a.red() + (b.red() - a.red()) * t),
                  int(a.green() + (b.green() - a.green()) * t),
                  int(a.blue() + (b.blue() - a.blue()) * t),
                  int(a.alpha() + (b.alpha() - a.alpha()) * t))


def build_palette(c):
    """Qt palette for whatever the stylesheet does not cover (tree branches, check boxes, system dialogs)."""
    pal = QPalette()
    R = QPalette.ColorRole
    for role, key in ((R.Window, "bg"), (R.WindowText, "text"), (R.Base, "field"), (R.AlternateBase, "card"),
                      (R.Text, "text"), (R.Button, "btn"), (R.ButtonText, "text"), (R.Highlight, "accent"),
                      (R.HighlightedText, "on_accent"), (R.ToolTipBase, "card"), (R.ToolTipText, "text"),
                      (R.PlaceholderText, "text3"), (R.Link, "accent")):
        pal.setColor(role, QColor(c[key]))
    return pal


def image_seed(img):
    """Monet source color from a QImage, None if the image has no usable color."""
    if img.isNull():
        return None
    small = img.scaled(48, 48, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    pixels = []
    for y in range(small.height()):
        for x in range(small.width()):
            q = small.pixelColor(x, y)
            if q.alpha() > 200:
                pixels.append((q.red(), q.green(), q.blue()))
    return themes.seed_from_pixels(pixels)


def wallpaper_seed():
    """Color from the Windows wallpaper; if it has none, use the Windows accent color."""
    path = themes.wallpaper_path()
    if path:
        reader = QImageReader(path)
        reader.setDecideFormatFromContent(True)  # TranscodedWallpaper has no file extension
        reader.setScaledSize(QSize(96, 96))      # JPEG is decoded at a small size, so the app is not slowed down
        seed = image_seed(reader.read())
        if seed:
            return seed
    return themes.system_accent()


def build_qss(c):
    return f"""
QWidget {{ color: {c['text']}; font-size: 13px; }}
QToolTip {{ background: {c['card']}; color: {c['text']}; border: 1px solid {c['border']};
            padding: 4px 8px; }}
QLabel {{ background: transparent; }}
QLabel#h1 {{ font-size: 28px; font-weight: 600; }}
QLabel#h2 {{ font-size: 20px; font-weight: 600; }}
QLabel#section {{ font-size: 14px; font-weight: 600; padding: 10px 2px 2px 2px; }}
QLabel#rowtitle {{ font-size: 14px; }}
QLabel#sub {{ color: {c['text2']}; font-size: 12px; }}
QLabel#val {{ font-size: 14px; font-weight: 600; }}
QLabel#status {{ font-size: 13px; }}
QLabel#pct {{ color: {c['text2']}; font-size: 12px; }}
QLineEdit {{ background: {c['field']}; border: 1px solid {c['btn_border']};
             border-bottom: 1px solid {c['text3']}; border-radius: 5px; padding: 7px 10px;
             selection-background-color: {c['accent']}; selection-color: {c['on_accent']}; }}
QLineEdit:focus {{ background: {c['field_focus']}; border-bottom: 2px solid {c['accent']}; }}
QLineEdit:disabled {{ color: {c['dis_text']}; background: {c['dis_bg']}; }}
QTextEdit {{ background: transparent; border: none;
             selection-background-color: {c['accent']}; selection-color: {c['on_accent']}; }}
QScrollArea {{ background: transparent; border: none; }}
QListWidget {{ background: {c['field']}; border: 1px solid {c['btn_border']}; border-radius: 6px;
               outline: none; padding: 4px; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 4px; }}
QListWidget::item:selected {{ background: {c['accent']}; color: {c['on_accent']}; }}
QListWidget::item:hover:!selected {{ background: {c['btn_hover']}; }}
QTreeWidget {{ background: {c['field']}; border: 1px solid {c['btn_border']}; border-radius: 6px;
               outline: none; padding: 4px; }}
QTreeWidget::item {{ padding: 4px 2px; border-radius: 4px; }}
QTreeWidget::item:selected {{ background: {c['accent']}; color: {c['on_accent']}; }}
QTreeWidget::item:hover:!selected {{ background: {c['btn_hover']}; }}
QTableView {{ background: {c['field']}; border: 1px solid {c['btn_border']}; border-radius: 6px;
              outline: none; gridline-color: {c['border']};
              selection-background-color: {c['accent']}; selection-color: {c['on_accent']}; }}
QHeaderView::section {{ background: {c['card']}; color: {c['text2']}; border: none;
                       border-bottom: 1px solid {c['border']}; padding: 6px 8px; }}
QMenu {{ background: {c['card']}; border: 1px solid {c['border']}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: {c['accent']}; color: {c['on_accent']}; }}
QMenu::item:disabled {{ color: {c['dis_text']}; }}
QMenu::separator {{ height: 1px; background: {c['border']}; margin: 4px 8px; }}
QCheckBox {{ spacing: 8px; }}
QCheckBox:disabled {{ color: {c['text2']}; }}
QSplitter::handle {{ background: transparent; width: 8px; }}
QWidget#host {{ background: transparent; }}
QDialog, QMessageBox {{ background: {c['bg']}; }}
QPushButton {{ background: {c['btn']}; border: 1px solid {c['btn_border']}; border-radius: 5px;
               padding: 6px 18px; }}
QPushButton:hover {{ background: {c['btn_hover']}; }}
QPushButton:pressed {{ background: {c['btn_press']}; }}
QScrollBar:vertical {{ background: transparent; width: 12px; margin: 2px 2px 2px 0px; }}
QScrollBar::handle:vertical {{ background: {c['scroll']}; min-height: 36px; border-radius: 3px;
                               margin: 0px 3px 0px 3px; }}
QScrollBar::handle:vertical:hover {{ background: {c['scroll_hover']}; margin: 0px 2px 0px 2px; }}
QScrollBar::handle:vertical:pressed {{ background: {c['accent']}; margin: 0px 2px 0px 2px; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; width: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 12px; margin: 0px 2px 2px 2px; }}
QScrollBar::handle:horizontal {{ background: {c['scroll']}; min-width: 36px; border-radius: 3px;
                                 margin: 3px 0px 3px 0px; }}
QScrollBar::handle:horizontal:hover {{ background: {c['scroll_hover']}; margin: 2px 0px 2px 0px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ height: 0px; width: 0px; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
"""


def style_titlebar(widget):
    """Title bar in the same color as the UI (Windows 10/11; ignored if unsupported)."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = ctypes.c_void_p(int(widget.winId()))
        dwm = ctypes.windll.dwmapi

        def put(attr, val):
            v = ctypes.c_int(val)
            dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(v), ctypes.sizeof(v))

        def bgr(name):
            q = QColor(THEME.c[name])
            return q.red() | (q.green() << 8) | (q.blue() << 16)

        dark = 1 if THEME.mode == "dark" else 0
        put(20, dark)           # DWMWA_USE_IMMERSIVE_DARK_MODE
        put(19, dark)           # (older Windows 10)
        put(35, bgr("bg"))      # DWMWA_CAPTION_COLOR  (Windows 11)
        put(36, bgr("text"))    # DWMWA_TEXT_COLOR
    except Exception:
        pass


# ====================================================================== widgets
class SmoothScroller:
    """Smooth scrolling: mouse wheel / keys -> OutCubic animation on the scroll bar."""

    def __init__(self, owner, bar):
        self.bar = bar
        self.anim = QPropertyAnimation(bar, b"value", owner)
        self.anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.target = bar.value()
        bar.sliderPressed.connect(self.anim.stop)

    def running(self):
        return self.anim.state() == QAbstractAnimation.State.Running

    def to(self, value, duration=220):
        value = int(max(self.bar.minimum(), min(self.bar.maximum(), value)))
        self.target = value
        self.anim.stop()
        if duration <= 0 or abs(value - self.bar.value()) > 8000:
            self.bar.setValue(value)
            return
        self.anim.setDuration(duration)
        self.anim.setStartValue(self.bar.value())
        self.anim.setEndValue(value)
        self.anim.start()

    def wheel(self, e, step=96):
        dy = e.angleDelta().y()
        if dy == 0:
            return False
        base = self.target if self.running() else self.bar.value()
        self.to(base - dy / 120.0 * step)
        e.accept()
        return True


class SmoothScrollArea(QScrollArea):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.scroller = SmoothScroller(self, self.verticalScrollBar())
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QFrame.Shape.NoFrame)

    def wheelEvent(self, e):
        if not self.scroller.wheel(e):
            super().wheelEvent(e)


class LogHighlighter(QSyntaxHighlighter):
    """Log coloring: errors, missing key/cover, headings, key [8A]..."""

    def __init__(self, doc):
        super().__init__(doc)

    def _fmt(self, name):
        f = QTextCharFormat()
        f.setForeground(C(name))
        return f

    def highlightBlock(self, text):
        s = text.lstrip()
        if text.startswith("=== LỖI") or text.startswith("=== ERRORS"):
            self.setFormat(0, len(text), self._fmt("err"))
        elif text.startswith("==="):
            self.setFormat(0, len(text), self._fmt("accent"))
        elif s.startswith("!"):
            self.setFormat(0, len(text), self._fmt("err"))
        elif re.match(r"^\[(THIẾU KEY|NO KEY|KHÔNG CÓ COVER|NO COVER)\]", text):
            self.setFormat(0, len(text), self._fmt("warn"))
        elif re.match(r"^(Xong|Done|Đã DỪNG|STOPPED)", text):
            self.setFormat(0, len(text), self._fmt("ok"))
        else:
            m = re.match(r"^\[(\d{1,2}[AB]|COVER)\]", text)
            if m:
                self.setFormat(0, m.end(), self._fmt("accent"))


class SmoothTextEdit(QTextEdit):
    """Log view: smooth per-pixel scrolling, follows the tail, thin scroll bar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setReadOnly(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        doc = self.document()
        doc.setUndoRedoEnabled(False)
        doc.setMaximumBlockCount(30000)
        doc.setDocumentMargin(12)
        f = QFont()
        f.setFamilies(["Cascadia Mono", "Consolas", "Microsoft YaHei UI", "Leelawadee UI",
                       "Malgun Gothic", "Segoe UI"])
        f.setPointSizeF(9.5)
        self.setFont(f)
        self.scroller = SmoothScroller(self, self.verticalScrollBar())
        self.highlighter = LogHighlighter(doc)

    def wheelEvent(self, e):
        if not self.scroller.wheel(e):
            super().wheelEvent(e)

    def append_lines(self, lines):
        if not lines:
            return
        sb = self.verticalScrollBar()
        ref = self.scroller.target if self.scroller.running() else sb.value()
        at_end = ref >= sb.maximum() - 8
        cur = QTextCursor(self.document())
        cur.movePosition(QTextCursor.MoveOperation.End)
        cur.insertText("\n".join(lines) + "\n")
        if at_end:
            QTimer.singleShot(0, lambda: self.scroller.to(self.verticalScrollBar().maximum(), 160))


class Card(QFrame):
    def __init__(self, parent=None, margins=(16, 14, 16, 14)):
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(*margins)
        self.lay.setSpacing(8)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(C("border"), 1.0))
        p.setBrush(C("card"))
        p.drawRoundedRect(r, 8, 8)


class FluentButton(QPushButton):
    """Fluent button: rounded, animated color on hover. variant: accent | standard | subtle | danger | segment"""

    def __init__(self, text="", variant="standard", parent=None):
        super().__init__(text, parent)
        self.variant = variant
        self._h = 0.0
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_h)

    def _on_h(self, v):
        self._h = float(v)
        self.update()

    def _go(self, target):
        self._anim.stop()
        self._anim.setStartValue(float(self._h))
        self._anim.setEndValue(float(target))
        self._anim.start()

    def enterEvent(self, e):
        self._go(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._go(0.0)
        super().leaveEvent(e)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self.text()) + 40, 38)

    def minimumSizeHint(self):
        return self.sizeHint()

    def paintEvent(self, e):
        c = THEME.c
        v = self.variant
        if v == "segment":
            v = "accent" if self.isChecked() else "standard"
        clear = QColor(0, 0, 0, 0)
        if v == "accent":
            base, hov, prs = QColor(c["accent"]), QColor(c["accent_hover"]), QColor(c["accent_press"])
            fg, border = QColor(c["on_accent"]), None
        elif v == "subtle":
            base, hov, prs = clear, QColor(c["btn_hover"]), QColor(c["btn_press"])
            fg, border = QColor(c["text"]), None
        elif v == "danger":
            base, hov, prs = QColor(c["btn"]), QColor(c["btn_hover"]), QColor(c["btn_press"])
            fg, border = QColor(c["err"]), QColor(c["btn_border"])
        else:
            base, hov, prs = QColor(c["btn"]), QColor(c["btn_hover"]), QColor(c["btn_press"])
            fg, border = QColor(c["text"]), QColor(c["btn_border"])
        if not self.isEnabled():
            bg, fg = QColor(c["dis_bg"]), QColor(c["dis_text"])
            border = QColor(c["border"]) if border else None
        else:
            bg = mix(base, hov, self._h)
            if self.isDown():
                bg = prs
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(QPen(border, 1.0) if border else Qt.PenStyle.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(rect, 5, 5)
        if self.hasFocus():
            p.setPen(QPen(QColor(c["text"]), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(rect.adjusted(2, 2, -2, -2), 4, 4)
        opt = QTextOption(Qt.AlignmentFlag.AlignCenter)
        opt.setWrapMode(QTextOption.WrapMode.NoWrap)
        p.setPen(fg)
        p.setFont(self.font())
        p.drawText(QRectF(self.rect()), self.text(), opt)


class Chip(FluentButton):
    """Playlist button: click to add / remove the track, hold and drag up or down to reorder."""
    reordered = pyqtSignal()

    def __init__(self, text, variant, list_name):
        super().__init__(text, variant)
        self.list_name = list_name
        self._press = None
        self._dragging = False

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press, self._dragging = e.position().toPoint(), False
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._press is not None and e.buttons() & Qt.MouseButton.LeftButton:
            far = (e.position().toPoint() - self._press).manhattanLength() >= QApplication.startDragDistance()
            if self._dragging or far:
                self._dragging = True
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                self.follow(self.parentWidget().mapFromGlobal(e.globalPosition().toPoint()).y())
                return
        super().mouseMoveEvent(e)

    def follow(self, y):
        """Insert the button at the position matching the mouse y coordinate (inside the container)."""
        lay = self.parentWidget().layout()
        others = [lay.itemAt(i).widget() for i in range(lay.count())]
        target = sum(1 for w in others if isinstance(w, Chip) and w is not self and w.geometry().center().y() < y)
        if lay.indexOf(self) != target:
            lay.removeWidget(self)
            lay.insertWidget(target, self)
            lay.activate()

    def mouseReleaseEvent(self, e):
        self._press = None
        if self._dragging:  # a drag just ended: do not count it as a click
            self._dragging = False
            self.setDown(False)
            self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.reordered.emit()
            return
        super().mouseReleaseEvent(e)


class ToggleSwitch(QAbstractButton):
    """Windows 11 style switch with a sliding thumb."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedSize(48, 28)
        self._t = 0.0
        self._hover = False
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(170)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_t)
        self.toggled.connect(self._on_toggled)

    def _on_t(self, v):
        self._t = float(v)
        self.update()

    def _on_toggled(self, on):
        self._anim.stop()
        self._anim.setStartValue(float(self._t))
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()

    def set_checked_instant(self, on):
        self.blockSignals(True)
        self.setChecked(bool(on))
        self.blockSignals(False)
        self._t = 1.0 if on else 0.0
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()
        super().enterEvent(e)

    def leaveEvent(self, e):
        self._hover = False
        self.update()
        super().leaveEvent(e)

    def paintEvent(self, e):
        c = THEME.c
        t = self._t
        w, h = 40.0, 20.0
        x0 = (self.width() - w) / 2.0
        y0 = (self.height() - h) / 2.0
        accent = QColor(c["accent"])
        fill = mix(QColor(0, 0, 0, 0), accent, t)
        border = mix(QColor(c["text3"]), accent, t)
        thumb = mix(QColor(c["text2"]), QColor(c["on_accent"]), t)
        if not self.isEnabled():
            fill.setAlpha(int(fill.alpha() * 0.4))
            border.setAlpha(90)
            thumb.setAlpha(120)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(border, 1.0))
        p.setBrush(fill)
        p.drawRoundedRect(QRectF(x0 + 0.5, y0 + 0.5, w - 1, h - 1), h / 2, h / 2)
        r = 6.0 + t + (1.0 if (self._hover and t < 0.5) else 0.0)
        cx = x0 + 10.0 + (w - 20.0) * t
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(thumb)
        p.drawEllipse(QPointF(cx, y0 + h / 2.0), r, r)
        if self.hasFocus():
            p.setPen(QPen(QColor(c["text"]), 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(x0 - 2, y0 - 2, w + 4, h + 4), h / 2 + 2, h / 2 + 2)


class ThinProgress(QWidget):
    """Thin 4px progress bar with smooth motion; indeterminate mode while scanning."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(8)
        self._shown = 0.0
        self._target = 0.0
        self._indet = False
        self._phase = 0.0
        self._state = "normal"
        self._anim = QVariantAnimation(self)
        self._anim.setDuration(280)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self._anim.valueChanged.connect(self._on_v)
        self._sweep = QVariantAnimation(self)
        self._sweep.setStartValue(0.0)
        self._sweep.setEndValue(1.0)
        self._sweep.setDuration(1500)
        self._sweep.setLoopCount(-1)
        self._sweep.setEasingCurve(QEasingCurve.Type.InOutSine)
        self._sweep.valueChanged.connect(self._on_phase)

    def _on_v(self, v):
        self._shown = float(v)
        self.update()

    def _on_phase(self, v):
        self._phase = float(v)
        self.update()

    def set_fraction(self, f):
        f = max(0.0, min(1.0, float(f)))
        if abs(f - self._target) < 1e-6:
            return
        self._target = f
        self._anim.stop()
        if f == 0.0:
            self._shown = 0.0
            self.update()
            return
        self._anim.setStartValue(self._shown)
        self._anim.setEndValue(f)
        self._anim.start()

    def set_indeterminate(self, on):
        on = bool(on)
        if on == self._indet:
            return
        self._indet = on
        if on:
            self._sweep.start()
        else:
            self._sweep.stop()
        self.update()

    def set_state(self, state):
        self._state = state
        self.update()

    def paintEvent(self, e):
        c = THEME.c
        h = 4.0
        w = float(self.width())
        y = (self.height() - h) / 2.0
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(c["track"]))
        p.drawRoundedRect(QRectF(0, y, w, h), 2, 2)
        color = QColor(c[{"normal": "accent", "done": "ok", "error": "err",
                          "paused": "warn"}.get(self._state, "accent")])
        p.setBrush(color)
        if self._indet:
            seg = w * 0.32
            x = -seg + (w + seg) * self._phase
            left, right = max(0.0, x), min(w, x + seg)
            if right - left > 1:
                p.drawRoundedRect(QRectF(left, y, right - left, h), 2, 2)
        else:
            fw = w * self._shown
            if fw > 0.5:
                p.drawRoundedRect(QRectF(0, y, max(fw, h), h), 2, 2)


class Segmented(QWidget):
    """Pick one of a few values (e.g. Dark / Light)."""
    changed = pyqtSignal(str)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.buttons = {}
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        for value, label in items:
            b = FluentButton(label, "segment")
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, v=value: self.select(v, True))
            self.buttons[value] = b
            lay.addWidget(b)

    def select(self, value, emit=False):
        for v, b in self.buttons.items():
            b.setChecked(v == value)
        if emit:
            self.changed.emit(value)

    def set_label(self, value, text):
        if value in self.buttons:
            self.buttons[value].setText(text)


class Swatch(QAbstractButton):
    """Round color swatch; the selected one has a border."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setFixedSize(34, 34)
        self.color = "#808080"

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(self.color))
        p.drawEllipse(QRectF(5, 5, 24, 24))
        if self.isChecked() or self.hasFocus():
            p.setPen(QPen(C("text" if self.isChecked() else "text3"), 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(1.5, 1.5, 31, 31))


class AccentPicker(QWidget):
    """UI colors: presets + taken from the wallpaper / cover of the playing track."""
    changed = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.buttons = {}
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        dots, dyn = QHBoxLayout(), QHBoxLayout()
        dots.setSpacing(2)
        dyn.setSpacing(4)
        for value in themes.CHOICES:
            auto = value in themes.DYNAMIC
            b = FluentButton("", "segment") if auto else Swatch()
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, v=value: self._pick(v))
            self.buttons[value] = b
            (dyn if auto else dots).addWidget(b)
        lay.addLayout(dots)
        lay.addLayout(dyn)

    def _pick(self, value):
        self.select(value)
        self.changed.emit(value)

    def select(self, value):
        for v, b in self.buttons.items():
            b.setChecked(v == value)
            b.update()

    def refresh(self, T):
        """Language / light-dark mode changed: update swatch texts and colors."""
        mode = THEME.mode
        for v, b in self.buttons.items():
            if v in themes.DYNAMIC:
                b.setText(T("accent_" + v))
            else:
                b.color = themes.palette(PALETTES[mode], themes.PRESETS.get(v), mode)["accent"]
                b.setToolTip(T("accent_" + v))
            b.update()


class Stepper(QWidget):
    valueChanged = pyqtSignal(int)

    def __init__(self, value, lo, hi, parent=None):
        super().__init__(parent)
        self.lo, self.hi, self.v = lo, hi, value
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.minus = FluentButton("–")
        self.plus = FluentButton("+")
        for b in (self.minus, self.plus):
            b.setFixedSize(38, 38)
        self.lbl = QLabel(str(value))
        self.lbl.setObjectName("val")
        self.lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lbl.setMinimumWidth(34)
        lay.addWidget(self.minus)
        lay.addWidget(self.lbl)
        lay.addWidget(self.plus)
        self.minus.clicked.connect(lambda: self.set_value(self.v - 1, True))
        self.plus.clicked.connect(lambda: self.set_value(self.v + 1, True))

    def set_value(self, v, emit=False):
        v = max(self.lo, min(self.hi, int(v)))
        self.v = v
        self.lbl.setText(str(v))
        if emit:
            self.valueChanged.emit(v)


class SettingRow(Card):
    """A settings row: title + description on the left, control on the right."""

    def __init__(self, control, parent=None):
        super().__init__(parent, margins=(16, 12, 16, 12))
        row = QHBoxLayout()
        row.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(2)
        self.title = QLabel()
        self.title.setObjectName("rowtitle")
        self.desc = QLabel()
        self.desc.setObjectName("sub")
        self.desc.setWordWrap(True)
        left.addWidget(self.title)
        left.addWidget(self.desc)
        row.addLayout(left, 1)
        row.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self.lay.addLayout(row)


# ====================================================================== settings
AUDIO_BUFFERS = (20, 40, 70, 100, 200, 400)  # ms


class Settings:
    DEFAULTS = {
        "lang": "vi", "theme": "dark", "accent": "default", "folder": "", "xml": "", "do_title": True,
        "do_rename": False, "strip_old": False, "do_cover": False, "cover_overwrite": False, "cover_default": "",
        "na_meta": True, "na_name": False, "na_on_start": False, "threads": 4,
        "dup_tol": 2, "dup_name": True, "dup_s2": False, "dup_s3": False, "browse": "xml", "browse_dir": "",
        "export_fmt": "xml", "export_dir": "", "follow_audio": True, "audio_buffer": 100,
    }

    def __init__(self):
        self.d = dict(self.DEFAULTS)
        saved = core.load_settings()
        for k, dv in self.DEFAULTS.items():
            if k in saved and isinstance(saved[k], type(dv)):
                self.d[k] = saved[k]
        if self.d["lang"] not in core.STR:
            self.d["lang"] = "vi"
        if self.d["theme"] not in PALETTES:
            self.d["theme"] = "dark"
        if self.d["accent"] not in themes.CHOICES:
            self.d["accent"] = "default"
        if self.d["audio_buffer"] not in AUDIO_BUFFERS:
            self.d["audio_buffer"] = 100
        self.d["threads"] = max(1, min(16, int(self.d["threads"])))

    def __getitem__(self, k):
        return self.d[k]

    def set(self, k, v):
        self.d[k] = v
        core.save_settings(self.d)


# ====================================================================== worker
class Worker(QThread):
    done = pyqtSignal(object)

    def __init__(self, engine, mode, opts, parent=None):
        super().__init__(parent)
        self.engine, self.mode, self.opts = engine, mode, opts

    def run(self):
        try:
            stats = self.engine.run_job(self.mode, self.opts)
        except Exception as e:  # never let the thread die silently
            stats = {"fatal": str(e)}
        self.done.emit(stats)


def fmt_eta(sec):
    sec = int(max(0, sec))
    if sec >= 3600:
        return f"{sec // 3600}h{(sec % 3600) // 60:02d}"
    return f"{sec // 60}:{sec % 60:02d}"


# ====================================================================== options dialog
class OptionsDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        S = win.S
        self.resize(640, 720)
        self.setMinimumSize(540, 420)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 18, 22, 18)
        outer.setSpacing(10)
        self.head = QLabel()
        self.head.setObjectName("h2")
        outer.addWidget(self.head)

        self.area = SmoothScrollArea()
        self.area.setWidgetResizable(True)
        host = QWidget()
        host.setObjectName("host")
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 6, 0)
        v.setSpacing(8)
        self.area.setWidget(host)
        outer.addWidget(self.area, 1)

        self._texts = []       # (setter, key)

        def section(key):
            lbl = QLabel()
            lbl.setObjectName("section")
            self._texts.append((lbl.setText, key))
            v.addWidget(lbl)

        def row(control, tkey, dkey=None):
            r = SettingRow(control)
            self._texts.append((r.title.setText, tkey))
            if dkey:
                self._texts.append((r.desc.setText, dkey))
            else:
                r.desc.hide()
            v.addWidget(r)
            return r

        def switch(opt):
            sw = ToggleSwitch()
            sw.set_checked_instant(S[opt])
            sw.toggled.connect(lambda on, k=opt: win.set_opt(k, bool(on)))
            return sw

        section("sec_tag")
        row(switch("do_title"), "o_title", "o_title_d")
        row(switch("do_rename"), "o_rename", "o_rename_d")
        row(switch("strip_old"), "o_strip_old", "o_strip_old_d")
        section("sec_cover")
        row(switch("do_cover"), "o_cover", "o_cover_d")
        row(switch("cover_overwrite"), "o_cover_over", "o_cover_over_d")

        box = QWidget()
        bl = QHBoxLayout(box)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(6)
        self.cover_lbl = QLabel()
        self.cover_lbl.setObjectName("sub")
        self.cover_lbl.setMaximumWidth(150)
        self.btn_cover = FluentButton("", "standard")
        self.btn_cover_clear = FluentButton("", "subtle")
        self.btn_cover.clicked.connect(self.pick_cover)
        self.btn_cover_clear.clicked.connect(self.clear_cover)
        bl.addWidget(self.cover_lbl)
        bl.addWidget(self.btn_cover)
        bl.addWidget(self.btn_cover_clear)
        self._texts.append((self.btn_cover.setText, "choose"))
        self._texts.append((self.btn_cover_clear.setText, "o_cover_clear"))
        row(box, "o_cover_def", "o_cover_def_d")

        section("sec_na")
        row(switch("na_on_start"), "o_na_start", "o_na_start_d")
        row(switch("na_meta"), "o_na_meta", "o_na_meta_d")
        row(switch("na_name"), "o_na_name", "o_na_name_d")
        section("sec_perf")
        st = Stepper(S["threads"], 1, 16)
        st.valueChanged.connect(lambda n: win.set_opt("threads", int(n)))
        row(st, "o_threads", "o_threads_d")
        section("sec_audio")
        row(switch("follow_audio"), "o_follow_audio", "o_follow_audio_d")
        buf = Segmented([(str(ms), str(ms)) for ms in AUDIO_BUFFERS])
        buf.select(str(S["audio_buffer"]))
        buf.changed.connect(lambda ms: win.set_opt("audio_buffer", int(ms)))
        row(buf, "o_audio_buffer", "o_audio_buffer_d")
        section("sec_ui")
        self.seg_theme = Segmented([("dark", ""), ("light", "")])
        self.seg_theme.select(S["theme"])
        self.seg_theme.changed.connect(lambda t: win.set_opt("theme", t))
        row(self.seg_theme, "o_theme")
        self.accent = AccentPicker()
        self.accent.select(S["accent"])
        self.accent.changed.connect(lambda a: win.set_opt("accent", a))
        row(self.accent, "o_accent", "o_accent_d")
        self.seg_lang = Segmented([("vi", "Tiếng Việt"), ("en", "English")])
        self.seg_lang.select(S["lang"])
        self.seg_lang.changed.connect(lambda t: win.set_opt("lang", t))
        row(self.seg_lang, "o_lang")
        v.addStretch(1)

        bar = QHBoxLayout()
        bar.addStretch(1)
        self.btn_close = FluentButton("", "accent")
        self.btn_close.clicked.connect(self.close)
        self._texts.append((self.btn_close.setText, "o_close"))
        bar.addWidget(self.btn_close)
        outer.addLayout(bar)
        self.retranslate()

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), C("bg"))

    def showEvent(self, e):
        super().showEvent(e)
        style_titlebar(self)

    def pick_cover(self):
        p, _ = QFileDialog.getOpenFileName(self, self.win.T("o_cover_def"), self.win.S["cover_default"],
                                           "Images (*.jpg *.jpeg *.png *.webp *.bmp)")
        if p:
            self.win.set_opt("cover_default", p)
            self.refresh_cover()

    def clear_cover(self):
        self.win.set_opt("cover_default", "")
        self.refresh_cover()

    def refresh_cover(self):
        p = self.win.S["cover_default"]
        name = os.path.basename(p) if p else self.win.T("o_cover_none")
        fm = self.cover_lbl.fontMetrics()
        self.cover_lbl.setText(fm.elidedText(name, Qt.TextElideMode.ElideMiddle, 140))
        self.cover_lbl.setToolTip(p)

    def retranslate(self):
        T = self.win.T
        self.setWindowTitle(T("options"))
        self.head.setText(T("options"))
        for setter, key in self._texts:
            setter(T(key))
        self.seg_theme.set_label("dark", T("o_dark"))
        self.seg_theme.set_label("light", T("o_light"))
        self.accent.refresh(T)
        self.refresh_cover()


# ====================================================================== cover
COVER_PX = 144


def round_pixmap(img, size=COVER_PX):
    """Center-crop to a square and round the corners. img None -> empty tile with a music note."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, size, size), size * 0.14, size * 0.14)
    p.setClipPath(path)
    if img is None:
        p.fillRect(0, 0, size, size, QColor(128, 128, 140, 60))
        f = QFont()
        f.setPixelSize(int(size * 0.5))
        p.setFont(f)
        p.setPen(QColor(150, 150, 165))
        p.drawText(QRectF(0, 0, size, size), "♪", QTextOption(Qt.AlignmentFlag.AlignCenter))
    else:
        side = min(img.width(), img.height())
        p.drawImage(QRectF(0, 0, size, size), img,
                    QRectF((img.width() - side) / 2, (img.height() - side) / 2, side, side))
    p.end()
    return pm


class CoverStore(QObject):
    """Cover cache (LRU). get() returns immediately; if missing, reads in the background and emits ready(path)."""
    ready = pyqtSignal(str)
    _loaded = pyqtSignal(str, object)
    MAX = 500

    def __init__(self, parent=None):
        super().__init__(parent)
        self.cache = OrderedDict()  # path -> QPixmap | None (no cover)
        self._blank = None
        self._loaded.connect(self._store)
        self.loader = tagmod.CoverLoader(self._decode)

    def _decode(self, path, data):  # background thread: use QImage only
        img = None
        if data:
            q = QImage.fromData(data)
            if not q.isNull():
                img = q.scaled(COVER_PX, COVER_PX, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                               Qt.TransformationMode.SmoothTransformation)
        self._loaded.emit(path, img)

    def _store(self, path, img):
        self.cache[path] = None if img is None else round_pixmap(img)
        while len(self.cache) > self.MAX:
            self.cache.popitem(last=False)
        self.ready.emit(path)

    def blank(self):
        if self._blank is None:
            self._blank = round_pixmap(None)
        return self._blank

    def get(self, path):
        if path in self.cache:
            self.cache.move_to_end(path)
            return self.cache[path] or self.blank()
        self.loader.request(path)
        return self.blank()

    def pause(self):
        self.loader.pause()

    def resume(self):
        self.cache.clear()  # the file may have just been renamed / got a new cover
        self.loader.resume()

    def close(self):
        self.loader.close()


# ====================================================================== player / RGB waveform
class WaveBridge(QObject):
    """Forward results from the kp_wave background thread to the UI thread."""
    data = pyqtSignal(int, object, float, bool)


class WaveView(QWidget):
    """RGB waveform + position line. Click / drag to seek."""
    seek = pyqtSignal(float, bool)  # (position 0..1, mouse released)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(72)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.data = None
        self.pos = 0.0
        self.message = ""
        self.fill = 1.0         # horizontal portion that already has waveform (< 1 while computing)
        self._img = None
        self._img_key = None

    def set_data(self, data, message="", fill=1.0):
        self.data, self.message, self.fill = data, message, max(0.01, min(1.0, fill))
        self._img = self._img_key = None
        self.update()

    def set_pos(self, f):
        f = max(0.0, min(1.0, float(f)))
        if int(f * self.width()) != int(self.pos * self.width()):
            self.update()
        self.pos = f

    def _image(self):
        ratio = self.devicePixelRatioF()
        key = (int(self.width() * self.fill * ratio), int((self.height() - 8) * ratio), ratio)
        if key != self._img_key:
            a = wavemod.render(self.data, key[0], key[1])
            h, w = a.shape[:2]
            img = QImage(a.tobytes(), w, h, w * 4, QImage.Format.Format_ARGB32).copy()
            img.setDevicePixelRatio(ratio)
            self._img, self._img_key = img, key
        return self._img

    def paintEvent(self, e):
        w, h = float(self.width()), float(self.height())
        x = w * self.pos
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#101014"))  # dark background in both themes so the waveform stands out
        p.drawRoundedRect(QRectF(0, 0, w, h), 6, 6)
        if self.data is not None:
            p.drawImage(QPointF(0, 4), self._image())
            p.fillRect(QRectF(x, 0, w - x, h), QColor(16, 16, 20, 110))  # not yet played: dimmer
        else:
            p.fillRect(QRectF(0, h / 2 - 1, w, 2), QColor("#3a3a42"))
            p.fillRect(QRectF(0, h / 2 - 1, x, 2), C("accent"))
            if self.message:
                p.setPen(QColor("#b0b0b8"))
                p.drawText(QRectF(0, 0, w, h / 2 - 2), self.message,
                           QTextOption(Qt.AlignmentFlag.AlignCenter))
        if self.pos > 0:
            p.fillRect(QRectF(min(x, w - 2), 0, 2, h), QColor("#ffffff"))

    def _emit(self, e, released):
        f = max(0.0, min(1.0, e.position().x() / max(1, self.width())))
        self.seek.emit(f, released)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._emit(e, False)

    def mouseMoveEvent(self, e):
        if e.buttons() & Qt.MouseButton.LeftButton:
            self._emit(e, False)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._emit(e, True)


def fmt_time(ms):
    s = int(max(0, ms)) // 1000
    return f"{s // 60}:{s % 60:02d}"


def audio_format(rate):
    f = QAudioFormat()
    f.setSampleRate(rate)
    f.setChannelCount(2)
    f.setSampleFormat(QAudioFormat.SampleFormat.Int16)
    return f


def pick_rate(device):
    """48 kHz if the device accepts it, otherwise the device's preferred rate."""
    if device.isNull() or device.isFormatSupported(audio_format(48000)):
        return 48000
    return device.preferredFormat().sampleRate() or 48000


class SinkWorker(QObject):
    """Runs in its own thread: keeps one QAudioSink open and feeds it PCM from the Engine."""

    def __init__(self, engine):
        super().__init__()
        self.engine = engine
        self.sink = self.io = self.timer = self.device = None
        self.ms = 100
        self._retry = 0.0

    @pyqtSlot(object, int)
    def open(self, device, ms):
        self.device, self.ms = device, ms
        if self.timer is None:  # created here so the timer belongs to the audio thread
            self.timer = QTimer(self)
            self.timer.setTimerType(Qt.TimerType.PreciseTimer)
            self.timer.timeout.connect(self.feed)
        self.timer.start(5 if ms <= 70 else 10)  # a small buffer needs more frequent refills
        self._start()

    def _start(self):
        self._stop_sink()
        self._retry = time.monotonic() + 1.0
        rate = self.engine.rate
        self.sink = QAudioSink(self.device, audio_format(rate), self)
        self.sink.setBufferSize(rate * audiomod.FRAME * self.ms // 1000)
        self.io = self.sink.start()

    def _stop_sink(self):
        if self.sink is not None:
            self.sink.stop()
            self.sink.deleteLater()
        self.sink = self.io = None
        self.engine.queued = 0

    def feed(self):
        if self.sink is None:
            return
        if self.io is None or self.sink.state().name == "StoppedState":  # device unplugged / error
            if time.monotonic() >= self._retry:
                if self.device.id() not in [d.id() for d in QMediaDevices.audioOutputs()]:
                    self.device = QMediaDevices.defaultAudioOutput()
                self._start()
            return
        free = self.sink.bytesFree()
        free -= free % audiomod.FRAME
        if free > 0:
            data = self.engine.read(free)
            written = max(0, self.io.write(data))
            if written < len(data):
                self.engine.unread(len(data) - written)
        self.engine.queued = max(0, self.sink.bufferSize() - self.sink.bytesFree())

    @pyqtSlot()
    def close(self):
        if self.timer is not None:
            self.timer.stop()
        self._stop_sink()


class AudioPlayer(QObject):
    """Player: the track is held in RAM (kp_audio.Engine), output goes through SinkWorker in its own thread."""
    _open = pyqtSignal(object, int)
    _close = pyqtSignal()

    def __init__(self, parent, ms):
        super().__init__(parent)
        self.device = QMediaDevices.defaultAudioOutput()
        self.ms = ms
        self.engine = audiomod.Engine(pick_rate(self.device))
        self.thread_ = QThread(self)
        self.worker = SinkWorker(self.engine)
        self.worker.moveToThread(self.thread_)
        self._open.connect(self.worker.open)
        self._close.connect(self.worker.close, Qt.ConnectionType.BlockingQueuedConnection)
        self.thread_.start(QThread.Priority.TimeCriticalPriority)
        self._open.emit(self.device, ms)

    def set_output(self, device, ms):
        """Change device / buffer length. If the sample rate differs, reload the track and keep the position."""
        self.device, self.ms = device, ms
        rate = pick_rate(device)
        if rate != self.engine.rate:
            track, pos, playing = self.engine.track, self.position(), self.playing()
            self.engine.load(None)
            self.engine.rate = rate
            if track is not None:
                self.engine.load(track.path)
                self.engine.seek(pos)
                if playing:
                    self.engine.play()
        self._open.emit(device, ms)

    def load(self, path):
        self.engine.load(path)

    def loaded(self):
        return self.engine.loaded()

    def playing(self):
        return self.engine.playing()

    def play(self):
        self.engine.play()

    def pause(self):
        self.engine.pause()

    def position(self):
        return self.engine.position()

    def duration(self):
        return self.engine.duration()

    def setPosition(self, ms):
        self.engine.seek(ms)

    def error(self):
        return self.engine.error()

    def cut(self):
        return bool(self.engine.track and self.engine.track.cut)

    def close(self):
        self.engine.load(None)
        if self.thread_.isRunning():
            self._close.emit()
            self.thread_.quit()
            self.thread_.wait(3000)


class PlayerBar(Card):
    """Play/pause button + RGB waveform. Plays through AudioPlayer; waveform is computed in the background (playback works without it)."""

    def __init__(self, win):
        super().__init__(margins=(10, 8, 10, 8))
        self.T = win.T
        self.S = win.S
        self.player = self.devices = None
        self._on = False
        self._note = ""         # error / truncation message already shown
        self.service = self.bridge = None
        self.ahead = ()         # upcoming tracks whose waveform is precomputed
        self.path = ""          # track being loaded
        self.pending = ""       # just selected, waiting to load
        self.token = 0
        self.locked = False

        row = QHBoxLayout()
        row.setSpacing(10)
        self.covers = win.covers
        self.on_cover = getattr(win, "on_cover", None)  # recolor the UI from the cover
        self.art = QLabel()
        self.art.setFixedSize(76, 76)
        self.art.setScaledContents(True)
        self.art.setPixmap(self.covers.blank())
        row.addWidget(self.art, 0, Qt.AlignmentFlag.AlignVCenter)
        self.covers.ready.connect(self._cover_ready)
        left = QVBoxLayout()
        left.setSpacing(4)
        self.btn = FluentButton("▶", "accent")
        self.btn.setFixedSize(96, 38)
        win.bind(self.btn.setToolTip, "play_tip")
        self.lbl_time = QLabel("0:00 / 0:00")
        self.lbl_time.setObjectName("sub")
        self.lbl_time.setAlignment(Qt.AlignmentFlag.AlignCenter)
        left.addStretch(1)
        left.addWidget(self.btn)
        left.addWidget(self.lbl_time)
        left.addStretch(1)
        row.addLayout(left)
        self.view = WaveView()
        row.addWidget(self.view, 1)
        self.lay.addLayout(row)
        self.lbl_msg = QLabel("")
        self.lbl_msg.setObjectName("sub")
        self.lbl_msg.setWordWrap(True)
        self.lbl_msg.hide()
        self.lay.addWidget(self.lbl_msg)

        self.btn.clicked.connect(self.play_pause)
        self.view.seek.connect(self.seek_to)
        self._load_timer = QTimer(self)  # do not load every track while scrolling quickly through the list
        self._load_timer.setSingleShot(True)
        self._load_timer.setInterval(120)
        self._load_timer.timeout.connect(self._load)
        self._tick = QTimer(self)
        self._tick.setInterval(30)
        self._tick.timeout.connect(self._update_pos)
        # do NOT poll devices periodically: each query makes Windows enumerate them again, causing stutter (Bluetooth)
        self._device_timer = QTimer(self)  # Windows often reports several times in a row: debounce and wait until it settles
        self._device_timer.setSingleShot(True)
        self._device_timer.setInterval(300)
        self._device_timer.timeout.connect(self.sync_output)
        self._scrub = None      # position (ms) being dragged to; None = not dragging
        self._target = self._sent = 0
        self._seek_timer = QTimer(self)  # arrow key held down: do not seek continuously
        self._seek_timer.setSingleShot(True)
        self._seek_timer.setInterval(150)
        self._seek_timer.timeout.connect(self._flush_seek)

    # ---- lazy init ----
    def _ensure(self):
        if self.player is None:
            self.player = AudioPlayer(self, self.S["audio_buffer"])
            self.devices = QMediaDevices(self)
            self.devices.audioOutputsChanged.connect(lambda: self._device_timer.start())
        if self.service is None:
            self.bridge = WaveBridge(self)
            self.bridge.data.connect(self._wave_data)
            self.service = wavemod.WaveService(self.bridge.data.emit)

    def sync_output(self):
        """Move audio to the current Windows default device (no app restart needed)."""
        if self.player is None or not self.S["follow_audio"]:
            return
        dev = QMediaDevices.defaultAudioOutput()
        if dev.isNull() or dev.id() == self.player.device.id():
            return
        self._set_output(dev, self.player.ms)

    def _set_output(self, device, ms):
        track = self.player.engine.track
        self.player.set_output(device, ms)
        new = self.player.engine.track
        if new is not None and new is not track and self.service is not None:  # reload: continue computing the waveform
            self.service.request(self.token, new.path, self.ahead, new)

    def _msg(self, text):
        self.lbl_msg.setText(text)
        self.lbl_msg.setVisible(bool(text))

    def _show_cover(self):
        self.art.setPixmap(self.covers.get(self.path) if self.path else self.covers.blank())
        if self.on_cover and self.path:
            self.on_cover(self.covers.cache.get(self.path))  # None: not read yet / no cover

    def _cover_ready(self, path):
        if path == self.path:
            self._show_cover()

    def pause(self):
        if self._playing():
            self.player.pause()

    def _playing(self):
        return self.player is not None and self.player.playing()

    # ---- load track ----
    def set_track(self, path, ahead=()):
        if self.locked or not path:
            return
        self.ahead = tuple(ahead)
        if path == self.pending:
            return
        self.pending = path
        self._load_timer.start()

    def _load(self):
        self._load_timer.stop()
        path = self.pending
        if self.locked or not path or path == self.path:
            return
        autoplay = self._playing()
        self._ensure()
        self._reset_seek()
        self.path = path
        self._show_cover()
        self.token += 1
        self._note = ""
        self._msg("")
        real = wavemod.resolve_path(path)
        if real is None:
            self.service.cancel()
            self.player.load(None)
            self.view.set_data(None)
            self._msg(self.T("play_nofile", path=path))
        else:
            self.view.set_data(None, self.T("wave_busy"))
            self.player.load(real)
            self.service.request(self.token, real, self.ahead, self.player.engine.track)
            if autoplay:
                self.player.play()
        self.view.set_pos(0.0)
        self._tick.start()  # update position, duration, error when a track is loaded
        self._update_pos()

    def _wave_data(self, token, data, seconds, final):
        if token != self.token:
            return
        if final:
            self.view.set_data(data, "" if data is not None else self.T("wave_fail"))
            return
        d = self.player.duration() / 1000.0
        if d > 0:  # keep drawing the decoded part
            self.view.set_data(data, "", seconds / d)

    # ---- controls ----
    def _ready(self):
        """Load the pending track now. True if there is a track to play."""
        if self.locked:
            return False
        if self.pending != self.path:
            self._load()
        return self.player is not None and self.player.loaded()

    def play_pause(self):
        if not self._ready():
            return
        if self._playing():
            self.player.pause()
        else:
            self.player.play()
        self._update_pos()

    def play_track(self, path):
        """Double-click on a track: play from the start."""
        self.set_track(path)
        if self._ready():
            self._reset_seek()
            self.player.setPosition(0)
            self.player.play()
            self._update_pos()

    def seek_to(self, f, released):
        """Click: seek now. Dragging: only move the line. Release: seek once to that spot."""
        if not self._ready():
            return
        d = self.player.duration()
        if d <= 0:
            return
        t = max(0, min(d - 200, int(f * d)))
        pressed = self._scrub is None
        self._seek_timer.stop()
        if released:
            if t != self._sent:
                self.player.setPosition(t)
            self._scrub, self._sent = None, -1
            if not self._playing():
                self.player.play()
        else:
            if pressed:
                self.player.setPosition(t)
                self._sent = t
            self._scrub = t
        self._show_pos(t, d)

    def skip(self, seconds):
        if not self._ready() or self.player.duration() <= 0:
            return
        d = self.player.duration()
        busy = self._seek_timer.isActive()  # rapid presses: accumulate from the pending target
        base = self._target if busy else self.player.position()
        self._target = max(0, min(d - 200, base + int(seconds * 1000)))
        if not busy:
            self.player.setPosition(self._target)
            self._sent = self._target
            self._seek_timer.start()
        self._show_pos(self._target, d)

    def _flush_seek(self):
        if self.player is not None and self._target != self._sent:
            self.player.setPosition(self._target)
            self._sent = self._target
            self._seek_timer.start()

    def _reset_seek(self):
        self._seek_timer.stop()
        self._scrub, self._sent = None, -1

    def _show_pos(self, p, d):
        self.view.set_pos(p / d if d > 0 else 0.0)
        self.lbl_time.setText(f"{fmt_time(p)} / {fmt_time(d)}")

    def _update_pos(self):
        if self.player is None:
            return
        if self.S["audio_buffer"] != self.player.ms:  # just changed in Options
            self._set_output(self.player.device, self.S["audio_buffer"])
        if self._playing() != self._on:  # including when it stopped by itself at the end
            self._state()
        self._check_note()
        p, d = self.player.position(), self.player.duration()
        if self._scrub is not None:
            p = self._scrub
        elif self._seek_timer.isActive():
            p = self._target
        self._show_pos(p, d)

    def _state(self):
        self._on = self._playing()
        self.btn.setText("❚❚" if self._on else "▶")

    def _check_note(self):
        err = self.player.error()
        note = self.T("play_err", e=err) if err else self.T("play_cut") if self.player.cut() else ""
        if note and note != self._note:
            self._note = note
            self._msg(note)

    # ---- release files ----
    def unload(self):
        """Stop playback, cancel waveform computation, release the file."""
        self._load_timer.stop()
        self._reset_seek()
        self.token += 1
        self.path = self.pending = ""
        if self.service is not None:
            self.service.cancel()
        self._tick.stop()
        if self.player is not None:
            self.player.load(None)
            self._state()
        self._show_cover()
        self.view.set_data(None)
        self.view.set_pos(0.0)
        self.lbl_time.setText("0:00 / 0:00")
        self._msg("")

    def set_locked(self, on):
        """Lock the player while files are being processed (Windows cannot rename an open file)."""
        if on:
            self.unload()
        self.locked = bool(on)
        self.btn.setEnabled(not on)
        self.view.setEnabled(not on)
        self._msg(self.T("play_lock") if on else "")

    def shutdown(self):
        self._device_timer.stop()
        self.unload()
        if self.player is not None:
            self.player.close()
            self.player.deleteLater()
            self.devices.deleteLater()
            self.player = self.devices = None
        if self.service is not None:
            self.service.close()
            self.service = None


# ====================================================================== duplicates
def open_in_folder(path):
    path = os.path.normpath(path)
    if sys.platform == "win32" and os.path.exists(path):
        subprocess.Popen(f'explorer /select,"{path}"')
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


class TagDialog(QDialog):
    """Edit the tags of one file. changes() contains only the modified fields."""

    def __init__(self, win, parent, path, tags):
        super().__init__(parent)
        self.T = T = win.T
        self.old = tags
        self.setWindowTitle(T("tags_title"))
        self.setMinimumWidth(600)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(8)
        name = QLabel(os.path.basename(path))
        name.setObjectName("rowtitle")
        name.setWordWrap(True)
        lay.addWidget(name)
        self.edits = {}
        for field in core.TAG_FIELDS:
            row = QHBoxLayout()
            cap = QLabel(T("tg_" + field))
            cap.setFixedWidth(80)
            ed = QLineEdit(tags[field])
            ed.setCursorPosition(0)
            row.addWidget(cap)
            row.addWidget(ed, 1)
            lay.addLayout(row)
            self.edits[field] = ed
        note = QLabel(T("tags_note"))
        note.setObjectName("sub")
        note.setWordWrap(True)
        lay.addWidget(note)
        bar = QHBoxLayout()
        bar.addStretch(1)
        ok = FluentButton(T("tags_save"), "accent")
        no = FluentButton(T("cancel"))
        ok.clicked.connect(self.save)
        no.clicked.connect(self.reject)
        bar.addWidget(ok)
        bar.addWidget(no)
        lay.addLayout(bar)

    def showEvent(self, e):
        super().showEvent(e)
        style_titlebar(self)

    def changes(self):
        return {f: ed.text().strip() for f, ed in self.edits.items() if ed.text().strip() != self.old[f].strip()}

    def save(self):
        bad = core.bad_tag(self.changes())
        if bad:
            QMessageBox.warning(self, self.windowTitle(), self.T("tags_bad", field=self.T("tg_" + bad)))
            return
        self.accept()


class OrderTable(QTableWidget):
    """Table with whole-row drag and drop: only reports the drop position, the dialog reorders the data itself."""
    moved = pyqtSignal(int)  # insert the selected rows before this row

    def __init__(self, rows, cols):
        super().__init__(rows, cols)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropOverwriteMode(False)
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)

    def dropEvent(self, e):
        if e.source() is not self:
            e.ignore()
            return
        y = e.position().toPoint().y()
        row = self.rowAt(y)
        if row < 0:
            row = self.rowCount()
        elif y > self.rowViewportPosition(row) + self.rowHeight(row) / 2:
            row += 1
        e.setDropAction(Qt.DropAction.CopyAction)  # with MoveAction Qt would delete the source rows itself
        e.accept()
        self.stopAutoScroll()
        self.setState(QAbstractItemView.State.NoState)
        QTimer.singleShot(0, lambda: self.moved.emit(row))


class PlaylistDialog(QDialog):
    """View and order the tracks of one app playlist. Written only on Save."""
    COLS = ("name", "bpm", "key", "dir")

    def __init__(self, win, name):
        super().__init__(win)
        self.win, self.name = win, name
        self.T = T = win.T
        store = win.tags.store
        self.rows = tagmod.playlist_rows(store, name, win.tags.xml_map, win.tags.edited)
        if store.is_auto(name):
            self.rows = tagmod.sort_rows(self.rows, store.sort)
        self.touched = False  # whether the user reordered manually
        self.saved = [r["key"] for r in self.rows]
        self.setWindowTitle(T("pl_title", name=name))
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(1100, 660)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        top = QHBoxLayout()
        for how in ("name", "key", "bpm"):
            b = FluentButton(T("pl_by_" + how))
            b.clicked.connect(lambda _=False, h=how: self.sort(h))
            top.addWidget(b)
        for key, slot in (("pl_reverse", self.reverse), ("pl_up", lambda: self.move_picked(-1)),
                          ("pl_down", lambda: self.move_picked(1)), ("pl_remove", self.remove_picked)):
            b = FluentButton(T(key), "subtle")
            b.clicked.connect(lambda _=False, f=slot: f())
            top.addWidget(b)
        top.addStretch(1)
        lay.addLayout(top)
        self.table = OrderTable(0, len(self.COLS))
        self.table.moved.connect(self.drop_rows)
        self.table.setHorizontalHeaderLabels([T("pl_col_" + c) for c in self.COLS])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        v = self.table.verticalHeader()  # row number = order in the exported file
        v.setDefaultSectionSize(28)
        v.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        for col, width in enumerate((520, 80, 80, 300)):
            self.table.setColumnWidth(col, width)
        head = self.table.horizontalHeader()
        head.setStretchLastSection(True)
        head.sectionClicked.connect(lambda col: col < 3 and self.sort(("name", "bpm", "key")[col]))
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        lay.addWidget(self.table, 1)
        self.lbl = QLabel()
        self.lbl.setObjectName("sub")
        lay.addWidget(self.lbl)
        note = QLabel(T("pl_note"))
        note.setObjectName("sub")
        note.setWordWrap(True)
        lay.addWidget(note)
        bar = QHBoxLayout()
        bar.addStretch(1)
        ok = FluentButton(T("pl_save"), "accent")
        ok.clicked.connect(self.accept)
        close = FluentButton(T("dup_close"), "subtle")
        close.clicked.connect(self.reject)
        bar.addWidget(ok)
        bar.addWidget(close)
        lay.addLayout(bar)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        self.fill()

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), C("bg"))

    def showEvent(self, e):
        super().showEvent(e)
        style_titlebar(self)

    def fill(self, picked=()):
        t = self.table
        t.setUpdatesEnabled(False)
        t.clearSelection()
        t.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            cells = ((self.T("pl_missing") if r["missing"] else "") + r["name"],
                     "" if r["bpm"] is None else f"{r['bpm']:g}", r["cam"] or "", os.path.dirname(r["path"]))
            for col, text in enumerate(cells):
                it = QTableWidgetItem(text)
                it.setToolTip(r["path"])
                it.setFlags(it.flags() & ~Qt.ItemFlag.ItemIsDropEnabled)  # drop BETWEEN rows
                if r["missing"]:
                    it.setForeground(C("err"))
                t.setItem(i, col, it)
        flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
        for i in picked:  # reselect the rows just moved
            t.selectionModel().select(t.model().index(i, 0), flags)
        t.setUpdatesEnabled(True)
        text = self.T("pl_count", n=len(self.rows), missing=sum(r["missing"] for r in self.rows))
        store = self.win.tags.store
        if store.sort:
            auto = store.is_auto(self.name) and not self.touched
            text += " · " + (self.T("pl_mode_auto", how=self.T("opt_sort_" + store.sort)) if auto
                             else self.T("pl_mode_own"))
        self.lbl.setText(text)

    def picked(self):
        return sorted({i.row() for i in self.table.selectionModel().selectedRows()})

    def sort(self, how):
        self.rows = tagmod.sort_rows(self.rows, how)
        self.touched = True
        self.fill()

    def reverse(self):
        self.rows.reverse()
        self.touched = True
        self.fill()

    def move_picked(self, step):
        self._moved(*tagmod.move_rows(self.rows, self.picked(), step), step < 0)

    def drop_rows(self, target):
        picked = self.picked()
        if picked:
            self._moved(*tagmod.move_to(self.rows, picked, target), True)

    def _moved(self, rows, picked, show_first):
        self.touched = self.touched or rows != self.rows
        self.rows = rows
        self.fill(picked)
        if picked:
            self.table.scrollToItem(self.table.item(picked[0 if show_first else -1], 0))

    def remove_picked(self):
        gone = set(self.picked())
        self.rows = [r for i, r in enumerate(self.rows) if i not in gone]
        self.fill()

    def menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        if row not in self.picked():
            self.table.selectRow(row)
        r = self.rows[row]
        m = QMenu(self)
        self.win.add_file_actions(m, self, r["path"], r["key"] in self.win.tags.xml_map,
                                  renamed=lambda new: self.refresh_row(r["key"], new),
                                  tagged=lambda: self.refresh_row(r["key"], r["path"]))
        m.addSeparator()
        m.addAction(self.T("pl_remove")).triggered.connect(lambda _=False: self.remove_picked())
        m.exec(self.table.viewport().mapToGlobal(pos))

    def refresh_row(self, old_key, path):
        """Re-read one track after rename / tag edit, keeping the current order."""
        new_key = tagmod.make_track(path)["key"]
        fresh = {r["key"]: r for r in tagmod.playlist_rows(self.win.tags.store, self.name,
                                                           self.win.tags.xml_map, self.win.tags.edited)}
        if new_key in fresh:
            self.rows = [fresh[new_key] if r["key"] == old_key else r for r in self.rows]
            self.saved = [new_key if k == old_key else k for k in self.saved]
        self.fill()

    def accept(self):
        store = self.win.tags.store
        keys = [r["key"] for r in self.rows]
        manual = True if self.touched else None
        if store.sort and keys == [r["key"] for r in tagmod.sort_rows(self.rows, store.sort)]:
            manual = False  # same as the default order: keep following the default
        store.set_order(self.name, keys, manual)
        store.save()
        super().accept()

    def reject(self):
        if [r["key"] for r in self.rows] != self.saved:
            r = QMessageBox.question(self, self.windowTitle(), self.T("pl_discard"))
            if r != QMessageBox.StandardButton.Yes:
                return
        super().reject()


class DupScanDialog(QDialog):
    """Choose the steps before scanning."""

    def __init__(self, win):
        super().__init__(win)
        T, S = win.T, win.S
        self.setWindowTitle(T("dups"))
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 18)
        lay.setSpacing(10)

        def note(text):
            lbl = QLabel(text)
            lbl.setObjectName("sub")
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            lay.addWidget(lbl)

        self.s1 = QCheckBox(T("dup_s1"))
        self.s1.setChecked(S["dup_name"])
        lay.addWidget(self.s1)
        self.s2 = QCheckBox(T("dup_s2"))
        self.s2.setChecked(S["dup_s2"])
        lay.addWidget(self.s2)
        row = QHBoxLayout()
        row.addSpacing(28)
        row.addWidget(QLabel(T("dup_tol_lbl")))
        self.tol = Stepper(max(0, min(10, S["dup_tol"])), 0, 10)
        self.tol.setEnabled(S["dup_s2"])
        self.s2.toggled.connect(self.tol.setEnabled)
        row.addWidget(self.tol)
        row.addStretch(1)
        lay.addLayout(row)
        note(T("dup_s2_note"))
        exe = core.find_fpcalc()
        self.s3 = QCheckBox(T("dup_s3"))
        usable = bool(exe) or core.can_download_fpcalc()
        self.s3.setChecked(usable and S["dup_s3"])
        self.s3.setEnabled(usable)
        lay.addWidget(self.s3)
        note(T("dup_fp_ok", path=exe) if exe else T("dup_fp_auto" if usable else "dup_fp_missing"))
        self.warn = QLabel(T("dup_need"))
        self.warn.setWordWrap(True)
        self.warn.setStyleSheet(f"color: {THEME.c['warn']};")
        lay.addWidget(self.warn)
        bar = QHBoxLayout()
        bar.addStretch(1)
        ok = FluentButton(T("dup_scan_start"), "accent")
        no = FluentButton(T("cancel"))

        def check(*_a):
            valid = self.s1.isChecked() or self.s3.isChecked()
            ok.setEnabled(valid)
            self.warn.setVisible(not valid)
        self.s1.toggled.connect(check)
        self.s3.toggled.connect(check)
        check()
        ok.clicked.connect(self.accept)
        no.clicked.connect(self.reject)
        bar.addWidget(ok)
        bar.addWidget(no)
        lay.addLayout(bar)

    def showEvent(self, e):
        super().showEvent(e)
        style_titlebar(self)

    def save(self, S):
        S.set("dup_name", self.s1.isChecked())
        S.set("dup_s2", self.s2.isChecked())
        S.set("dup_tol", int(self.tol.v))
        if self.s3.isEnabled():
            S.set("dup_s3", self.s3.isChecked())


class DupModel(QAbstractTableModel):
    """Flat table: group header rows + file rows. Qt only asks for visible rows, so large groups stay fast."""
    COLS = ("keep", "name", "dir", "ext", "size", "dur", "date")
    changed = pyqtSignal()

    def __init__(self, T, groups, folder, parent=None):
        super().__init__(parent)
        self.T, self.groups, self.folder = T, groups, folder
        self.rows = []  # (group number, file number | -1 for a header)
        for n, g in enumerate(groups):
            self.rows.append((n, -1))
            self.rows.extend((n, i) for i in range(len(g["items"])))

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.COLS)

    def headerData(self, section, orientation, role=Qt.ItemDataRole.DisplayRole):
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.T("dup_col_" + self.COLS[section])
        return None

    def item(self, row):
        """File at row `row` (header row -> first file of the group)."""
        n, i = self.rows[row]
        return self.groups[n]["items"][max(i, 0)]

    def flags(self, index):
        f = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == 0 and self.rows[index.row()][1] >= 0:
            f |= Qt.ItemFlag.ItemIsUserCheckable
        return f

    def _text(self, it, col):
        if col == "name":
            return os.path.basename(it["path"]) + ("   [Rekordbox]" if it["rb"] else "")
        if col == "dir":
            return os.path.dirname(it["path"])
        if col == "ext":
            return it["ext"][1:].upper()
        if col == "size":
            br = it["br"] / 1000 if it["br"] else 0
            return f"{br:.0f} kbps · {it['size'] / 1048576:.1f} MB"
        if col == "dur":
            d = int(round(it["dur"]))
            return f"{d // 60}:{d % 60:02d}"
        return time.strftime("%d/%m/%Y %H:%M", time.localtime(it["mtime"]))

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        n, i = self.rows[index.row()]
        g, col = self.groups[n], self.COLS[index.column()]
        R = Qt.ItemDataRole
        if i < 0:
            if role == R.DisplayRole and col == "name":
                durs = [round(x["dur"]) for x in g["items"]]
                by = " + ".join(self.T("dup_c_" + k) for k in g["by"])
                text = self.T("dup_group", n=n + 1, by=by, count=len(g["items"]))
                if max(durs) - min(durs) > 2:  # same name but quite different length: better listen again
                    text += self.T("dup_spread", sec=max(durs) - min(durs))
                return text
            if role == R.BackgroundRole:
                q = C("accent")
                q.setAlpha(60)
                return q
            return None
        it, keep = g["items"][i], g["keep"][i]
        if col == "keep":
            if role == R.DisplayRole:
                return self.T("dup_keep" if keep else "dup_drop")
            if role == R.CheckStateRole:
                return Qt.CheckState.Checked if keep else Qt.CheckState.Unchecked
        elif role == R.DisplayRole:
            return self._text(it, col)
        if role == R.ToolTipRole:
            return it["path"]
        if role == R.ForegroundRole and not keep:
            return C("err")
        return None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != 0:
            return False
        on = value in (Qt.CheckState.Checked, Qt.CheckState.Checked.value)
        self.set_keep([index.row()], on)
        return True

    def set_keep(self, rows, on):
        for r in rows:
            n, i = self.rows[r]
            if i >= 0:
                self.groups[n]["keep"][i] = bool(on)
                self.dataChanged.emit(self.index(r, 0), self.index(r, len(self.COLS) - 1))
        self.changed.emit()

    def toggle_rows(self, rows):
        files = [r for r in rows if self.rows[r][1] >= 0]
        if files:
            on = not all(self.groups[self.rows[r][0]]["keep"][self.rows[r][1]] for r in files)
            self.set_keep(files, on)

    def _refresh(self):
        # do not reset the model, to keep selection and scroll position
        if self.rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.rows) - 1, len(self.COLS) - 1))
        self.changed.emit()

    def best_all(self):
        core.keep_best_all(self.groups)
        self._refresh()

    def set_all(self, on):
        for g in self.groups:
            g["keep"] = [bool(on)] * len(g["items"])
        self._refresh()


class DupTable(QTableView):
    play = pyqtSignal()
    skip = pyqtSignal(int)

    def keyPressEvent(self, e):
        k = e.key()
        if k == Qt.Key.Key_Space.value:
            if not e.isAutoRepeat():
                self.play.emit()
            return
        if k in (Qt.Key.Key_Left.value, Qt.Key.Key_Right.value):
            self.skip.emit(-10 if k == Qt.Key.Key_Left.value else 10)
            return
        if k == Qt.Key.Key_X.value:
            self.model().toggle_rows(sorted({i.row() for i in self.selectionModel().selectedRows()}))
            return
        super().keyPressEvent(e)


class DupDialog(QDialog):
    """Results table. accept() = moving the 'Drop' files has been confirmed."""

    def __init__(self, win, groups, folder):
        super().__init__(win)
        self.T = T = win.T
        self.setWindowTitle(T("dup_title"))
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.resize(1280, 720)
        self.model = DupModel(T, groups, folder, self)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(10)
        # the dialog's own PlayerBar: translated strings set once (gone with the dialog, not registered in win.bind)
        host = SimpleNamespace(T=T, S=win.S, covers=win.covers, on_cover=win.on_cover,
                               bind=lambda setter, key: setter(T(key)))
        self.player = PlayerBar(host)
        lay.addWidget(self.player)
        self.table = DupTable()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setWordWrap(False)
        self.table.setShowGrid(False)
        v = self.table.verticalHeader()
        v.hide()
        v.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)  # fixed height: stays fast with many rows
        v.setDefaultSectionSize(28)
        for col, width in enumerate((90, 400, 300, 80, 160, 80, 130)):
            self.table.setColumnWidth(col, width)
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table, 1)
        self.lbl = QLabel()
        self.lbl.setObjectName("sub")
        lay.addWidget(self.lbl)
        bar = QHBoxLayout()
        best = FluentButton(T("dup_best_all"))
        best.clicked.connect(self.model.best_all)
        every = FluentButton(T("dup_all"))
        every.setToolTip(T("dup_all_tip"))
        every.clicked.connect(lambda _=False: self.model.set_all(True))
        none = FluentButton(T("dup_unall"))
        none.setToolTip(T("dup_unall_tip"))
        none.clicked.connect(lambda _=False: self.model.set_all(False))
        opener = FluentButton(T("dup_open"))
        opener.clicked.connect(self.open_folder)
        apply_ = FluentButton(T("dup_apply"), "accent")
        apply_.clicked.connect(self.apply)
        close = FluentButton(T("dup_close"), "subtle")
        close.clicked.connect(self.reject)
        bar.addWidget(every)
        bar.addWidget(none)
        bar.addWidget(best)
        bar.addWidget(opener)
        bar.addStretch(1)
        bar.addWidget(apply_)
        bar.addWidget(close)
        lay.addLayout(bar)
        # multiple rows changed at once: batch the summary updates
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(30)
        self._timer.timeout.connect(self.update_total)
        self.model.changed.connect(self._timer.start)
        self.update_total()
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)  # Enter must not trigger a button
        self.table.play.connect(self.player.play_pause)
        self.table.skip.connect(self.player.skip)
        self.table.doubleClicked.connect(self.play_row)
        self.table.selectionModel().currentRowChanged.connect(lambda cur, _old: self.load_row(cur.row()))
        self.win = win
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self.menu)
        if len(self.model.rows) > 1:
            self.table.selectRow(1)
        self.table.setFocus()

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), C("bg"))

    def showEvent(self, e):
        super().showEvent(e)
        style_titlebar(self)

    def load_row(self, row):
        """Selecting a file row loads it into the player (header row: keep the current track)."""
        rows = self.model.rows
        if not 0 <= row < len(rows) or rows[row][1] < 0:
            return
        ahead = [self.model.item(r)["path"] for r in range(row + 1, min(row + 5, len(rows))) if rows[r][1] >= 0]
        self.player.set_track(self.model.item(row)["path"], ahead[:3])

    def play_row(self, index):
        if index.column() and self.model.rows[index.row()][1] >= 0:
            self.player.play_track(self.model.item(index.row())["path"])

    def done(self, result):  # however the dialog closes, release files before moving them
        self.player.shutdown()
        super().done(result)

    def update_total(self):
        drop = core.dropped(self.model.groups)
        self.lbl.setText(self.T("dup_total", groups=len(self.model.groups), n=len(drop),
                                mb=f"{sum(x['size'] for x in drop) / 1048576:.0f}"))

    def open_folder(self):
        row = self.table.currentIndex().row()
        if row < 0:
            return
        open_in_folder(self.model.item(row)["path"])

    def menu(self, pos):
        index = self.table.indexAt(pos)
        if not index.isValid() or self.model.rows[index.row()][1] < 0:
            return
        if index.row() not in {i.row() for i in self.table.selectionModel().selectedRows()}:
            self.table.selectRow(index.row())
        item = self.model.item(index.row())
        m = QMenu(self)
        self.win.add_file_actions(m, self, item["path"], item["rb"], players=(self.player,),
                                  renamed=lambda new: self.file_changed(item, new),
                                  tagged=lambda: self.file_changed(item, item["path"]))
        m.exec(self.table.viewport().mapToGlobal(pos))

    def file_changed(self, item, path):
        path = os.path.normpath(path)
        if path != os.path.normpath(item["path"]):
            item["rb"] = False  # the new name is no longer linked in Rekordbox
            item["name"], item["ver"] = core.dup_name(os.path.splitext(os.path.basename(path))[0])
            item["path"] = path
        try:
            st = os.stat(path)
            item["size"], item["mtime"] = st.st_size, st.st_mtime
        except OSError:
            pass
        self.model._refresh()
        self.load_row(self.table.currentIndex().row())  # the player just released the file: reload

    def apply(self):
        title = self.T("dup_title")
        bad = core.groups_without_keep(self.model.groups)
        if bad:
            self.table.scrollTo(self.model.index(self.model.rows.index((bad[0] - 1, -1)), 1),
                                QAbstractItemView.ScrollHint.PositionAtTop)
            shown = ", ".join(map(str, bad[:30])) + (f" … (+{len(bad) - 30})" if len(bad) > 30 else "")
            QMessageBox.warning(self, title, self.T("dup_violate", groups=shown))
            return
        drop = core.dropped(self.model.groups)
        if not drop:
            QMessageBox.information(self, title, self.T("dup_nothing"))
            return
        r = QMessageBox.question(self, title, self.T("dup_confirm", n=len(drop), rb=sum(x["rb"] for x in drop)))
        if r == QMessageBox.StandardButton.Yes:
            self.accept()

    def reject(self):  # an accidental Esc after a long scan does not lose results immediately
        r = QMessageBox.question(self, self.T("dup_title"), self.T("dup_discard"))
        if r == QMessageBox.StandardButton.Yes:
            super().reject()


# ====================================================================== tag / playlist
class TrackList(QListWidget):
    digit = pyqtSignal(int)
    google = pyqtSignal()
    play = pyqtSignal()
    skip = pyqtSignal(int)

    def keyPressEvent(self, e):
        k, mods = e.key(), e.modifiers()
        base = Qt.Key.Key_1.value
        if base <= k <= base + 8 and not (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)):
            self.digit.emit(k - base)
            return
        if k == Qt.Key.Key_G.value and (mods & Qt.KeyboardModifier.ControlModifier):
            self.google.emit()
            return
        if k == Qt.Key.Key_Space.value:
            if not e.isAutoRepeat():
                self.play.emit()
            return
        if k in (Qt.Key.Key_Left.value, Qt.Key.Key_Right.value):
            self.skip.emit(-10 if k == Qt.Key.Key_Left.value else 10)
            return
        super().keyPressEvent(e)


NUMS_ROLE = Qt.ItemDataRole.UserRole + 1  # playlist number string; None = draw normally


class TrackDelegate(QStyledItemDelegate):
    """Track row: a small left column lists the playlists containing the track, then the name."""
    NUM_W = 54

    def paint(self, p, option, index):
        nums = index.data(NUMS_ROLE)
        if nums is None:
            super().paint(p, option, index)
            return
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text, opt.text = opt.text, ""
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, p, opt.widget)  # background
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        r = opt.rect.adjusted(8, 0, -8, 0)
        left = Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft
        p.save()
        small = QFont(opt.font)
        small.setPixelSize(10)
        small.setBold(True)
        p.setFont(small)
        p.setPen(C("on_accent" if selected else "accent"))
        shown = QFontMetrics(small).elidedText(nums, Qt.TextElideMode.ElideRight, self.NUM_W - 6)
        p.drawText(r.adjusted(0, 0, self.NUM_W - r.width(), 0), left, shown)
        p.setFont(opt.font)
        p.setPen(C("on_accent" if selected else "text"))
        name = r.adjusted(self.NUM_W, 0, 0, 0)
        p.drawText(name, left, QFontMetrics(opt.font).elidedText(text, Qt.TextElideMode.ElideRight, name.width()))
        p.restore()


class XmlLoader(QObject):
    """Read rekordbox.xml in a background thread so the window shows immediately."""
    done = pyqtSignal(int, object, str)  # (request id, track list, error)

    def start(self, token, path):
        def work():
            try:
                result = (tagmod.load_tracks(path), "")
            except Exception as e:
                result = ([], str(e) or type(e).__name__)
            try:
                self.done.emit(token, *result)
            except RuntimeError:
                pass  # window already closed
        threading.Thread(target=work, daemon=True).start()


class TagPanel(QWidget):
    """Library inside the main window: player on top, below it folder tree | track list |
    playlists + Google search. Browse by rekordbox.xml or by folders on disk. Never touches Rekordbox."""
    SHOW_LIMIT = 1000  # max tracks shown at once

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.T = win.T
        self.store = tagmod.TagStore()
        self.tracks, self.nodes = [], []
        self.xml_map = {}  # folder mode: track key -> track in XML (for BPM/key)
        self.edited = {}  # track key -> {bpm, key} just edited in the app (the XML is older)
        self._xml_token = 0
        self.xml_loader = XmlLoader(self)
        self.xml_loader.done.connect(self._xml_loaded)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)

        self.player = PlayerBar(win)
        lay.addWidget(self.player)

        r1 = QHBoxLayout()
        r1.setSpacing(10)
        title = QLabel()
        title.setObjectName("h2")
        win.bind(title.setText, "tag_title")
        self.ed_search = QLineEdit()
        win.bind(self.ed_search.setPlaceholderText, "tag_search_ph")
        self.btn_reload = FluentButton("", "standard")
        win.bind(self.btn_reload.setText, "tag_reload")
        r1.addWidget(title)
        r1.addWidget(self.ed_search, 1)
        r1.addWidget(self.btn_reload)
        lay.addLayout(r1)

        rm = QHBoxLayout()
        rm.setSpacing(8)
        self.seg_browse = Segmented([("xml", ""), ("folder", "")])
        self.seg_browse.select(win.S["browse"] if win.S["browse"] == "folder" else "xml")
        win.bind(lambda s: self.seg_browse.set_label("xml", s), "br_xml")
        win.bind(lambda s: self.seg_browse.set_label("folder", s), "br_folder")
        self.btn_browse = FluentButton("", "standard")
        win.bind(self.btn_browse.setText, "br_pick")
        self.btn_browse.setVisible(self.folder_mode())
        rm.addWidget(self.seg_browse)
        rm.addWidget(self.btn_browse)
        rm.addStretch(1)
        lay.addLayout(rm)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.sw_new = ToggleSwitch()
        self.sw_new.set_checked_instant(False)
        l1 = QLabel()
        l1.setObjectName("sub")
        win.bind(l1.setText, "tag_only_new")
        self.sw_sub = ToggleSwitch()
        self.sw_sub.set_checked_instant(False)
        l2 = QLabel()
        l2.setObjectName("sub")
        win.bind(l2.setText, "tag_recursive")
        self.lbl_count = QLabel("")
        self.lbl_count.setObjectName("sub")
        for w in (self.sw_new, l1, self.sw_sub, l2):
            r2.addWidget(w)
        r2.addStretch(1)
        r2.addWidget(self.lbl_count)
        lay.addLayout(r2)

        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(16)
        self.tree.setAnimated(True)
        self.lst = TrackList()
        self.lst.setUniformItemSizes(True)
        self.lst.setItemDelegate(TrackDelegate(self.lst))

        side = Card()
        self.lbl_name = QLabel("")
        self.lbl_name.setObjectName("rowtitle")
        self.lbl_name.setWordWrap(True)
        self.lbl_info = QLabel("")
        self.lbl_info.setObjectName("sub")
        side.lay.addWidget(self.lbl_name)
        side.lay.addWidget(self.lbl_info)
        self.lbl_q = QLabel("")
        self.lbl_q.setObjectName("sub")
        self.lbl_q.setWordWrap(True)
        side.lay.addWidget(self.lbl_q)
        self.btn_google = FluentButton("", "accent")
        win.bind(self.btn_google.setText, "tag_google")
        side.lay.addWidget(self.btn_google)
        head = QHBoxLayout()
        cap = QLabel()
        cap.setObjectName("rowtitle")
        win.bind(cap.setText, "pl_header")
        self.btn_more = FluentButton("⋯", "subtle")
        self.btn_more.setFixedSize(44, 30)
        win.bind(self.btn_more.setToolTip, "opt_title")
        head.addWidget(cap)
        head.addStretch(1)
        head.addWidget(self.btn_more)
        side.lay.addLayout(head)
        self.chip_area = SmoothScrollArea()
        self.chip_area.setWidgetResizable(True)
        host = QWidget()
        host.setObjectName("host")
        self.chips = QVBoxLayout(host)
        self.chips.setContentsMargins(0, 0, 6, 0)
        self.chips.setSpacing(6)
        self.chip_area.setWidget(host)
        side.lay.addWidget(self.chip_area, 1)
        self.lbl_none = QLabel()
        self.lbl_none.setObjectName("sub")
        self.lbl_none.setWordWrap(True)
        win.bind(self.lbl_none.setText, "tag_none")
        side.lay.addWidget(self.lbl_none)
        row = QHBoxLayout()
        self.btn_add = FluentButton("", "standard")
        self.btn_del = FluentButton("", "subtle")
        win.bind(self.btn_add.setText, "tag_add")
        win.bind(self.btn_del.setText, "tag_del")
        row.addWidget(self.btn_add)
        row.addWidget(self.btn_del)
        side.lay.addLayout(row)
        self.btn_export = FluentButton("", "standard")
        win.bind(self.btn_export.setText, "tag_export")
        side.lay.addWidget(self.btn_export)

        sp = QSplitter(Qt.Orientation.Horizontal)
        sp.setChildrenCollapsible(False)
        sp.addWidget(self.tree)
        sp.addWidget(self.lst)
        sp.addWidget(side)
        sp.setSizes([230, 330, 300])
        sp.setStretchFactor(1, 1)
        lay.addWidget(sp, 1)

        self.lbl_status = QLabel("")
        self.lbl_status.setObjectName("sub")
        self.lbl_status.setWordWrap(True)
        lay.addWidget(self.lbl_status)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self.refill)
        self.ed_search.textChanged.connect(lambda _t: self._timer.start())
        self.sw_new.toggled.connect(lambda _on: self.refill())
        self.sw_sub.toggled.connect(lambda _on: self.rescan())
        self.seg_browse.changed.connect(self.set_browse)
        self.btn_browse.clicked.connect(self.pick_browse)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.currentItemChanged.connect(lambda *_a: self.rescan())
        self.lst.currentItemChanged.connect(lambda *_a: self.show_track())
        self.lst.digit.connect(self.toggle)
        self.lst.google.connect(self.do_google)
        self.lst.play.connect(self.player.play_pause)
        self.lst.skip.connect(self.player.skip)
        self.lst.itemDoubleClicked.connect(self._play_item)
        self.lst.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.lst.customContextMenuRequested.connect(self.track_menu)
        self.btn_google.clicked.connect(self.do_google)
        self.btn_add.clicked.connect(self.add_list)
        self.btn_del.clicked.connect(self.del_list)
        self.btn_export.clicked.connect(self.export)
        self.btn_reload.clicked.connect(self.reload)
        self.btn_more.clicked.connect(self.show_options)
        self.build_chips()

    # ---- load data ----
    def reload(self):
        xml = self.win.ed_xml.text().strip()
        self.player.unload()
        self._xml_token += 1  # discard results of the previous load
        self.tracks, self.nodes = [], []
        self.xml_map, self.edited = {}, {}
        self.tree.blockSignals(True)
        self.tree.clear()
        if self.folder_mode():
            self._reload_folders(xml)
            return
        if not os.path.isfile(xml):
            self.tree.blockSignals(False)
            self.lbl_status.setText(self.T("tag_need_xml"))
            self.refill()
            return
        self.tree.blockSignals(False)
        self.refill()
        self.lbl_status.setText(self.T("tag_loading"))
        self.xml_loader.start(self._xml_token, xml)

    def _xml_loaded(self, token, tracks, error):
        if token != self._xml_token:
            return
        if self.folder_mode():  # only BPM/key needed; a broken XML does not affect browsing
            self.xml_map = {t["key"]: t for t in tracks}
            for t in self.tracks:
                x = self.xml_map.get(t["key"])
                if x:
                    t["id"], t["bpm"], t["tonality"] = x["id"], x["bpm"], x["tonality"]
            self.show_track()
            return
        if error:
            self.lbl_status.setText(self.T("tag_load_err", e=error))
            return
        self.tree.blockSignals(True)
        self.tree.clear()
        self.tracks, self.nodes = tracks, []
        self.xml_map = {t["key"]: t for t in tracks}
        self.build_tree()
        self.tree.blockSignals(False)
        self.lbl_status.setText(self.T("tag_hint"))
        self.refill()

    def build_tree(self):
        all_it = QTreeWidgetItem([self.T("tag_all")])
        all_it.setData(0, Qt.ItemDataRole.UserRole, -1)
        self.tree.addTopLevelItem(all_it)
        nodes_root = tagmod.build_tree(self.tracks)

        def add(parent, node):
            nid = len(self.nodes)
            self.nodes.append(node)
            it = QTreeWidgetItem([f"{node['name']}  ({node['total']})"])
            it.setData(0, Qt.ItemDataRole.UserRole, nid)
            it.setToolTip(0, node["path"] or node["name"])
            if parent is None:
                self.tree.addTopLevelItem(it)
            else:
                parent.addChild(it)
            for c in node["children"]:
                add(it, c)
            return it
        if nodes_root["name"]:
            root_it = add(None, nodes_root)
            root_it.setExpanded(True)
            first = root_it.child(0) if root_it.childCount() else root_it
        else:  # drives with no common root: show each drive
            first = None
            for c in nodes_root["children"]:
                it = add(None, c)
                it.setExpanded(True)
                first = first or it
        self.tree.setCurrentItem(first or all_it)

    # ---- browse folders ----
    def folder_mode(self):
        return self.win.S["browse"] == "folder"

    def set_browse(self, mode):
        self.win.S.set("browse", mode)
        self.btn_browse.setVisible(mode == "folder")
        self.ed_search.clear()
        self.reload()

    def pick_browse(self):
        d = QFileDialog.getExistingDirectory(self, self.T("br_pick"), self.win.S["browse_dir"])
        if d:
            self.win.S.set("browse_dir", d.replace("\\", "/"))
            self.reload()

    def _reload_folders(self, xml):
        self.xml_map = {}
        if os.path.isfile(xml):
            self.xml_loader.start(self._xml_token, xml)
        for d in tagmod.drives():
            self.tree.addTopLevelItem(self._dir_item(d, d))
        target = next((d for d in (self.win.S["browse_dir"], self.win.ed_folder.text().strip(),
                                   os.path.expanduser("~")) if d and os.path.isdir(d)), "")
        item = self._reveal(target)
        if item is not None:
            self.tree.setCurrentItem(item)
        self.tree.blockSignals(False)
        self.lbl_status.setText(self.T("tag_hint"))
        self.rescan()
        if item is not None:
            QTimer.singleShot(0, self._scroll_to_current)

    def _scroll_to_current(self):
        it = self.tree.currentItem()
        if it is not None:
            self.tree.scrollToItem(it)

    def _dir_item(self, name, path):
        it = QTreeWidgetItem([name])
        it.setData(0, Qt.ItemDataRole.UserRole, path)
        it.setToolTip(0, path)
        it.addChild(QTreeWidgetItem([""]))  # lazy children: read from disk only when expanded
        return it

    def _expand(self, item):
        if not self.folder_mode() or item.childCount() != 1:
            return
        if item.child(0).data(0, Qt.ItemDataRole.UserRole) is not None:
            return
        item.takeChild(0)
        for name, path in tagmod.list_subdirs(item.data(0, Qt.ItemDataRole.UserRole)):
            item.addChild(self._dir_item(name, path))

    def _reveal(self, target):
        """Expand the tree to the target folder, return the deepest item found."""
        if not target:
            return None

        def norm(x):
            return os.path.normcase(os.path.abspath(x))
        want = norm(target)
        nodes = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        found = None
        while nodes:
            for it in nodes:
                here = norm(it.data(0, Qt.ItemDataRole.UserRole))
                if want == here or want.startswith(os.path.join(here, "")):
                    found = it
                    break
            else:
                break
            if want == norm(found.data(0, Qt.ItemDataRole.UserRole)):
                break
            self._expand(found)
            found.setExpanded(True)
            nodes = [found.child(i) for i in range(found.childCount())]
        return found

    def rescan(self):
        """Folder / option changed: re-read the file list (folder mode) and filter again."""
        if self.folder_mode():
            it = self.tree.currentItem()
            d = it.data(0, Qt.ItemDataRole.UserRole) if it is not None else None
            files, cut = [], False
            if isinstance(d, str):
                self.win.S.set("browse_dir", d)
                files, cut = tagmod.list_audio(d, self.sw_sub.isChecked())
            self.tracks = []
            for f in files:
                t = tagmod.make_track(f)
                x = self.xml_map.get(t["key"])
                if x:
                    t["id"], t["bpm"], t["tonality"] = x["id"], x["bpm"], x["tonality"]
                self.tracks.append(t)
            self.tracks.sort(key=lambda t: t["stem"].lower())
            self.lbl_status.setText(self.T("br_cut", n=len(files)) if cut else self.T("tag_hint"))
        self.refill()

    # ---- list ----
    def _decorate(self, item, t):
        nums = self.store.numbers(t["key"])
        if self.store.show_nums:
            item.setText(t["stem"])
            item.setData(NUMS_ROLE, " ".join(map(str, nums)))
        else:
            item.setText(("●  " if nums else "     ") + t["stem"])
            item.setData(NUMS_ROLE, None)

    def redraw_list(self):
        """# redraw numbers / marks without changing the selection"""
        for r in range(self.lst.count()):
            it = self.lst.item(r)
            self._decorate(it, self.tracks[it.data(Qt.ItemDataRole.UserRole)])

    def _pool(self):
        if self.folder_mode():
            return range(len(self.tracks))
        it = self.tree.currentItem()
        nid = it.data(0, Qt.ItemDataRole.UserRole) if it is not None else -1
        if not isinstance(nid, int) or nid < 0 or nid >= len(self.nodes):
            return range(len(self.tracks))
        node = self.nodes[nid]
        return tagmod.subtree_indices(node) if self.sw_sub.isChecked() else node["direct"]

    def refill(self):
        q = self.ed_search.text().strip().lower()
        only_new = self.sw_new.isChecked()
        pool = self._pool()
        self.lst.setUpdatesEnabled(False)
        self.lst.clear()
        shown = 0
        for i in pool:
            t = self.tracks[i]
            if q and q not in t["search"]:
                continue
            if only_new and self.store.in_any(t["key"]):
                continue
            if shown >= self.SHOW_LIMIT:
                break
            it = QListWidgetItem()
            self._decorate(it, t)
            it.setData(Qt.ItemDataRole.UserRole, i)
            self.lst.addItem(it)
            shown += 1
        self.lst.setUpdatesEnabled(True)
        self.lbl_count.setText(self.T("tag_count", shown=shown, total=len(pool)))
        if shown:
            self.lst.setCurrentRow(0)
        else:
            self.show_track()

    def current(self):
        it = self.lst.currentItem()
        idx = it.data(Qt.ItemDataRole.UserRole) if it is not None else None
        return self.tracks[idx] if isinstance(idx, int) and 0 <= idx < len(self.tracks) else None

    def update_preview(self):
        t = self.current()
        self.lbl_q.setText("" if t is None else self.T("tag_preview", q=self._query(t)))

    def _query(self, t):
        s = self.store
        return tagmod.search_query(t["stem"], s.extra, s.title_only, s.prefix)

    def show_track(self):
        t = self.current()
        if t is None:
            self.lbl_name.setText("")
            self.lbl_info.setText("")
        else:
            self.lbl_name.setText(t["stem"])
            if self.folder_mode() and self.xml_map and t["key"] not in self.xml_map:
                self.lbl_info.setText(self.T("br_not_xml"))
            else:
                self.lbl_info.setText(self.T("tag_info", bpm=t["bpm"][:6] or "?", key=t["tonality"] or "?"))
        self.update_preview()
        self.build_chips()
        if t is not None:
            row = self.lst.currentRow()
            ahead = []
            for r in range(row + 1, min(row + 4, self.lst.count())):
                i = self.lst.item(r).data(Qt.ItemDataRole.UserRole)
                ahead.append(self.tracks[i]["path"])
            self.player.set_track(t["path"], ahead)

    def _play_item(self, _item):
        t = self.current()
        if t is not None:
            self.player.play_track(t["path"])

    # ---- context menu: track ----
    def track_menu(self, pos):
        it = self.lst.itemAt(pos)
        if it is None:
            return
        self.lst.setCurrentItem(it)
        t = self.current()
        if t is None:
            return
        m = QMenu(self)
        self.win.add_file_actions(m, self, t["path"], t["key"] in self.xml_map)
        m.addSeparator()
        m.addAction(self.T("tag_google")).triggered.connect(lambda _=False: self.do_google())
        m.exec(self.lst.viewport().mapToGlobal(pos))

    def file_renamed(self, old_path, new_path):
        old = tagmod.make_track(old_path)["key"]
        new = tagmod.make_track(new_path)
        self.store.rename_track(old, new["key"], new_path)
        self.store.save()
        x = self.xml_map.get(old) or {}
        keep = {k: v for k, v in (("bpm", x.get("bpm")), ("key", x.get("tonality"))) if v}
        keep.update(self.edited.pop(old, {}))
        if keep:
            self.edited[new["key"]] = keep
        for i, t in enumerate(self.tracks):
            if t["key"] == old:
                self.tracks[i] = dict(new, id=t["id"], bpm=t["bpm"], tonality=t["tonality"])
                for r in range(self.lst.count()):
                    if self.lst.item(r).data(Qt.ItemDataRole.UserRole) == i:
                        self._decorate(self.lst.item(r), self.tracks[i])
        self.lbl_status.setText(self.T("ren_done", name=new["file"]))

    def file_tagged(self, path, changes):
        key = tagmod.make_track(path)["key"]
        new = {k: changes[k] for k in ("bpm", "key") if k in changes}
        if new:
            self.edited.setdefault(key, {}).update(new)
            for t in self.tracks:
                if t["key"] == key:
                    t["bpm"] = new.get("bpm", t["bpm"])
                    t["tonality"] = new.get("key", t["tonality"])
        self.lbl_status.setText(self.T("tags_done", name=os.path.basename(path)))

    # ---- context menu: playlist ----
    def chip_menu(self, name, global_pos):
        if name not in self.store.lists:
            return
        m = QMenu(self)
        items = [("pl_view", self.view_list), ("pl_rename", self.rename_list)]
        if self.store.sort and name in self.store.manual:
            items.append(("pl_use_default", self.use_default))
        for key, slot in items:
            m.addAction(self.T(key)).triggered.connect(lambda _=False, f=slot: f(name))
        others = [n for n in self.store.lists if n != name]
        if others:
            sub = m.addMenu(self.T("pl_merge"))
            for other in others:  # keep "&" in names from being read as a shortcut
                sub.addAction(other.replace("&", "&&")).triggered.connect(
                    lambda _=False, b=other: self.merge_lists(name, b))
        m.addSeparator()
        m.addAction(self.T("pl_delete")).triggered.connect(lambda _=False: self.delete_list(name))
        m.exec(global_pos)

    def use_default(self, name):
        self.store.manual.discard(name)
        self.store.save()

    # ---- ... button: playlist options ----
    def options_menu(self):
        s, T = self.store, self.T
        m = QMenu(self)
        sort = m.addMenu(T("opt_sort"))
        for how in ("",) + tagmod.SORTS:
            a = sort.addAction(T("opt_sort_" + (how or "none")))
            a.setCheckable(True)
            a.setChecked(s.sort == how)
            a.triggered.connect(lambda _=False, h=how: self.set_option("sort", h))
        a = m.addAction(T("opt_reset"))
        a.setEnabled(bool(s.sort and s.manual))
        a.triggered.connect(lambda _=False: self.set_option("manual", set()))
        m.addSeparator()
        for attr in ("prefix", "extra"):
            a = m.addAction(T("opt_" + attr, v=getattr(s, attr) or T("opt_empty")))
            a.triggered.connect(lambda _=False, k=attr: self.ask_option(k))
        for attr in ("title_only", "show_nums"):
            a = m.addAction(T("opt_" + attr))
            a.setCheckable(True)
            a.setChecked(getattr(s, attr))
            a.triggered.connect(lambda on=False, k=attr: self.set_option(k, bool(on)))
        return m

    def show_options(self):
        m = self.options_menu()
        m.exec(self.btn_more.mapToGlobal(self.btn_more.rect().bottomLeft()))
        m.deleteLater()

    def ask_option(self, attr):
        title = self.T("opt_title")
        text, ok = QInputDialog.getText(self, title, self.T("opt_ask_" + attr), QLineEdit.EchoMode.Normal,
                                        getattr(self.store, attr))
        if ok:
            self.set_option(attr, text.strip())

    def set_option(self, attr, value):
        setattr(self.store, attr, value)
        self.store.save()
        self.redraw_list()
        self.update_preview()

    def view_list(self, name):
        dlg = PlaylistDialog(self.win, name)
        dlg.exec()
        dlg.deleteLater()
        row = self.lst.currentRow()
        self.refill()  # the track may have been removed / the file renamed
        if 0 <= row < self.lst.count():
            self.lst.setCurrentRow(row)
        self.build_chips()

    def rename_list(self, name):
        title = self.T("pl_rename")
        new, ok = QInputDialog.getText(self, title, self.T("tag_add_ph"), QLineEdit.EchoMode.Normal, name)
        if not ok or new.strip() == name:
            return
        if self.store.rename_list(name, new):
            self.store.save()
            self.build_chips()
        elif new.strip():
            QMessageBox.warning(self, title, self.T("pl_exists"))

    def merge_lists(self, first, second):
        title = self.T("pl_merge_title")
        new, ok = QInputDialog.getText(self, title, self.T("pl_merge_name", a=first, b=second),
                                       QLineEdit.EchoMode.Normal, f"{first} + {second}")
        new = new.strip()
        if not ok or not new:
            return
        if new in self.store.lists and new not in (first, second):
            QMessageBox.warning(self, title, self.T("pl_exists"))
            return
        B = QMessageBox.StandardButton
        r = QMessageBox.question(self, title, self.T("pl_merge_keep", a=first, b=second),
                                 B.Yes | B.No | B.Cancel, B.Yes)
        if r == B.Cancel:
            return
        if self.store.merge(first, second, new, keep_sources=r == B.Yes):
            self.store.save()
            self.refill()
            self.build_chips()

    def delete_list(self, name):
        r = QMessageBox.question(self, self.T("tag_del_title"), self.T("tag_del_confirm", name=name))
        if r == QMessageBox.StandardButton.Yes:
            self.store.remove_list(name)
            self.store.save()
            self.refill()
            self.build_chips()

    # ---- playlists ----
    def build_chips(self):
        while self.chips.count():
            w = self.chips.takeAt(0).widget()
            if w is not None:
                w.deleteLater()
        t = self.current()
        for i, name in enumerate(self.store.lists):
            on = t is not None and self.store.has(name, t["key"])
            b = Chip(f"{i + 1}   {name}   ({self.store.count(name)})", "accent" if on else "standard", name)
            b.setToolTip(self.T("pl_chip_tip"))
            b.reordered.connect(self.chips_reordered)
            b.clicked.connect(lambda _=False, k=i: self.toggle(k))
            b.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
            b.customContextMenuRequested.connect(
                lambda pos, w=b, n=name: self.chip_menu(n, w.mapToGlobal(pos)))
            self.chips.addWidget(b)
        self.chips.addStretch(1)
        self.lbl_none.setVisible(not self.store.lists)

    def chips_reordered(self):
        widgets = (self.chips.itemAt(i).widget() for i in range(self.chips.count()))
        self.store.reorder_lists([w.list_name for w in widgets if isinstance(w, Chip)])
        self.store.save()
        self.redraw_list()  # numbers next to track names follow along
        self.build_chips()

    def toggle(self, idx):
        t = self.current()
        if t is None or idx >= len(self.store.lists):
            return
        self.store.toggle(self.store.lists[idx], t["key"], t["path"])
        self.store.save()
        it = self.lst.currentItem()
        if self.sw_new.isChecked() and self.store.in_any(t["key"]):
            row = self.lst.currentRow()
            self.lst.takeItem(row)  # 'not in any playlist' mode: after assigning, jump to the next track
            self.lst.setCurrentRow(min(row, self.lst.count() - 1))
        elif it is not None:
            self._decorate(it, t)
        self.show_track()

    def add_list(self):
        name, ok = QInputDialog.getText(self, self.T("tag_add_title"), self.T("tag_add_ph"))
        if ok and self.store.add_list(name):
            self.store.save()
            self.build_chips()

    def del_list(self):
        if not self.store.lists:
            return
        name, ok = QInputDialog.getItem(self, self.T("tag_del_title"), self.T("tag_del_pick"),
                                        self.store.lists, 0, False)
        if ok:
            self.delete_list(name)

    # ---- google / export ----
    def do_google(self):
        t = self.current()
        if t is None:
            return
        q = self._query(t)
        QApplication.clipboard().setText(q)
        webbrowser.open(tagmod.google_url(q))
        self.lbl_status.setText(self.T("tag_copied", q=q))

    def export(self):
        title = self.T("tag_export")
        if not any(self.store.members.get(n) for n in self.store.lists):
            QMessageBox.information(self, title, self.T("tag_export_empty"))
            return
        S = self.win.S
        labels = {"xml": self.T("exp_xml"), "m3u8": self.T("exp_m3u8"), "m3u": "M3U", "pls": "PLS"}
        keys = list(tagmod.FORMATS)
        cur = keys.index(S["export_fmt"]) if S["export_fmt"] in keys else 0
        choice, ok = QInputDialog.getItem(self, title, self.T("exp_pick"), [labels[k] for k in keys], cur, False)
        if not ok:
            return
        fmt = next(k for k in keys if labels[k] == choice)
        folder = QFileDialog.getExistingDirectory(self, self.T("exp_dir"), S["export_dir"])
        if not folder:
            return
        S.set("export_fmt", fmt)
        S.set("export_dir", folder)
        files = [] if fmt == "xml" else tagmod.playlist_files(folder, self.store, fmt)  # XML: updating in place is normal
        old = [os.path.basename(f) for _n, f in files if os.path.exists(f)]
        if old:
            r = QMessageBox.question(self, title, self.T("exp_overwrite", files="\n".join(old[:15]), n=len(old)))
            if r != QMessageBox.StandardButton.Yes:
                return
        try:
            r = tagmod.export_playlists(folder, self.store, fmt, self.win.ed_xml.text().strip(),
                                        self.xml_map or None, self.edited)
        except Exception as e:
            QMessageBox.warning(self, title, self.T("tag_export_err", e=e))
            return
        if fmt == "xml":
            text = self.T("exp_xml_ok", path=os.path.join(folder, tagmod.XML_NAME).replace("/", os.sep), **r)
        else:
            text = self.T("tag_export_ok", path=folder, **r)
        QMessageBox.information(self, title, text)


# ====================================================================== main window
class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.S = Settings()
        self.q = deque()
        self._prog = (0, 0)
        self.running = False
        self.closing = False
        self.worker = None
        self.engine = None
        self.stop_ev = threading.Event()
        self.opt = None
        self._shown_once = False
        self._status_kind = "idle"
        self._binds = []
        self.covers = CoverStore(self)
        self._cover_seed = None
        self._wall_seed = False  # False = wallpaper not read yet
        self._theme_timer = QTimer(self)  # change color only once when skipping through many tracks
        self._theme_timer.setSingleShot(True)
        self._theme_timer.setInterval(350)
        self._theme_timer.timeout.connect(self.apply_theme)
        self.setAcceptDrops(True)
        self.resize(1400, 840)
        self.setMinimumSize(1120, 700)
        self.setWindowTitle("Ultimate Library Plus")
        self._build()
        self.retranslate()
        self.apply_theme()
        self.timer = QTimer(self)
        self.timer.setInterval(60)
        self.timer.timeout.connect(self._tick)

    # ---- helpers ----
    def T(self, _key, /, **kw):
        return core.tr(self.S["lang"], _key, **kw)

    def bind(self, setter, key):
        self._binds.append((setter, key))

    def retranslate(self):
        for setter, key in self._binds:
            setter(self.T(key))
        if not self.running:
            self.set_status("st_idle", "idle")
        if self.opt is not None:
            self.opt.retranslate()

    # ---- UI ----
    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 22)
        root.setSpacing(12)

        head = QHBoxLayout()
        titles = QVBoxLayout()
        titles.setSpacing(0)
        h1 = QLabel("Ultimate Library Plus")
        h1.setObjectName("h1")
        sub = QLabel()
        sub.setObjectName("sub")
        self.bind(sub.setText, "app_sub")
        titles.addWidget(h1)
        titles.addWidget(sub)
        head.addLayout(titles, 1)
        self.btn_opt = FluentButton("", "subtle")
        self.btn_opt.clicked.connect(self.open_options)
        self.bind(lambda s: self.btn_opt.setText("⚙  " + s), "options")
        head.addWidget(self.btn_opt, 0, Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)
        cols = QHBoxLayout()
        cols.setSpacing(16)
        left = QVBoxLayout()
        left.setSpacing(12)

        # source
        src = Card()
        grid_rows = []
        for key, ph, pick, setting in (("folder", "ph_folder", self.pick_folder, "folder"),
                                       ("xml", "ph_xml", self.pick_xml, "xml")):
            r = QHBoxLayout()
            r.setSpacing(10)
            lbl = QLabel()
            lbl.setMinimumWidth(120)
            self.bind(lbl.setText, key)
            ed = QLineEdit(self.S[setting])
            self.bind(ed.setPlaceholderText, ph)
            ed.editingFinished.connect(lambda k=setting, e=ed: self.S.set(k, e.text().strip()))
            btn = FluentButton("", "standard")
            btn.clicked.connect(pick)
            self.bind(btn.setText, "choose")
            r.addWidget(lbl)
            r.addWidget(ed, 1)
            r.addWidget(btn)
            src.lay.addLayout(r)
            grid_rows.append(ed)
        self.ed_folder, self.ed_xml = grid_rows
        self.ed_xml.editingFinished.connect(self.tags_reload)
        left.addWidget(src)

        # actions
        act = Card()
        top = QHBoxLayout()
        top.setSpacing(12)
        self.sw_dry = ToggleSwitch()
        self.sw_dry.set_checked_instant(True)
        dl = QVBoxLayout()
        dl.setSpacing(0)
        dt = QLabel()
        dt.setObjectName("rowtitle")
        dd = QLabel()
        dd.setObjectName("sub")
        self.bind(dt.setText, "dry")
        self.bind(dd.setText, "dry_desc")
        dl.addWidget(dt)
        dl.addWidget(dd)
        top.addWidget(self.sw_dry)
        top.addLayout(dl, 1)
        act.lay.addLayout(top)
        btns = QHBoxLayout()
        btns.setSpacing(8)
        btns2 = QHBoxLayout()
        btns2.setSpacing(8)
        self.btn_start = FluentButton("", "accent")
        self.btn_undo = FluentButton("", "standard")
        self.btn_na = FluentButton("", "standard")
        self.btn_cover = FluentButton("", "standard")
        self.btn_dups = FluentButton("", "standard")
        self.btn_stop = FluentButton("", "danger")
        self.btn_stop.setEnabled(False)
        for b, key, mode in ((self.btn_start, "start", "run"), (self.btn_undo, "undo", "undo"),
                             (self.btn_na, "noaccent", "noaccent"), (self.btn_cover, "cover", "cover"),
                             (self.btn_dups, "dups", "dups")):
            self.bind(b.setText, key)
            b.clicked.connect(lambda _=False, m=mode: self.begin(m))
            (btns2 if mode == "dups" else btns).addWidget(b)
        btns.addStretch(1)
        btns2.addStretch(1)
        self.bind(self.btn_stop.setText, "stop")
        self.btn_stop.clicked.connect(self.request_stop)
        btns2.addWidget(self.btn_stop)
        act.lay.addLayout(btns)
        act.lay.addLayout(btns2)
        left.addWidget(act)

        # progress
        prog = Card(margins=(16, 12, 16, 12))
        line = QHBoxLayout()
        self.lbl_status = QLabel()
        self.lbl_status.setObjectName("status")
        self.lbl_pct = QLabel("")
        self.lbl_pct.setObjectName("pct")
        line.addWidget(self.lbl_status, 1)
        line.addWidget(self.lbl_pct)
        prog.lay.addLayout(line)
        self.bar = ThinProgress()
        prog.lay.addWidget(self.bar)
        left.addWidget(prog)

        # log
        logcard = Card(margins=(4, 4, 4, 4))
        self.log = SmoothTextEdit()
        logcard.lay.addWidget(self.log)
        left.addWidget(logcard, 1)
        cols.addLayout(left, 4)
        self.tags = TagPanel(self)
        cols.addWidget(self.tags, 7)
        root.addLayout(cols, 1)

    # ---- settings ----
    def set_opt(self, key, value):
        self.S.set(key, value)
        if key == "lang":
            self.retranslate()
        elif key == "theme":
            self.apply_theme()
            if self.opt is not None:
                self.opt.accent.refresh(self.T)
        elif key == "accent":
            self._wall_seed = False  # selecting it again re-reads the new wallpaper
            if value == "cover":
                self.tags.player._show_cover()
            self.apply_theme()

    def accent_seed(self):
        a = self.S["accent"]
        if a == "cover":
            return self._cover_seed
        if a == "wallpaper":
            if self._wall_seed is False:
                self._wall_seed = wallpaper_seed()
            return self._wall_seed
        return themes.PRESETS.get(a)

    def on_cover(self, pixmap):
        """The player just showed a cover: in 'follow cover' mode take its color. No cover: keep the old color."""
        if pixmap is None or self.S["accent"] != "cover":
            return
        seed = image_seed(pixmap.toImage())
        if seed and not themes.similar(seed, self._cover_seed):
            self._cover_seed = seed
            self._theme_timer.start()

    def apply_theme(self):
        self._theme_timer.stop()
        THEME.set_mode(self.S["theme"], self.accent_seed())
        app = QApplication.instance()
        app.setPalette(build_palette(THEME.c))
        app.setStyleSheet(build_qss(THEME.c))
        for w in app.allWidgets():
            w.update()
        # very long log + frequent recolor from covers: skip re-highlighting to avoid stalls
        if self.S["accent"] != "cover" or self.log.document().blockCount() < 3000:
            self.log.highlighter.rehighlight()
        self._refresh_status_color()
        if self.isVisible():
            for w in app.topLevelWidgets():
                if w.isVisible() and (w is self or isinstance(w, QDialog)):
                    style_titlebar(w)

    def open_options(self):
        if self.opt is None:
            self.opt = OptionsDialog(self)
        self.opt.show()
        self.opt.raise_()
        self.opt.activateWindow()

    # ---- window events ----
    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), C("bg"))

    def showEvent(self, e):
        super().showEvent(e)
        style_titlebar(self)
        if not self._shown_once:
            self._shown_once = True
            QTimer.singleShot(50, self.tags_reload)  # paint the window first, then load

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        if self.running:
            return
        for u in e.mimeData().urls():
            p = u.toLocalFile()
            if os.path.isdir(p):
                self.ed_folder.setText(p)
                self.S.set("folder", p)
            elif p.lower().endswith(".xml"):
                self.ed_xml.setText(p)
                self.S.set("xml", p)
                self.tags_reload()

    def closeEvent(self, e):
        if self.running:
            e.ignore()
            self.closing = True
            self.request_stop()
            self.set_status("closing_wait", "warn")
            return
        if self.opt is not None:
            self.opt.close()
        self.tags.player.shutdown()
        self.covers.close()
        e.accept()

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, self.T("pick_folder"), self.ed_folder.text())
        if d:
            self.ed_folder.setText(d)
            self.S.set("folder", d)

    def pick_xml(self):
        p, _ = QFileDialog.getOpenFileName(self, self.T("pick_xml"), self.ed_xml.text(), "XML (*.xml)")
        if p:
            self.ed_xml.setText(p)
            self.S.set("xml", p)
            self.tags_reload()

    # ---- state ----
    def set_status(self, key, kind, **kw):
        self._status_kind = kind
        self.lbl_status.setText(self.T(key, **kw) if key else "")
        self._refresh_status_color()

    def _refresh_status_color(self):
        name = {"idle": "text2", "run": "text", "ok": "ok", "warn": "warn", "err": "err"}.get(
            self._status_kind, "text2")
        self.lbl_status.setStyleSheet(f"color: {THEME.c[name]};")

    def set_running(self, on):
        for b in (self.btn_start, self.btn_undo, self.btn_na, self.btn_cover, self.btn_dups):
            b.setEnabled(not on)
        self.btn_stop.setEnabled(on)
        self.ed_folder.setEnabled(not on)
        self.ed_xml.setEnabled(not on)
        self.sw_dry.setEnabled(not on)
        if on:
            self.covers.pause()
        else:
            self.covers.resume()
        self.tags.player.set_locked(on)
        if not on:
            if self.tags.folder_mode():
                self.tags.rescan()  # the file may have just been renamed
            else:
                self.tags.show_track()

    # ---- rename / edit tags ----
    def add_file_actions(self, menu, parent, path, in_rb, renamed=None, tagged=None, players=()):
        """Add rename / edit tags / open folder entries to the menu. players: players of the open dialog."""
        for key, slot in (("ctx_rename", lambda: self.rename_file(parent, path, in_rb, renamed, players)),
                          ("ctx_tags", lambda: self.edit_tags(parent, path, tagged, players))):
            a = menu.addAction(self.T(key))
            a.setEnabled(not self.running)  # no editing while files are being processed
            a.triggered.connect(lambda _=False, f=slot: f())
        menu.addAction(self.T("ctx_open")).triggered.connect(lambda _=False: open_in_folder(path))

    def _with_released(self, players, work):
        """Release every place holding the file open (Windows), run work(), then reopen."""
        for p in (self.tags.player,) + tuple(players):
            p.unload()
        self.covers.pause()
        try:
            return work()
        finally:
            self.covers.resume()

    def rename_file(self, parent, path, in_rb, renamed=None, players=()):
        title = self.T("ctx_rename")
        real = wavemod.resolve_path(path)
        if real is None:
            QMessageBox.warning(parent, title, self.T("file_missing", path=path))
            return
        stem = os.path.splitext(os.path.basename(real))[0]
        name, ok = QInputDialog.getText(parent, title, self.T("ren_label") + " " * 60,
                                        QLineEdit.EchoMode.Normal, stem)
        if not ok or not name.strip() or name.strip() == stem:
            return
        if in_rb and QMessageBox.question(parent, title, self.T("ren_rb")) != QMessageBox.StandardButton.Yes:
            return
        try:
            new = self._with_released(players, lambda: tagmod.rename_file(real, name))
        except FileExistsError:
            QMessageBox.warning(parent, title, self.T("ren_exists"))
        except Exception as e:
            QMessageBox.warning(parent, title, self.T("file_err", e=e))
        else:
            self.tags.file_renamed(path, new)
            if renamed:
                renamed(new)
        self.tags.show_track()

    def edit_tags(self, parent, path, tagged=None, players=()):
        title = self.T("ctx_tags")
        real = wavemod.resolve_path(path)
        if real is None:
            QMessageBox.warning(parent, title, self.T("file_missing", path=path))
            return
        try:
            old = core.read_tags(real)
        except Exception as e:
            QMessageBox.warning(parent, title, self.T("file_err", e=e))
            return
        dlg = TagDialog(self, parent, real, old)
        accepted = dlg.exec() == QDialog.DialogCode.Accepted
        changes = dlg.changes()
        dlg.deleteLater()
        if not accepted or not changes:
            return
        try:
            self._with_released(players, lambda: core.write_tags(real, changes))
        except Exception as e:
            QMessageBox.warning(parent, title, self.T("file_err", e=e))
        else:
            self.tags.file_tagged(path, changes)
            if tagged:
                tagged()
        self.tags.show_track()

    def tags_reload(self):
        if hasattr(self, "tags"):
            self.tags.reload()

    # ---- run ----
    def begin(self, mode):
        if self.running:
            return
        S = self.S
        folder = self.ed_folder.text().strip()
        if not os.path.isdir(folder):
            self.log.append_lines([self.T("no_folder")])
            self.set_status("no_folder", "err")
            return
        if mode == "noaccent" and not (S["na_meta"] or S["na_name"]):
            self.log.append_lines([self.T("na_none")])
            self.set_status("na_none", "warn")
            return
        if mode == "dups":
            dlg = DupScanDialog(self)
            if dlg.exec() != QDialog.DialogCode.Accepted:
                return
            dlg.save(S)
        S.set("folder", folder)
        S.set("xml", self.ed_xml.text().strip())
        opts = dict(folder=folder, xml=self.ed_xml.text().strip(), dry=self.sw_dry.isChecked(),
                    do_title=S["do_title"], do_rename=S["do_rename"], strip_old=S["strip_old"], do_cover=S["do_cover"],
                    cover_overwrite=S["cover_overwrite"], cover_default=S["cover_default"],
                    na_meta=S["na_meta"], na_name=S["na_name"], na_on_start=S["na_on_start"],
                    dup_tol=int(S["dup_tol"]), dup_name=S["dup_name"], dup_s2=S["dup_s2"], dup_s3=S["dup_s3"],
                    n=int(S["threads"]))
        self.start_job(mode, opts)

    def start_job(self, mode, opts):
        self.job = (mode, opts)
        self.log.clear()
        self.q.clear()
        self.stop_ev = threading.Event()
        self.engine = core.Engine(self.q.append, self._set_prog, self.stop_ev, self.S["lang"])
        self.worker = Worker(self.engine, mode, opts, self)
        self.worker.done.connect(self.on_done)
        self.running = True
        self._prog = (0, 0)
        self.t0 = time.time()
        self.bar.set_state("normal")
        self.bar.set_fraction(0.0)
        self.bar.set_indeterminate(True)
        self.lbl_pct.setText("")
        self.set_running(True)
        self.set_status("st_scan", "run")
        self.timer.start()
        self.worker.start()

    def _set_prog(self, i, total):
        self._prog = (i, total)

    def request_stop(self):
        if self.running and not self.stop_ev.is_set():
            self.stop_ev.set()
            self.btn_stop.setEnabled(False)
            self.bar.set_state("paused")
            self.set_status("st_stopping", "warn")

    def _tick(self):
        lines = []
        while self.q and len(lines) < 3000:
            lines.append(self.q.popleft())
        if lines:
            self.log.append_lines(lines)
        i, total = self._prog
        if self.running and not self.stop_ev.is_set():
            if total > 0:
                self.bar.set_indeterminate(False)
                self.bar.set_fraction(i / total)
                el = max(time.time() - self.t0, 0.001)
                rate = i / el
                eta = (total - i) / rate if rate > 0 else 0
                self.lbl_status.setText(self.T("st_run", i=i, total=total, rate=f"{rate:.1f}",
                                               eta=fmt_eta(eta)))
                self.lbl_pct.setText(f"{int(100 * i / total)}%")
        elif total > 0:
            self.bar.set_fraction(i / total)

    def on_done(self, stats):
        self.timer.stop()
        self._tick()
        while self.q:
            self.log.append_lines([self.q.popleft()])
        self.running = False
        self.bar.set_indeterminate(False)
        i, total = self._prog
        stopped = self.stop_ev.is_set()
        if stats.get("fatal") or stats.get("error"):
            self.bar.set_state("error")
            self.set_status("st_done", "warn")
            self.bar.set_fraction(1.0 if total else 0.0)
        elif stopped:
            self.bar.set_state("paused")
            self.set_status("st_stopped", "warn")
        else:
            self.bar.set_state("done")
            self.set_status("st_done", "ok")
            self.bar.set_fraction(1.0)
        self.lbl_pct.setText(f"{i}/{total}" if total else "")
        self.set_running(False)
        if self.worker is not None:
            self.worker.wait()
        if self.closing:
            self.close()
        elif stats.get("groups"):
            QTimer.singleShot(0, lambda: self.show_dups(stats["groups"], self.job[1]))

    def show_dups(self, groups, opts):
        self.tags.player.pause()
        dlg = DupDialog(self, groups, opts["folder"])
        ok = dlg.exec() == QDialog.DialogCode.Accepted
        dlg.deleteLater()  # fully destroy the table's player
        if ok:
            job = dict(folder=opts["folder"], groups=groups, dry=False, n=opts["n"])
            QTimer.singleShot(300, lambda: self.running or self.start_job("dups_apply", job))


# ====================================================================== main
_shown_errors = set()


def install_excepthook():
    def hook(et, ev, tb):
        msg = "".join(traceback.format_exception(et, ev, tb))
        try:
            d = os.path.dirname(core.settings_path())
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "error.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + msg + "\n")
        except Exception:
            pass
        if threading.current_thread() is not threading.main_thread():
            return  # e.g. audio thread: only log, never open a dialog from another thread
        sig = msg[-300:]
        if sig in _shown_errors:
            return
        _shown_errors.add(sig)
        try:
            QMessageBox.critical(None, "Ultimate Library Plus", msg[-1800:])
        except Exception:
            pass
    sys.excepthook = hook


def resource_path(name):
    """Path of a bundled file (running from .py or from the PyInstaller exe)."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, name)


def app_icon():
    """App icon: prefer the bundled app.ico; if missing, draw it in code (never fails)."""
    p = resource_path("app.ico")
    if os.path.exists(p):
        ic = QIcon(p)
        if not ic.isNull():
            return ic
    ic = QIcon()
    for sz in (16, 24, 32, 48, 64, 128, 256):
        pm = QPixmap(sz, sz)
        pm.fill(Qt.GlobalColor.transparent)
        p2 = QPainter(pm)
        p2.setRenderHint(QPainter.RenderHint.Antialiasing)
        g = QLinearGradient(0, 0, sz, sz)
        g.setColorAt(0, QColor("#0067c0"))
        g.setColorAt(1, QColor("#60cdff"))
        path = QPainterPath()
        path.addRoundedRect(QRectF(sz * 0.03, sz * 0.03, sz * 0.94, sz * 0.94), sz * 0.22, sz * 0.22)
        p2.fillPath(path, g)
        p2.setPen(QPen(QColor("white"), max(1.5, sz * 0.09)))
        p2.setBrush(Qt.BrushStyle.NoBrush)
        p2.drawEllipse(QRectF(sz * 0.2, sz * 0.3, sz * 0.26, sz * 0.26))
        p2.drawLine(int(sz * 0.44), int(sz * 0.52), int(sz * 0.8), int(sz * 0.78))
        p2.end()
        ic.addPixmap(pm)
    return ic


def set_taskbar_id():
    """Windows: separate the app from python.exe so the taskbar shows the app's own icon."""
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("UltimateLibraryPlus.App.1")
        except Exception:
            pass


def _selftest_gui(win):
    """Run the main UI paths with fake data (no settings written, no real files used)."""
    import sqlite3  # noqa: F401  (duplicate finder cache)
    tags = win.tags
    win.S.d["browse"] = "xml"
    track = tagmod.make_track("C:/selftest/a/bai.mp3")
    tags._xml_loaded(tags._xml_token, [track], "")
    tags.show_track()
    tags.player._ensure()
    tags.player.sync_output()
    item = dict(path=track["path"], name="bai", ver="", dur=200.0, size=1, ext=".mp3", br=320000.0, mtime=0)
    group = core.make_group(("name", "dur"), [item, dict(item, path="C:/selftest/b/bai.mp3")])
    DupScanDialog(win)
    OptionsDialog(win)
    TagDialog(win, win, track["path"], dict.fromkeys(core.TAG_FIELDS, "")).changes()
    QMenu(win).addAction("x")
    win.add_file_actions(QMenu(win), win, track["path"], True)
    store = tags.store  # modify in memory only and restore, never write playlists.json
    saved = store.lists, store.members, store.sort, store.manual, store.show_nums
    store.lists, store.members = ["selftest"], {"selftest": {track["key"]: None, "c:/selftest/b/bai.mp3": None}}
    store.sort, store.manual = "key", set()
    try:
        tags.build_chips()
        tags.options_menu()
        for nums in (True, False):  # really paint, to catch errors in the delegate
            store.show_nums = nums
            tags.redraw_list()
            tags.lst.resize(320, 200)
            tags.lst.grab()
        chip = tags.chips.itemAt(0).widget()
        chip.follow(10 ** 4)
        view = PlaylistDialog(win, "selftest")
        for how in ("name", "key", "bpm"):
            view.sort(how)
        view.table.selectRow(0)
        view.move_picked(1)
        view.reverse()
        view.table.selectRow(0)
        view.drop_rows(len(view.rows))
        view.remove_picked()
    finally:
        store.lists, store.members, store.sort, store.manual, store.show_nums = saved
        tags.build_chips()
    dlg = DupDialog(win, [group], "C:/selftest")
    for row in range(dlg.model.rowCount()):
        for col in range(dlg.model.columnCount()):
            dlg.model.data(dlg.model.index(row, col))
    dlg.model.set_all(True)
    dlg.model.best_all()
    dlg.update_total()
    for mode in PALETTES:
        win.S.d["theme"] = mode
        for accent in themes.CHOICES:
            win.S.d["accent"] = accent
            win.apply_theme()
    opts = OptionsDialog(win)
    opts.accent.select("violet")
    cover = QPixmap(8, 8)
    cover.fill(QColor("#c0392b"))
    win.on_cover(cover)
    win.apply_theme()
    if win._cover_seed is None:
        raise RuntimeError("could not get a color from the cover")
    opts.close()
    dlg.done(0)


def _selftest_tags():
    """Write and re-read tags on a real audio file (made with ffmpeg) -> catches mutagen problems at build time."""
    with tempfile.TemporaryDirectory() as d:
        for ext in ("mp3", "wav", "aiff", "flac", "m4a", "ogg"):
            path = os.path.join(d, "thu." + ext)
            subprocess.run([wavemod.find_ffmpeg(), "-v", "quiet", "-f", "lavfi", "-i", "sine=duration=1", path],
                           check=True, timeout=30, stdin=subprocess.DEVNULL)
            if ext == "mp3":  # also exercise ID3 2.3 writing (year -> TYER)
                from mutagen.id3 import ID3
                ID3(path).save(path, v2_version=3)
            want = dict(title="Bài thử", artist="Nghệ sĩ", album="A", genre="House", year="2026", bpm="128",
                        key="8A", comment="ghi chú")
            core.write_tags(path, want)  # re-reads by itself, raises on mismatch
            core.write_tags(path, dict.fromkeys(want, ""))
        if tagmod.rename_file(path, "THU") == path.replace("\\", "/"):
            raise RuntimeError("rename failed")


def _selftest_audio():
    """Decode a real file into RAM and read it back (checks ffmpeg inside the exe)."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "tieng.wav")
        subprocess.run([wavemod.find_ffmpeg(), "-v", "quiet", "-f", "lavfi", "-i", "sine=duration=1", path],
                       check=True, timeout=30, stdin=subprocess.DEVNULL)
        engine = audiomod.Engine()
        engine.load(path)
        engine.track.thread.join(timeout=30)
        engine.play()
        if engine.error() or not any(engine.read(4096)):
            raise RuntimeError("playback failed: " + engine.error())
        wavemod.preload()
        engine.load(None)


def selftest():
    """UltimateLibraryPlus.exe --selftest: check the exe bundles all libraries (catches bad builds). Exit 0 = OK."""
    failed = []
    sys.excepthook = lambda *exc: failed.append("".join(traceback.format_exception(*exc)))
    try:
        import mutagen  # noqa: F401
        import numpy  # noqa: F401
        import ssl  # noqa: F401  (fpcalc download over https)
        from PIL import Image
        import io
        b = io.BytesIO()
        Image.new("RGB", (4, 4)).save(b, "JPEG")
        Image.new("RGB", (4, 4)).save(io.BytesIO(), "PNG")
        app = QApplication(sys.argv)
        subprocess.run([wavemod.find_ffmpeg(), "-version"], check=True, timeout=30, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wb = wavemod.WaveBuilder()
        wb.feed(wavemod.to_mono(bytes(8192), "i16", 2), 44100)
        wavemod.render(wb.result(), 64, 32)
        if app_icon().isNull():
            return 3
        _selftest_tags()
        _selftest_audio()
        win = MainWindow()
        _selftest_gui(win)
        win.close()
        if failed:
            raise RuntimeError(failed[0])
        return 0
    except Exception:
        try:
            d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "UltimateLibraryPlus")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "selftest.log"), "w", encoding="utf-8") as f:
                f.write(traceback.format_exc())
        except Exception:
            pass
        return 2


def main():
    if "--selftest" in sys.argv:
        sys.exit(selftest())
    install_excepthook()
    set_taskbar_id()
    app = QApplication(sys.argv)
    app.setApplicationName("Ultimate Library Plus")
    app.setWindowIcon(app_icon())
    app.setStyle("Fusion")
    f = QFont()
    f.setFamilies(["Segoe UI Variable Text", "Segoe UI", "Microsoft YaHei UI", "Leelawadee UI",
                   "Malgun Gothic", "Yu Gothic UI"])
    f.setPointSizeF(9.5)
    app.setFont(f)
    win = MainWindow()
    win.show()
    QTimer.singleShot(800, lambda: threading.Thread(target=wavemod.preload, daemon=True).start())
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
