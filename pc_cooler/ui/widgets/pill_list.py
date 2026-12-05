"""PillList: removable pills that wrap onto new lines ("eldenring.exe  ×"), e.g. a games list.

``set_items(list)`` never emits; clicking a pill's × emits ``removed(item)``.
"""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QKeyEvent, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QAbstractButton, QSizePolicy, QWidget

from pc_cooler.ui import fonts, theme
from pc_cooler.ui.widgets._common import HoverFader, KeyboardFocusMixin, fill_rounded

__all__ = ["PillList"]

_H = 28
_GAP = 6


class _Pill(KeyboardFocusMixin, QAbstractButton):
    def __init__(self, text: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setText(text)
        self._hover = HoverFader(self, 120)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFont(fonts.font(12, 500))
        self.setAccessibleName(f"Remove {text}")
        self.setToolTip(f"Remove {text}")
        self._ring_radius = _H / 2

    def sizeHint(self) -> QSize:  # noqa: N802
        w = QFontMetricsF(self.font()).horizontalAdvance(self.text())
        return QSize(int(w + 12 + 26), _H)

    def enterEvent(self, event: object) -> None:  # noqa: N802
        self._hover.set_target(1.0)
        super().enterEvent(event)  # type: ignore[arg-type]

    def leaveEvent(self, event: object) -> None:  # noqa: N802
        self._hover.set_target(0.0)
        super().leaveEvent(event)  # type: ignore[arg-type]

    def keyPressEvent(self, event: QKeyEvent) -> None:  # noqa: N802
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.click()
            return
        super().keyPressEvent(event)

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        pal = theme.palette()
        h = self._hover.value
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        r = QRectF(self.rect())
        fill_rounded(p, r, _H / 2, theme.mix(pal.surface_alt, pal.hover, h), theme.mix(pal.border, pal.border_strong, h))
        p.setFont(self.font())
        p.setPen(QColor(pal.text))
        p.drawText(r.adjusted(12, 0, -26, 0), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self.text())
        cx, cy = r.right() - 15, r.center().y()
        x_color = theme.mix(pal.text_subtle, pal.danger, h)
        p.setPen(QPen(x_color, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.drawLine(int(cx - 3.5), int(cy - 3.5), int(cx + 3.5), int(cy + 3.5))
        p.drawLine(int(cx + 3.5), int(cy - 3.5), int(cx - 3.5), int(cy + 3.5))
        p.end()


class PillList(QWidget):
    """See module docstring."""

    removed = Signal(str)

    def __init__(self, empty_text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._items: list[str] = []
        self._pills: list[_Pill] = []
        self._empty = empty_text
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        theme.current().changed.connect(self.update)

    def items(self) -> list[str]:
        """The items shown."""
        return list(self._items)

    def set_items(self, items: list[str]) -> None:
        """Replace the pills (no signal)."""
        if list(items) == self._items:
            return
        for pill in self._pills:
            pill.setParent(None)  # type: ignore[call-overload]
            pill.deleteLater()
        self._items = list(items)
        self._pills = []
        for item in self._items:
            pill = _Pill(item, self)
            pill.clicked.connect(lambda _c=False, it=item: self.removed.emit(it))
            pill.show()
            self._pills.append(pill)
        self._relayout()
        self.updateGeometry()
        self.update()

    def pill(self, item: str) -> QAbstractButton | None:
        """The pill for *item* (tests)."""
        return next((p for p in self._pills if p.text() == item), None)

    # ------------------------------------------------------------------ layout
    def _positions(self, width: int) -> tuple[list[QRectF], int]:
        x = y = 0
        rects = []
        for pill in self._pills:
            w = pill.sizeHint().width()
            if x > 0 and x + w > width:
                x = 0
                y += _H + _GAP
            rects.append(QRectF(x, y, w, _H))
            x += w + _GAP
        height = (y + _H) if self._pills else _H
        return rects, height

    def _relayout(self) -> None:
        rects, _h = self._positions(max(120, self.width()))
        for pill, r in zip(self._pills, rects):
            pill.setGeometry(r.toRect())

    def hasHeightForWidth(self) -> bool:  # noqa: N802
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802
        return self._positions(max(120, width))[1]

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(320, self.heightForWidth(max(320, self.width())))

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(120, _H)

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._relayout()

    def paintEvent(self, _event: QPaintEvent) -> None:  # noqa: N802
        if self._pills or not self._empty:
            return
        pal = theme.palette()
        p = QPainter(self)
        p.setFont(fonts.font(12, 400))
        p.setPen(QColor(pal.text_subtle))
        p.drawText(QRectF(0, 0, self.width(), _H), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), self._empty)
        p.end()
