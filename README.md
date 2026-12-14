# Aero Disk Cleaner

> **⚠️ AI-Generated Project & Unmaintained**
>
> This project was generated with the assistance of AI. It is provided as-is for educational, experimental, and personal use.
>
> **It is not actively maintained.** Issues and pull requests may not be reviewed or merged. Expect rough edges, incomplete features, and no guarantees of future updates or bug fixes.

A nostalgic, cross-platform disk usage analyzer and cleanup tool for Linux, inspired by the classic Windows 7 "Aero" Disk Cleaner and the macOS Storage overview.

It gives you a quick overview of your mounted drives, segmented usage bars, and a clickable detail view showing what is actually taking up space (Apps, Cache, Logs) — including heavy dev caches like JetBrains, pip, Spotify, and browser caches.

---

## Features

- **Aero-inspired UI**: Frameless window, glossy title bar, classic toolbar buttons, and Windows 7-style form controls.
- **macOS-style Storage Overview**: Displays mounted disks as cards with free/total space, glossy drive icons, and segmented usage bars.
- **Clickable Disk Details**: Click any disk card to inspect real scanned sizes for:
  - **Apps**: `/usr`, `/usr/local`, `/opt`, Flatpak, Snap, Wine, AppImages, etc.
  - **Cache**: JetBrains IDE caches, pip, Spotify, Firefox, Chrome, Chromium, NVIDIA, APT/Pacman/DNF, thumbnails, Trash, etc.
  - **Logs**: `/var/log`, systemd journal, crash dumps, user state.
- **Risk Indicators**: Cleanup rules and detail items are tagged as `Safe`, `Caution`, or `Report`.
- **Background Scanning**: Disk and detail scans run in `QThread` workers so the UI remains responsive.
- **Safety First**: Cleanup actions default to dry-run summaries. No automatic or destructive deletion is wired by default.
- **Time-Budgeted Traversal**: Directory size scanning uses a time budget per root so clicking a disk does not hang the interface.

---

---

## Requirements

- Linux (tested conceptually on Ubuntu/Debian-based systems; other distros should work)
- Python 3.10+
- PySide6 (Qt 6)
- `psutil`

Optional (for RAR extraction / archive management related to game installs, if used alongside):
- `unrar` or `p7zip-full`

---

## Installation

```bash
git clone https://github.com/yourusername/aero-disk-cleaner.git
cd aero-disk-cleaner

python3 -m venv .venv
source .venv/bin/activate

pip install PySide6 psutil
