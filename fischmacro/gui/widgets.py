"""Hand-painted controls with smooth, Apple-style animations."""
from __future__ import annotations

from PySide6.QtCore import (QEasingCurve, QParallelAnimationGroup, QPoint, QPointF, QPropertyAnimation, QRectF,
                            QSize, Qt, Signal, Property)
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (QAbstractButton, QFrame, QGraphicsDropShadowEffect, QGraphicsOpacityEffect,
                               QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget)

from . import theme


def ease(curve=QEasingCurve.OutCubic) -> QEasingCurve:
    return QEasingCurve(curve)


def anim(target, prop: bytes, end, duration=theme.DURATION, curve=QEasingCurve.OutCubic, start=None):
    a = QPropertyAnimation(target, prop, target)
    a.setDuration(duration)
    a.setEasingCurve(ease(curve))
    if start is not None:
        a.setStartValue(start)
    a.setEndValue(end)
    return a


def mix(c1: QColor, c2: QColor, t: float) -> QColor:
    t = max(0.0, min(1.0, t))
    return QColor(
        round(c1.red() + (c2.red() - c1.red()) * t),
        round(c1.green() + (c2.green() - c1.green()) * t),
        round(c1.blue() + (c2.blue() - c1.blue()) * t),
        round(c1.alpha() + (c2.alpha() - c1.alpha()) * t),
    )


def font(size: float, weight=QFont.Normal) -> QFont:
    f = QFont()
    f.setFamilies(theme.FONT_FAMILIES)
    f.setPointSizeF(size * 0.75)  # px -> pt at 96 dpi
    f.setWeight(weight)
    return f


def shadow(widget: QWidget, blur=42, alpha=150, dy=12):
    eff = QGraphicsDropShadowEffect(widget)
    eff.setBlurRadius(blur)
    eff.setOffset(0, dy)
    eff.setColor(QColor(0, 0, 0, alpha))
    widget.setGraphicsEffect(eff)


class GlassPanel(QWidget):
    """A rounded, translucent surface with a hairline border and a soft top highlight."""

    def __init__(self, radius=22, parent=None):
        super().__init__(parent)
        self.radius = radius
        self.setAttribute(Qt.WA_TranslucentBackground)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, self.radius, self.radius)
        p.fillPath(path, QColor(*theme.GLASS))
        # faint gradient sheen at the top, like macOS vibrancy
        from PySide6.QtGui import QLinearGradient

        g = QLinearGradient(r.topLeft(), QPointF(r.left(), r.top() + min(60.0, r.height())))
        g.setColorAt(0, QColor(255, 255, 255, 16))
        g.setColorAt(1, QColor(255, 255, 255, 0))
        p.fillPath(path, QBrush(g))
        p.setPen(QPen(QColor(*theme.GLASS_BORDER), 1))
        p.drawPath(path)


class Logo(QWidget):
    def __init__(self, size=30, parent=None):
        super().__init__(parent)
        self._r = QSvgRenderer(theme.LOGO, self)
        self.setFixedSize(size, size)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        self._r.render(p, QRectF(self.rect()))


class LogoButton(QAbstractButton):
    """The logo in the menu bar. Grows a touch on hover."""

    def __init__(self, size=34, parent=None):
        super().__init__(parent)
        self._r = QSvgRenderer(theme.LOGO, self)
        self._s = size
        self._hover = 0.0
        self.setFixedSize(size + 6, size + 6)
        self.setCursor(Qt.PointingHandCursor)
        self._a = anim(self, b"hover", 0.0, theme.FAST)

    def getHover(self):
        return self._hover

    def setHover(self, v):
        self._hover = v
        self.update()

    hover = Property(float, getHover, setHover)

    def enterEvent(self, e):
        self._a.stop(); self._a.setEndValue(1.0); self._a.start()

    def leaveEvent(self, e):
        self._a.stop(); self._a.setEndValue(0.0); self._a.start()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        s = self._s * (1 + 0.06 * self._hover) * (0.94 if self.isDown() else 1.0)
        c = QPointF(self.width() / 2, self.height() / 2)
        self._r.render(p, QRectF(c.x() - s / 2, c.y() - s / 2, s, s))


class PillButton(QAbstractButton):
    """Rounded button. kind: primary | secondary | danger | plain."""

    COLORS = {
        "primary": (theme.BLUE, "#FFFFFF"),
        "secondary": ("rgba(118,118,128,0.28)", theme.TEXT),
        "danger": ("rgba(255,69,58,0.18)", theme.RED),
        "success": (theme.GREEN, "#06210F"),
        "plain": ("rgba(0,0,0,0)", theme.BLUE),
    }

    def __init__(self, text="", kind="secondary", height=34, parent=None, bold=True):
        super().__init__(parent)
        self.setText(text)
        self.kind = kind
        self._hover = 0.0
        self._press = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(height)
        self._font = font(14 if height >= 40 else 13, QFont.DemiBold if bold else QFont.Medium)
        self._ha = anim(self, b"hover", 0.0, theme.FAST)
        self._pa = anim(self, b"press", 0.0, 120)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)

    def setKind(self, kind):
        self.kind = kind
        self.update()

    def sizeHint(self):
        from PySide6.QtGui import QFontMetrics

        w = QFontMetrics(self._font).horizontalAdvance(self.text()) + 36
        return QSize(max(w, 72), self.height())

    def getHover(self):
        return self._hover

    def setHover(self, v):
        self._hover = v
        self.update()

    hover = Property(float, getHover, setHover)

    def getPress(self):
        return self._press

    def setPress(self, v):
        self._press = v
        self.update()

    press = Property(float, getPress, setPress)

    def enterEvent(self, e):
        self._ha.stop(); self._ha.setEndValue(1.0); self._ha.start()

    def leaveEvent(self, e):
        self._ha.stop(); self._ha.setEndValue(0.0); self._ha.start()

    def mousePressEvent(self, e):
        self._pa.stop(); self._pa.setEndValue(1.0); self._pa.start()
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        self._pa.stop(); self._pa.setEndValue(0.0); self._pa.start()
        super().mouseReleaseEvent(e)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg_s, fg_s = self.COLORS.get(self.kind, self.COLORS["secondary"])
        bg, fg = QColor(_css(bg_s)), QColor(_css(fg_s))
        if not self.isEnabled():
            bg.setAlphaF(bg.alphaF() * 0.4)
            fg.setAlphaF(0.4)
        if self.kind == "plain":
            bg = QColor(10, 132, 255, int(30 * self._hover))
        else:
            bg = mix(bg, QColor(255, 255, 255, bg.alpha()), 0.12 * self._hover)
        scale = 1 - 0.03 * self._press
        r = QRectF(self.rect())
        w, h = r.width() * scale, r.height() * scale
        r = QRectF(r.center().x() - w / 2, r.center().y() - h / 2, w, h)
        path = QPainterPath()
        path.addRoundedRect(r, h / 2, h / 2)
        p.fillPath(path, bg)
        p.setPen(fg)
        p.setFont(self._font)
        p.drawText(r, Qt.AlignCenter, self.text())


def _css(c: str) -> QColor:
    """QColor from #hex or rgba(r,g,b,a) with a 0-1 alpha."""
    c = c.strip()
    if c.startswith("rgba"):
        parts = [x.strip() for x in c[c.index("(") + 1:c.index(")")].split(",")]
        r, g, b = (int(float(x)) for x in parts[:3])
        a = float(parts[3])
        return QColor(r, g, b, round(a * 255 if a <= 1 else a))
    return QColor(c)


class ToggleSwitch(QAbstractButton):
    """iOS-style switch with a sliding knob and a colour fade."""

    def __init__(self, checked=False, parent=None):
        super().__init__(parent)
        self.setCheckable(True)
        self.setChecked(checked)
        self._pos = 1.0 if checked else 0.0
        self.setFixedSize(46, 28)
        self.setCursor(Qt.PointingHandCursor)
        self._a = None
        self.toggled.connect(self._animate)

    def getPos(self):
        return self._pos

    def setPos(self, v):
        self._pos = v
        self.update()

    knob = Property(float, getPos, setPos)  # not "pos": that is QWidget's position

    def _animate(self, on):
        self._a = anim(self, b"knob", 1.0 if on else 0.0, 260, QEasingCurve.OutBack)
        self._a.start()

    def setCheckedInstant(self, on: bool):
        self.blockSignals(True)
        self.setChecked(on)
        self.blockSignals(False)
        self._pos = 1.0 if on else 0.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        t = max(0.0, min(1.0, self._pos))
        track = mix(QColor(120, 120, 128, 82), QColor(theme.GREEN), t)
        r = QRectF(self.rect()).adjusted(1, 1, -1, -1)
        p.setPen(Qt.NoPen)
        p.setBrush(track)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        d = r.height() - 4
        x = r.left() + 2 + (r.width() - d - 4) * self._pos
        p.setBrush(QColor(0, 0, 0, 40))
        p.drawEllipse(QRectF(x, r.top() + 3, d, d))
        p.setBrush(QColor("#FFFFFF"))
        p.drawEllipse(QRectF(x, r.top() + 2, d, d))


class Segmented(QWidget):
    """Segmented control with a highlight that slides between items.

    style "nav": no track, used in the menu bar. style "control": filled track, like iOS.
    """

    changed = Signal(int)

    def __init__(self, items, style="control", parent=None, allow_none=False):
        super().__init__(parent)
        self.items = list(items)
        self.style = style
        self.allow_none = allow_none
        self.index = -1 if allow_none else 0
        self._x = 0.0
        self._w = 0.0
        self._alpha = 0.0 if allow_none else 1.0
        self._hover = -1
        self.setMouseTracking(True)
        self.setCursor(Qt.PointingHandCursor)
        self._font = font(14 if style == "nav" else 13, QFont.DemiBold if style == "nav" else QFont.Medium)
        self.setFixedHeight(36 if style == "nav" else 32)
        self._group = None
        self._geom = []
        self._layout_items()

    def sizeHint(self):
        return QSize(int(sum(self._item_w())) + 8, self.height())

    def minimumSizeHint(self):
        return self.sizeHint()

    def _item_w(self):
        from PySide6.QtGui import QFontMetrics

        fm = QFontMetrics(self._font)
        pad = 34 if self.style == "nav" else 26
        return [fm.horizontalAdvance(t) + pad for t in self.items]

    def _layout_items(self):
        ws = self._item_w()
        if self.style == "control" and self.width() > sum(ws) + 8:
            even = (self.width() - 8) / len(ws)
            ws = [even] * len(ws)
        x = 4.0
        self._geom = []
        for w in ws:
            self._geom.append((x, w))
            x += w
        if self.index >= 0:
            self._x, self._w = self._geom[self.index]

    def resizeEvent(self, e):
        self._layout_items()
        super().resizeEvent(e)

    # animated properties
    def getX(self):
        return self._x

    def setX(self, v):
        self._x = v
        self.update()

    hx = Property(float, getX, setX)

    def getW(self):
        return self._w

    def setW(self, v):
        self._w = v
        self.update()

    hw = Property(float, getW, setW)

    def getA(self):
        return self._alpha

    def setA(self, v):
        self._alpha = v
        self.update()

    ha = Property(float, getA, setA)

    def setIndex(self, i: int, animate=True, emit=False):
        if i == self.index:
            return
        prev = self.index
        self.index = i
        if self._group:
            self._group.stop()
        g = QParallelAnimationGroup(self)
        if i >= 0:
            x, w = self._geom[i]
            if prev < 0:  # appear in place
                self._x, self._w = x + w * 0.1, w * 0.8
            g.addAnimation(anim(self, b"hx", x, theme.DURATION, QEasingCurve.OutQuint))
            g.addAnimation(anim(self, b"hw", w, theme.DURATION, QEasingCurve.OutQuint))
            g.addAnimation(anim(self, b"ha", 1.0, theme.FAST))
        else:
            g.addAnimation(anim(self, b"ha", 0.0, theme.FAST))
        if animate:
            self._group = g
            g.start()
        else:
            if i >= 0:
                self._x, self._w = self._geom[i]
            self._alpha = 1.0 if i >= 0 else 0.0
            self.update()
        if emit:
            self.changed.emit(i)

    def _hit(self, x):
        for i, (gx, gw) in enumerate(self._geom):
            if gx <= x < gx + gw:
                return i
        return -1

    def mouseMoveEvent(self, e):
        h = self._hit(e.position().x())
        if h != self._hover:
            self._hover = h
            self.update()

    def leaveEvent(self, e):
        self._hover = -1
        self.update()

    def mousePressEvent(self, e):
        i = self._hit(e.position().x())
        if i < 0:
            return
        if i == self.index and self.allow_none:
            self.setIndex(-1, emit=True)
        else:
            self.setIndex(i, emit=True)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        h = self.height()
        if self.style == "control":
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(118, 118, 128, 60))
            p.drawRoundedRect(QRectF(self.rect()), 9, 9)
        # hover hint
        if self._hover >= 0 and self._hover != self.index and self.style == "nav":
            x, w = self._geom[self._hover]
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 14))
            p.drawRoundedRect(QRectF(x, 2, w, h - 4), (h - 4) / 2, (h - 4) / 2)
        if self._alpha > 0.01:
            p.setPen(Qt.NoPen)
            if self.style == "nav":
                p.setBrush(QColor(255, 255, 255, int(36 * self._alpha)))
                p.drawRoundedRect(QRectF(self._x, 2, self._w, h - 4), (h - 4) / 2, (h - 4) / 2)
            else:
                p.setBrush(QColor(99, 99, 102, int(255 * self._alpha)))
                p.drawRoundedRect(QRectF(self._x, 3, self._w, h - 6), 7, 7)
        p.setFont(self._font)
        for i, (x, w) in enumerate(self._geom):
            on = i == self.index
            c = QColor(theme.TEXT) if on or self.style == "control" else QColor(235, 235, 245, 170)
            if i == self._hover and not on:
                c = QColor(theme.TEXT)
            p.setPen(c)
            p.drawText(QRectF(x, 0, w, h), Qt.AlignCenter, self.items[i])


class Stepper(QWidget):
    """[ − ] value [ + ]. 0 shows as `zero_text` (e.g. "No limit")."""

    valueChanged = Signal(int)

    def __init__(self, value=0, minimum=0, maximum=9999, step=1, suffix="", zero_text=None, parent=None,
                 label_width=78):
        super().__init__(parent)
        self.v, self.lo, self.hi, self.step = value, minimum, maximum, step
        self.suffix, self.zero_text = suffix, zero_text
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(6)
        self.minus = PillButton("−", "secondary", 28)
        self.plus = PillButton("+", "secondary", 28)
        for b in (self.minus, self.plus):
            b.setFixedWidth(34)
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setMinimumWidth(label_width)
        self.label.setFont(font(13, QFont.DemiBold))
        lay.addWidget(self.minus)
        lay.addWidget(self.label)
        lay.addWidget(self.plus)
        self.minus.clicked.connect(lambda: self.setValue(self.v - self.step))
        self.plus.clicked.connect(lambda: self.setValue(self.v + self.step))
        self._render()

    def value(self):
        return self.v

    def setValue(self, v, emit=True):
        v = max(self.lo, min(self.hi, int(v)))
        if v == self.v:
            return
        self.v = v
        self._render()
        if emit:
            self.valueChanged.emit(v)

    def _render(self):
        self.label.setText(self.zero_text if (self.v == 0 and self.zero_text) else f"{self.v}{self.suffix}")


class Chip(QAbstractButton):
    """Small checkable pill, used for sub-mutations."""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setText(text)
        self.setCheckable(True)
        self._t = 0.0
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(28)
        self._font = font(12, QFont.DemiBold)
        self.toggled.connect(lambda on: self._go(on))

    def sizeHint(self):
        from PySide6.QtGui import QFontMetrics

        return QSize(QFontMetrics(self._font).horizontalAdvance(self.text()) + 26, 28)

    def getT(self):
        return self._t

    def setT(self, v):
        self._t = v
        self.update()

    t = Property(float, getT, setT)

    def _go(self, on):
        self._a = anim(self, b"t", 1.0 if on else 0.0, theme.FAST)
        self._a.start()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        bg = mix(QColor(118, 118, 128, 60), QColor(theme.BLUE), self._t)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.setPen(Qt.NoPen)
        p.setBrush(bg)
        p.drawRoundedRect(r, r.height() / 2, r.height() / 2)
        p.setPen(QColor("#FFFFFF") if self._t > 0.5 else QColor(theme.TEXT))
        p.setFont(self._font)
        p.drawText(r, Qt.AlignCenter, self.text())


class StatusDot(QWidget):
    """A coloured dot that softly pulses while active."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(12, 12)
        self.color = QColor(142, 142, 147)
        self._pulse = 0.0
        self._a = QPropertyAnimation(self, b"pulse", self)
        self._a.setDuration(1400)
        self._a.setStartValue(0.0)
        self._a.setEndValue(1.0)
        self._a.setLoopCount(-1)
        self._a.setEasingCurve(QEasingCurve.OutCubic)

    def getPulse(self):
        return self._pulse

    def setPulse(self, v):
        self._pulse = v
        self.update()

    pulse = Property(float, getPulse, setPulse)

    def setState(self, color: str, pulsing: bool):
        self.color = QColor(color)
        if pulsing and self._a.state() != QPropertyAnimation.Running:
            self._a.start()
        elif not pulsing:
            self._a.stop()
            self._pulse = 0.0
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        c = QPointF(6, 6)
        if self._pulse > 0:
            halo = QColor(self.color)
            halo.setAlphaF(0.45 * (1 - self._pulse))
            p.setPen(Qt.NoPen)
            p.setBrush(halo)
            p.drawEllipse(c, 3 + 3 * self._pulse, 3 + 3 * self._pulse)
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        p.drawEllipse(c, 3.5, 3.5)


def card() -> tuple[QFrame, QVBoxLayout]:
    f = QFrame()
    f.setObjectName("card")
    lay = QVBoxLayout(f)
    lay.setContentsMargins(0, 4, 0, 4)
    lay.setSpacing(0)
    return f, lay


def row(title: str, widget: QWidget | None = None, subtitle: str = "") -> QFrame:
    """A settings row: title (and optional subtitle) on the left, a control on the right."""
    r = QFrame()
    r.setObjectName("row")
    lay = QHBoxLayout(r)
    lay.setContentsMargins(14, 8, 12, 8)
    lay.setSpacing(12)
    text = QVBoxLayout()
    text.setSpacing(1)
    t = QLabel(title)
    t.setFont(font(13, QFont.Medium))
    text.addWidget(t)
    if subtitle:
        s = QLabel(subtitle)
        s.setObjectName("faint")
        s.setWordWrap(True)
        text.addWidget(s)
    r.sub_label = None
    if subtitle:
        r.sub_label = text.itemAt(1).widget()
    lay.addLayout(text, 1)
    if widget is not None:
        lay.addWidget(widget, 0, Qt.AlignVCenter)
    r.title_label = t
    return r


def separator() -> QFrame:
    s = QFrame()
    s.setObjectName("sep")
    return s


def section(text: str) -> QLabel:
    l = QLabel(text.upper())
    l.setObjectName("section")
    return l


class FadeStack(QWidget):
    """Shows one page at a time; switching cross-fades and slides in the travel direction."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.pages: list[QWidget] = []
        self.current = -1
        self._anims = None

    def add(self, w: QWidget):
        w.setParent(self)
        w.hide()
        self.pages.append(w)

    def page_height(self, i: int, width: int) -> int:
        w = self.pages[i]
        if w.layout() and w.layout().hasHeightForWidth():
            return w.layout().totalHeightForWidth(width)
        return w.sizeHint().height()

    def resizeEvent(self, e):
        for w in self.pages:
            w.setGeometry(0, 0, self.width(), w.height() if w.isVisible() and self._anims else self.height())
        if self.current >= 0:
            self.pages[self.current].setGeometry(0, 0, self.width(), self.height())
        super().resizeEvent(e)

    def show_page(self, i: int, animate=True):
        if i == self.current:
            return
        old = self.pages[self.current] if self.current >= 0 else None
        direction = 1 if i > self.current else -1
        self.current = i
        new = self.pages[i]
        new.setGeometry(0, 0, self.width(), self.height())
        new.show()
        new.raise_()
        if self._anims:
            self._anims.stop()
            for w in self.pages:
                if w is not new and w is not old:
                    w.hide()
        if not animate or old is None:
            if old is not None:
                old.hide()
            new.setGraphicsEffect(None)
            new.move(0, 0)
            return
        g = QParallelAnimationGroup(self)
        e_new = QGraphicsOpacityEffect(new)
        new.setGraphicsEffect(e_new)
        e_old = QGraphicsOpacityEffect(old)
        old.setGraphicsEffect(e_old)
        g.addAnimation(anim(e_new, b"opacity", 1.0, theme.DURATION, start=0.0))
        g.addAnimation(anim(e_old, b"opacity", 0.0, theme.FAST, start=1.0))
        g.addAnimation(anim(new, b"pos", QPoint(0, 0), theme.DURATION, QEasingCurve.OutQuint,
                            start=QPoint(28 * direction, 0)))
        g.addAnimation(anim(old, b"pos", QPoint(-18 * direction, 0), theme.FAST, start=QPoint(0, 0)))

        def done():
            old.hide()
            old.move(0, 0)
            old.setGraphicsEffect(None)
            new.setGraphicsEffect(None)

        g.finished.connect(done)
        self._anims = g
        g.start()
