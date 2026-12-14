import os
import sys
import subprocess
from dataclasses import dataclass
from typing import List, Tuple

import psutil
from PySide6.QtCore import Qt, QThread, Signal, QPointF, QRectF, QDate
from PySide6.QtGui import (
    QColor, QLinearGradient, QPainter, QPainterPath, QPen, QBrush,
    QPixmap, QRadialGradient
)
from PySide6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QPushButton, QCheckBox, QRadioButton, QComboBox, QSpinBox,
    QDateEdit, QGroupBox, QScrollArea, QFrame, QSizePolicy, QListWidget,
    QListWidgetItem, QToolTip, QMessageBox, QButtonGroup, QGridLayout,
    QTabWidget, QTableWidget, QTableWidgetItem, QHeaderView, QStackedWidget
)


# =============================================================================
#  DATA MODELS
# =============================================================================

@dataclass
class DiskInfo:
    device: str
    mountpoint: str
    fstype: str
    total: int
    used: int
    free: int
    percent: float
    segments: List[Tuple[str, int, QColor]]


@dataclass
class DetailItem:
    name: str
    path: str
    size: int
    risk: str  # "Safe", "Caution", "Report"


CATEGORY_COLORS = {
    "System": QColor(88, 166, 255),
    "Apps": QColor(163, 113, 247),
    "Cache": QColor(255, 196, 61),
    "Logs": QColor(255, 115, 115),
    "Other": QColor(140, 140, 150),
    "Free": QColor(70, 80, 95, 120),
}


# =============================================================================
#  HELPERS
# =============================================================================

def human_bytes(n: int) -> str:
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if abs(n) < 1024.0:
            return f"{n:.2f} {unit}".strip()
        n /= 1024.0
    return f"{n:.2f} PB"


def dir_size(path: str, budget_seconds: float = 6.0) -> int:
    """Best-effort recursive size with a time budget; never raises."""
    import time
    start = time.time()
    total = 0
    try:
        for root, dirs, files in os.walk(path, onerror=lambda e: None):
            if time.time() - start > budget_seconds:
                break
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
    except Exception:
        pass
    return total


def aero_button_stylesheet(bg_top="#e8f1fb", bg_bottom="#b9d3ee",
                           border="#5c8ab8", pressed_top="#b9d3ee",
                           pressed_bottom="#8fb8e0"):
    return f"""
    QPushButton {{
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
            stop:0 {bg_top}, stop:0.48 {bg_bottom}, stop:0.52 {bg_bottom},
            stop:1 {bg_top});
        border: 1px solid {border};
        border-radius: 6px;
        padding: 6px 14px;
        color: #1b3b5c;
        font-weight: 600;
        font-family: "Segoe UI", "DejaVu Sans", sans-serif;
    }}
    QPushButton:hover {{
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
            stop:0 #f6fbff, stop:0.48 #d2e7fa, stop:0.52 #d2e7fa, stop:1 #f6fbff);
        border: 1px solid #2f75b5;
    }}
    QPushButton:pressed {{
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
            stop:0 {pressed_top}, stop:1 {pressed_bottom});
    }}
    QPushButton:disabled {{
        color: #8a9aa8;
        border: 1px solid #aab8c4;
        background: #dce4ec;
    }}
    """


# =============================================================================
#  BACKGROUND WORKERS
# =============================================================================

class DiskScanner(QThread):
    finished_scan = Signal(list)

    def run(self):
        disks = []
        seen = set()

        for part in psutil.disk_partitions(all=False):
            mp = part.mountpoint
            if mp in seen:
                continue
            seen.add(mp)
            try:
                usage = psutil.disk_usage(mp)
            except (PermissionError, OSError):
                continue

            used = usage.used
            total = usage.total
            free = usage.free

            # MVP heuristic split (will be refined by details scan)
            sys_b = int(used * 0.18)
            apps_b = int(used * 0.22)
            cache_b = int(used * 0.12)
            logs_b = int(used * 0.04)
            other_b = max(used - (sys_b + apps_b + cache_b + logs_b), 0)

            segments = [
                ("System", sys_b, CATEGORY_COLORS["System"]),
                ("Apps", apps_b, CATEGORY_COLORS["Apps"]),
                ("Cache", cache_b, CATEGORY_COLORS["Cache"]),
                ("Logs", logs_b, CATEGORY_COLORS["Logs"]),
                ("Other", other_b, CATEGORY_COLORS["Other"]),
                ("Free", free, CATEGORY_COLORS["Free"]),
            ]

            disks.append(DiskInfo(
                device=part.device,
                mountpoint=mp,
                fstype=part.fstype,
                total=total,
                used=used,
                free=free,
                percent=usage.percent,
                segments=segments,
            ))

        self.finished_scan.emit(disks)


class DetailScanner(QThread):
    """Scans a mountpoint for apps/cache/logs detail."""
    finished_detail = Signal(str, list, list, list)  # mountpoint, apps, cache, logs

    def __init__(self, disk: DiskInfo):
        super().__init__()
        self.disk = disk
        self.mountpoint = disk.mountpoint
        self.home = os.path.expanduser("~")

    def _scan_roots(self, roots: List[Tuple[str, str]]) -> List[DetailItem]:
        items = []
        for label, path in roots:
            expanded = os.path.expanduser(path)
            if not os.path.exists(expanded):
                continue
            # respect mountpoint filter: only include paths under this mount
            if not expanded.startswith(self.mountpoint):
                continue
            size = dir_size(expanded)
            if size > 0:
                items.append(DetailItem(label, expanded, size, "Safe"))
        items.sort(key=lambda x: x.size, reverse=True)
        return items

    def run(self):
        mp = self.mountpoint
        home = self.home

        # ----- APPS -----
        app_roots = [
            ("System packages (/usr)", "/usr"),
            ("Local installs (/usr/local)", "/usr/local"),
            ("Opt software (/opt)", "/opt"),
            ("Flatpak apps", "/var/lib/flatpak"),
            ("Snap apps", "/var/lib/snapd"),
            ("User applications", os.path.join(home, ".local/share/applications")),
            ("User AppImages", os.path.join(home, "Applications")),
            ("Wine / Proton games", os.path.join(home, ".wine")),
        ]

        # ----- CACHE -----
        cache_roots = [
            ("JetBrains IDE caches", os.path.join(home, ".cache/JetBrains")),
            ("pip cache", os.path.join(home, ".cache/pip")),
            ("Spotify cache", os.path.join(home, ".cache/spotify")),
            ("Mozilla (Firefox) cache", os.path.join(home, ".cache/mozilla")),
            ("Chrome cache", os.path.join(home, ".cache/google-chrome")),
            ("Chromium cache", os.path.join(home, ".cache/chromium")),
            ("NVIDIA shader cache", os.path.join(home, ".cache/nvidia")),
            ("Thumbnails", os.path.join(home, ".cache/thumbnails")),
            ("Tor Browser cache", os.path.join(home, ".cache/torbrowser")),
            ("Winetricks cache", os.path.join(home, ".cache/winetricks")),
            ("pnpm cache", os.path.join(home, ".cache/pnpm")),
            ("Mint installer cache", os.path.join(home, ".cache/mintinstall")),
            ("APT package cache", "/var/cache/apt/archives"),
            ("Pacman package cache", "/var/cache/pacman/pkg"),
            ("DNF package cache", "/var/cache/dnf"),
            ("fwupd firmware cache", "/var/cache/fwupd"),
            ("System cache (/var/cache)", "/var/cache"),
            ("Trash", os.path.join(home, ".local/share/Trash")),
        ]

        # ----- LOGS -----
        log_roots = [
            ("System logs (/var/log)", "/var/log"),
            ("systemd journal", "/var/log/journal"),
            ("Crash dumps", "/var/crash"),
            ("User logs", os.path.join(home, ".local/state")),
        ]

        apps = self._scan_roots(app_roots)
        cache = self._scan_roots(cache_roots)
        logs = self._scan_roots(log_roots)

        self.finished_detail.emit(mp, apps, cache, logs)


# =============================================================================
#  AERO TITLE BAR
# =============================================================================

class AeroTitleBar(QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.parent = parent
        self.drag_pos = QPointF()
        self.setFixedHeight(92)
        self.setAttribute(Qt.WA_TranslucentBackground)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 10, 18, 10)
        layout.setSpacing(14)

        icon_label = QLabel()
        icon_label.setFixedSize(56, 56)
        icon_label.setPixmap(self._make_broom_icon(56))
        icon_label.setAttribute(Qt.WA_TranslucentBackground)
        layout.addWidget(icon_label)

        title_col = QVBoxLayout()
        title_col.setSpacing(0)
        title = QLabel("Disk Cleaner")
        title.setStyleSheet("""
            color: #ffffff;
            font-size: 28px;
            font-weight: 800;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
        """)
        subtitle = QLabel("Find and delete files to free up your harddisk.")
        subtitle.setStyleSheet("""
            color: #cfe6ff;
            font-size: 13px;
            font-style: italic;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
        """)
        title_col.addWidget(title)
        title_col.addWidget(subtitle)
        layout.addLayout(title_col)

        layout.addStretch(1)

        for text, tip in [("Home", "Start Page"), ("Settings", "Settings"),
                          ("Help", "Help"), ("Exit", "Exit")]:
            layout.addWidget(self._make_toolbar_button(text, tip))

        layout.addSpacing(16)
        for char, slot in [("—", self.parent.showMinimized),
                           ("☐", self._toggle_max),
                           ("✕", self.parent.close)]:
            wbtn = QPushButton(char)
            wbtn.setFixedSize(32, 26)
            wbtn.setCursor(Qt.PointingHandCursor)
            wbtn.setStyleSheet("""
                QPushButton {
                    background: rgba(255,255,255,35);
                    border: 1px solid rgba(255,255,255,90);
                    border-radius: 4px;
                    color: white;
                    font-weight: bold;
                    font-size: 13px;
                }
                QPushButton:hover { background: rgba(255,255,255,90); }
            """)
            wbtn.clicked.connect(slot)
            layout.addWidget(wbtn)

    def _make_broom_icon(self, size: int) -> QPixmap:
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)

        g = QRadialGradient(size * 0.35, size * 0.3, size * 0.8)
        g.setColorAt(0, QColor(255, 255, 255, 230))
        g.setColorAt(1, QColor(160, 200, 240, 180))
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor(90, 130, 170), 1.5))
        p.drawEllipse(2, 2, size - 4, size - 4)

        p.setPen(QPen(QColor(120, 80, 40), 4, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(int(size * 0.30), int(size * 0.30),
                   int(size * 0.68), int(size * 0.68))

        p.setPen(Qt.NoPen)
        p.setBrush(QColor(240, 200, 90))
        path = QPainterPath()
        path.moveTo(size * 0.58, size * 0.62)
        path.lineTo(size * 0.82, size * 0.86)
        path.lineTo(size * 0.70, size * 0.90)
        path.lineTo(size * 0.50, size * 0.70)
        path.closeSubpath()
        p.drawPath(path)
        p.end()
        return pm

    def _make_toolbar_button(self, text: str, tip: str) -> QWidget:
        w = QWidget()
        w.setFixedWidth(64)
        w.setToolTip(tip)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.setAlignment(Qt.AlignCenter)

        btn = QPushButton()
        btn.setFixedSize(38, 38)
        btn.setCursor(Qt.PointingHandCursor)
        icon_char = {"Home": "⌂", "Settings": "⚙", "Help": "?",
                     "Exit": "⏻"}.get(text, "•")
        btn.setText(icon_char)
        btn.setStyleSheet("""
            QPushButton {
                background: qradialgradient(cx:0.5, cy:0.35, radius:0.8,
                    fx:0.5, fy:0.3,
                    stop:0 rgba(255,255,255,240),
                    stop:1 rgba(140,190,235,220));
                border: 1.5px solid rgba(255,255,255,180);
                border-radius: 19px;
                color: #1b4a7a;
                font-size: 17px;
                font-weight: bold;
            }
            QPushButton:hover { border: 2px solid white; }
        """)
        lay.addWidget(btn, alignment=Qt.AlignCenter)

        lbl = QLabel(text)
        lbl.setAlignment(Qt.AlignCenter)
        lbl.setStyleSheet("""
            color: #e8f4ff;
            font-size: 11px;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
        """)
        lay.addWidget(lbl)

        if text == "Exit":
            btn.clicked.connect(self.parent.close)
        return w

    def _toggle_max(self):
        if self.parent.isMaximized():
            self.parent.showNormal()
        else:
            self.parent.showMaximized()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.drag_pos = event.globalPosition()
            event.accept()

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton and not self.drag_pos.isNull():
            delta = event.globalPosition() - self.drag_pos
            self.parent.move(self.parent.pos() + delta.toPoint())
            self.drag_pos = event.globalPosition()
            event.accept()

    def mouseReleaseEvent(self, event):
        self.drag_pos = QPointF()


# =============================================================================
#  SEGMENTED MAC-STYLE DISK BAR
# =============================================================================

class SegmentedBar(QWidget):
    def __init__(self, segments: List[Tuple[str, int, QColor]], total: int, parent=None):
        super().__init__(parent)
        self.segments = segments
        self.total = max(total, 1)
        self.setMinimumHeight(22)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMouseTracking(True)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        radius = 8

        p.setPen(QPen(QColor(20, 40, 70, 160), 1))
        p.setBrush(QColor(40, 55, 80, 180))
        p.drawRoundedRect(rect, radius, radius)

        path = QPainterPath()
        path.addRoundedRect(rect, radius, radius)
        p.setClipPath(path)

        x = rect.left()
        for label, value, color in self.segments:
            w = rect.width() * (value / self.total)
            if w < 0.5:
                continue
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawRect(QRectF(x, rect.top(), w, rect.height()))
            x += w

        gloss = QLinearGradient(0, rect.top(), 0, rect.top() + rect.height() * 0.55)
        gloss.setColorAt(0, QColor(255, 255, 255, 95))
        gloss.setColorAt(1, QColor(255, 255, 255, 0))
        p.setBrush(QBrush(gloss))
        p.setPen(Qt.NoPen)
        p.drawRect(QRectF(rect.left(), rect.top(), rect.width(), rect.height() * 0.55))

        p.setClipping(False)
        p.end()

    def mouseMoveEvent(self, event):
        x_frac = event.position().x() / max(self.width(), 1)
        acc = 0.0
        for label, value, color in self.segments:
            frac = value / self.total
            if acc <= x_frac <= acc + frac:
                QToolTip.showText(
                    event.globalPosition().toPoint(),
                    f"{label}: {human_bytes(value)}"
                )
                return
            acc += frac
        QToolTip.hideText()


# =============================================================================
#  DISK CARD (clickable)
# =============================================================================

class DiskCard(QFrame):
    clicked = Signal(object)  # emits DiskInfo

    def __init__(self, disk: DiskInfo, parent=None):
        super().__init__(parent)
        self.disk = disk
        self.setObjectName("DiskCard")
        self.setStyleSheet("""
            QFrame#DiskCard {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(255,255,255,190),
                    stop:1 rgba(225,238,250,170));
                border: 1px solid rgba(120,160,200,180);
                border-radius: 10px;
            }
            QFrame#DiskCard:hover {
                border: 2px solid #2f75b5;
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(255,255,255,230),
                    stop:1 rgba(210,232,250,200));
            }
        """)
        self.setMinimumHeight(152)
        self.setCursor(Qt.PointingHandCursor)

        root = QHBoxLayout(self)
        root.setContentsMargins(14, 12, 14, 12)
        root.setSpacing(14)

        drive = QLabel()
        drive.setFixedSize(72, 72)
        drive.setPixmap(self._make_drive_icon(72))
        drive.setAlignment(Qt.AlignCenter)
        root.addWidget(drive)

        col = QVBoxLayout()
        col.setSpacing(4)

        top = QHBoxLayout()
        name_lbl = QLabel(f"{disk.mountpoint}  ({disk.device})")
        name_lbl.setStyleSheet("""
            color: #12365a;
            font-size: 14px;
            font-weight: 800;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
        """)
        top.addWidget(name_lbl)
        top.addStretch(1)

        free_lbl = QLabel(f"{human_bytes(disk.free)} free of {human_bytes(disk.total)}")
        free_lbl.setStyleSheet("""
            color: #1b4a7a;
            font-size: 12px;
            font-weight: 600;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
        """)
        top.addWidget(free_lbl)
        col.addLayout(top)

        bar = SegmentedBar(disk.segments, disk.total)
        col.addWidget(bar)

        legend_row = QHBoxLayout()
        legend_row.setSpacing(10)
        for label, value, color in disk.segments:
            if label == "Free":
                continue
            item = QWidget()
            il = QHBoxLayout(item)
            il.setContentsMargins(0, 0, 0, 0)
            il.setSpacing(4)
            swatch = QLabel()
            swatch.setFixedSize(11, 11)
            swatch.setStyleSheet(f"""
                background: {color.name()};
                border: 1px solid rgba(0,0,0,80);
                border-radius: 2px;
            """)
            text = QLabel(f"{label}  {human_bytes(value)}")
            text.setStyleSheet("""
                color: #24486b;
                font-size: 11px;
                font-family: "Segoe UI", "DejaVu Sans", sans-serif;
            """)
            il.addWidget(swatch)
            il.addWidget(text)
            legend_row.addWidget(item)
        legend_row.addStretch(1)
        col.addLayout(legend_row)

        root.addLayout(col, 1)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.disk)
            event.accept()

    def _make_drive_icon(self, size: int) -> QPixmap:
        pm = QPixmap(size, size)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)

        body = QRectF(size * 0.14, size * 0.22, size * 0.72, size * 0.52)
        g = QLinearGradient(body.topLeft(), body.bottomLeft())
        g.setColorAt(0, QColor(250, 252, 255))
        g.setColorAt(0.5, QColor(200, 214, 230))
        g.setColorAt(1, QColor(150, 170, 192))
        p.setBrush(QBrush(g))
        p.setPen(QPen(QColor(90, 110, 135), 1.5))
        p.drawRoundedRect(body, 8, 8)

        slot = QRectF(size * 0.24, size * 0.60, size * 0.52, size * 0.07)
        p.setBrush(QColor(60, 75, 95))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(slot, 3, 3)

        p.setBrush(QColor(110, 220, 140))
        p.drawEllipse(QPointF(size * 0.76, size * 0.64), size * 0.035, size * 0.035)

        p.setBrush(QColor(180, 200, 220, 160))
        p.setPen(QPen(QColor(120, 140, 160), 1))
        p.drawEllipse(QPointF(size * 0.42, size * 0.44), size * 0.13, size * 0.13)

        p.end()
        return pm


# =============================================================================
#  DETAIL TABLE WIDGET
# =============================================================================

class DetailTable(QTableWidget):
    def __init__(self, parent=None):
        super().__init__(0, 4, parent)
        self.setHorizontalHeaderLabels(["Name", "Path", "Size", "Risk"])
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.verticalHeader().setVisible(False)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionBehavior(QTableWidget.SelectRows)
        self.setStyleSheet("""
            QTableWidget {
                background: rgba(255,255,255,215);
                border: 1px solid #9db9d6;
                border-radius: 4px;
                color: #12365a;
                font-size: 12px;
                font-family: "Segoe UI", "DejaVu Sans", sans-serif;
                gridline-color: #d8e4f0;
            }
            QHeaderView::section {
                background: #d6e8f8;
                color: #12365a;
                padding: 4px;
                border: 1px solid #9db9d6;
                font-weight: 700;
            }
            QTableWidget::item:selected {
                background: #cfe6ff;
                color: #12365a;
            }
        """)

    def populate(self, items: List[DetailItem]):
        self.setRowCount(0)
        for it in items:
            row = self.rowCount()
            self.insertRow(row)
            self.setItem(row, 0, QTableWidgetItem(it.name))
            self.setItem(row, 1, QTableWidgetItem(it.path))
            self.setItem(row, 2, QTableWidgetItem(human_bytes(it.size)))
            risk_item = QTableWidgetItem(it.risk)
            color = {"Safe": QColor("#1f7a3f"), "Caution": QColor("#a86a00"),
                     "Report": QColor("#5a6b7a")}.get(it.risk, QColor("#12365a"))
            risk_item.setForeground(color)
            self.setItem(row, 3, risk_item)


# =============================================================================
#  MAIN WINDOW
# =============================================================================

class AeroDiskCleaner(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("Disk Cleaner")
        self.resize(1280, 820)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowSystemMenuHint)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self.disks: List[DiskInfo] = []
        self.scanner = DiskScanner()
        self.scanner.finished_scan.connect(self.on_scan_finished)

        self.detail_scanner = None

        self._build_ui()
        self.scanner.start()

    # ------------------------------------------------------------------
    def _build_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.frame = QFrame()
        self.frame.setObjectName("AeroFrame")
        self.frame.setStyleSheet("""
            QFrame#AeroFrame {
                background: qlineargradient(x1:0, y1:0, x2:0, y2:1,
                    stop:0 rgba(52, 112, 168, 245),
                    stop:0.35 rgba(86, 152, 206, 240),
                    stop:0.36 rgba(180, 215, 245, 235),
                    stop:1 rgba(205, 228, 248, 235));
                border: 1px solid rgba(30, 70, 110, 220);
                border-radius: 10px;
            }
        """)
        outer.addWidget(self.frame)

        frame_lay = QVBoxLayout(self.frame)
        frame_lay.setContentsMargins(0, 0, 0, 0)
        frame_lay.setSpacing(0)

        self.title_bar = AeroTitleBar(self)
        frame_lay.addWidget(self.title_bar)

        # Search path row
        path_row = QWidget()
        prl = QHBoxLayout(path_row)
        prl.setContentsMargins(18, 4, 18, 8)
        prl.setSpacing(8)

        prl.addWidget(self._label("Search Paths:"))
        self.path_combo = QComboBox()
        self.path_combo.setEditable(True)
        self.path_combo.addItems(["/", "/home", "/var", "/tmp"])
        self.path_combo.setMinimumHeight(26)
        self.path_combo.setStyleSheet("""
            QComboBox {
                background: white;
                border: 1px solid #7ea6cc;
                border-radius: 4px;
                padding: 3px 8px;
                color: #12365a;
                font-size: 12px;
            }
            QComboBox QAbstractItemView {
                background: white;
                selection-background-color: #cfe6ff;
                color: #12365a;
            }
        """)
        prl.addWidget(self.path_combo, 1)

        self.rescan_btn = QPushButton("Rescan Disks")
        self.rescan_btn.setStyleSheet(aero_button_stylesheet())
        self.rescan_btn.setCursor(Qt.PointingHandCursor)
        self.rescan_btn.clicked.connect(self.rescan)
        prl.addWidget(self.rescan_btn)

        frame_lay.addWidget(path_row)

        # 50/50 split
        split = QWidget()
        split_lay = QHBoxLayout(split)
        split_lay.setContentsMargins(14, 0, 14, 14)
        split_lay.setSpacing(12)

        # ---- LEFT: disks list ----
        left_panel = QFrame()
        left_panel.setObjectName("GlassPanel")
        left_panel.setStyleSheet("""
            QFrame#GlassPanel {
                background: rgba(240, 248, 255, 150);
                border: 1px solid rgba(120, 160, 200, 160);
                border-radius: 8px;
            }
        """)
        ll = QVBoxLayout(left_panel)
        ll.setContentsMargins(10, 10, 10, 10)
        ll.setSpacing(8)

        disks_header = QLabel("Storage Devices  —  click for details")
        disks_header.setStyleSheet("""
            color: #12365a;
            font-size: 14px;
            font-weight: 800;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
        """)
        ll.addWidget(disks_header)

        self.disk_scroll = QScrollArea()
        self.disk_scroll.setWidgetResizable(True)
        self.disk_scroll.setFrameShape(QFrame.NoFrame)
        self.disk_scroll.setStyleSheet("background: transparent;")
        self.disk_container = QWidget()
        self.disk_container.setStyleSheet("background: transparent;")
        self.disk_layout = QVBoxLayout(self.disk_container)
        self.disk_layout.setContentsMargins(0, 0, 0, 0)
        self.disk_layout.setSpacing(10)
        self.disk_layout.addStretch(1)
        self.disk_scroll.setWidget(self.disk_container)
        ll.addWidget(self.disk_scroll, 1)

        split_lay.addWidget(left_panel, 1)

        # ---- RIGHT: stacked detail/cleanup ----
        right_panel = QFrame()
        right_panel.setObjectName("GlassPanel")
        right_panel.setStyleSheet(left_panel.styleSheet())
        rl = QVBoxLayout(right_panel)
        rl.setContentsMargins(12, 10, 12, 10)
        rl.setSpacing(8)

        self.right_stack = QStackedWidget()

        # ----- Page 0: welcome/cleanup summary -----
        self.welcome_page = QWidget()
        wl = QVBoxLayout(self.welcome_page)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(8)

        hint = QLabel("Click a storage device on the left to inspect apps, cache, and logs.")
        hint.setWordWrap(True)
        hint.setStyleSheet("""
            color: #24486b;
            font-size: 13px;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
            padding: 12px;
        """)
        wl.addWidget(hint)
        wl.addStretch(1)
        self.right_stack.addWidget(self.welcome_page)

        # ----- Page 1: detail view -----
        self.detail_page = QWidget()
        dl = QVBoxLayout(self.detail_page)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(6)

        # header row with back button + title
        header_row = QHBoxLayout()
        self.back_btn = QPushButton("← Back")
        self.back_btn.setStyleSheet(aero_button_stylesheet())
        self.back_btn.setCursor(Qt.PointingHandCursor)
        self.back_btn.clicked.connect(lambda: self.right_stack.setCurrentIndex(0))
        header_row.addWidget(self.back_btn)

        self.detail_title = QLabel("")
        self.detail_title.setStyleSheet("""
            color: #12365a;
            font-size: 14px;
            font-weight: 800;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
        """)
        header_row.addWidget(self.detail_title, 1)
        dl.addLayout(header_row)

        self.detail_status = QLabel("Scanning…")
        self.detail_status.setStyleSheet("""
            color: #3a6a9a;
            font-size: 11px;
            font-style: italic;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
        """)
        dl.addWidget(self.detail_status)

        self.tabs = QTabWidget()
        self.tabs.setStyleSheet("""
            QTabWidget::pane {
                border: 1px solid #9db9d6;
                border-radius: 4px;
                background: rgba(255,255,255,180);
            }
            QTabBar::tab {
                background: #d6e8f8;
                color: #12365a;
                padding: 6px 16px;
                border: 1px solid #9db9d6;
                border-bottom: none;
                border-top-left-radius: 4px;
                border-top-right-radius: 4px;
                font-weight: 700;
                font-size: 12px;
                font-family: "Segoe UI", "DejaVu Sans", sans-serif;
            }
            QTabBar::tab:selected {
                background: white;
                border-bottom: 1px solid white;
            }
        """)

        self.apps_table = DetailTable()
        self.cache_table = DetailTable()
        self.logs_table = DetailTable()

        self.tabs.addTab(self.apps_table, "Apps")
        self.tabs.addTab(self.cache_table, "Cache")
        self.tabs.addTab(self.logs_table, "Logs")
        dl.addWidget(self.tabs, 1)

        self.right_stack.addWidget(self.detail_page)

        rl.addWidget(self.right_stack, 1)
        split_lay.addWidget(right_panel, 1)
        frame_lay.addWidget(split, 1)

    # ------------------------------------------------------------------
    def _label(self, text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet("""
            color: #12365a;
            font-size: 12px;
            font-weight: 600;
            font-family: "Segoe UI", "DejaVu Sans", sans-serif;
        """)
        return lbl

    # ------------------------------------------------------------------
    def rescan(self):
        self.scanner = DiskScanner()
        self.scanner.finished_scan.connect(self.on_scan_finished)
        self.scanner.start()

    def on_scan_finished(self, disks: List[DiskInfo]):
        self.disks = disks
        while self.disk_layout.count() > 1:
            item = self.disk_layout.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        for disk in disks:
            card = DiskCard(disk)
            card.clicked.connect(self.on_disk_clicked)
            self.disk_layout.insertWidget(self.disk_layout.count() - 1, card)

    # ------------------------------------------------------------------
    def on_disk_clicked(self, disk: DiskInfo):
        self.detail_title.setText(f"Details — {disk.mountpoint} ({disk.device})")
        self.detail_status.setText("Scanning apps, cache, and logs…")
        self.apps_table.setRowCount(0)
        self.cache_table.setRowCount(0)
        self.logs_table.setRowCount(0)
        self.right_stack.setCurrentIndex(1)

        self.detail_scanner = DetailScanner(disk)
        self.detail_scanner.finished_detail.connect(self.on_detail_finished)
        self.detail_scanner.start()

    def on_detail_finished(self, mp: str, apps: list, cache: list, logs: list):
        self.apps_table.populate(apps)
        self.cache_table.populate(cache)
        self.logs_table.populate(logs)
        total_apps = sum(x.size for x in apps)
        total_cache = sum(x.size for x in cache)
        total_logs = sum(x.size for x in logs)
        self.detail_status.setText(
            f"Done — Apps: {human_bytes(total_apps)}  |  "
            f"Cache: {human_bytes(total_cache)}  |  "
            f"Logs: {human_bytes(total_logs)}"
        )


# =============================================================================
#  ENTRY POINT
# =============================================================================

def main():
    app = QApplication(sys.argv)
    win = AeroDiskCleaner()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()