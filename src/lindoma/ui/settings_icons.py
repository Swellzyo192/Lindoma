"""Theme-coloured navigation glyphs drawn by Qt."""
from math import cos, radians, sin

from PyQt6.QtCore import QLineF, QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap


def navigation_icon(kind: str, color: str, dpr: float = 1.0) -> QIcon:
    pixmap = QPixmap(round(24 * dpr), round(24 * dpr))
    pixmap.setDevicePixelRatio(dpr)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(color), 1.6, Qt.PenStyle.SolidLine,
                       Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))

    def line(x1: float, y1: float, x2: float, y2: float) -> None:
        painter.drawLine(QLineF(x1, y1, x2, y2))

    if kind == "general":
        gear = QPainterPath()
        for tooth in range(8):
            for delta, radius in ((-22.5, 7.5), (-11.0, 9.8), (11.0, 9.8), (22.5, 7.5)):
                angle = radians(tooth * 45 + delta)
                point = QPointF(12 + radius * cos(angle), 12 + radius * sin(angle))
                if tooth == 0 and delta == -22.5:
                    gear.moveTo(point)
                else:
                    gear.lineTo(point)
        gear.closeSubpath()
        painter.drawPath(gear)
        painter.drawEllipse(QRectF(9, 9, 6, 6))
    elif kind == "chat":
        path = QPainterPath()
        path.moveTo(6, 4)
        path.lineTo(18, 4)
        path.quadTo(21, 4, 21, 7)
        path.lineTo(21, 14)
        path.quadTo(21, 17, 18, 17)
        path.lineTo(11, 17)
        path.lineTo(6, 21)
        path.lineTo(6, 17)
        path.quadTo(3, 17, 3, 14)
        path.lineTo(3, 7)
        path.quadTo(3, 4, 6, 4)
        painter.drawPath(path)
        line(7, 9, 17, 9)
        line(7, 12, 15, 12)
    elif kind == "voice":
        path = QPainterPath()
        path.moveTo(3, 9)
        path.lineTo(7, 9)
        path.lineTo(13, 4)
        path.lineTo(13, 20)
        path.lineTo(7, 15)
        path.lineTo(3, 15)
        path.closeSubpath()
        painter.drawPath(path)
        painter.drawArc(QRectF(10, 7, 11, 10), -55 * 16, 110 * 16)
    elif kind == "performance":
        painter.drawArc(QRectF(3, 5, 18, 18), 0, 180 * 16)
        line(3, 14, 3, 17)
        line(21, 14, 21, 17)
        line(12, 14, 17, 9)
        painter.drawEllipse(QRectF(10.5, 12.5, 3, 3))
    elif kind == "diagnostics":
        painter.drawRoundedRect(QRectF(5, 4, 14, 17), 2, 2)
        painter.drawRoundedRect(QRectF(9, 2, 6, 4), 1, 1)
        line(8, 12, 10, 14)
        line(10, 14, 16, 8)
        line(8, 17, 16, 17)
    else:
        for y in (6, 12, 18):
            line(4, y, 20, y)
    painter.end()
    return QIcon(pixmap)
