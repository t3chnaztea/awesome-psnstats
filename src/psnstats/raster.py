"""Best-effort SVG -> PNG using a Chrome/Chromium already on the machine.

Rasterizing is optional on purpose. ``psnstats`` has exactly one runtime
dependency (``psnawp``), and neither cairosvg (a C library chain) nor a bundled
browser is worth adding for a picture. If a browser is already installed we use
it; if not, the SVG is still written and the caller says how to convert it.

Nothing here raises on failure: :func:`svg_to_png` returns ``None`` and the
export continues.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

__all__ = ["find_browser", "svg_to_png"]

# Checked in order. PATH names first (cheap), then the usual install locations.
_PATH_NAMES = (
    "chrome-headless-shell",
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "chrome",
    "msedge",
)

_MAC_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
)

_LINUX_PATHS = (
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/google-chrome",
    "/snap/bin/chromium",
)

_WIN_PATHS = (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
)


def _playwright_cached() -> list[Path]:
    """Chromium builds Playwright may have cached, newest first."""
    roots = [
        Path.home() / "Library/Caches/ms-playwright",  # macOS
        Path.home() / ".cache/ms-playwright",  # Linux
        Path.home() / "AppData/Local/ms-playwright",  # Windows
    ]
    found: list[Path] = []
    for root in roots:
        if not root.is_dir():
            continue
        for build in sorted(root.glob("chromium*"), reverse=True):
            for pattern in (
                "chrome-headless-shell-*/chrome-headless-shell",
                "chrome-*/Chromium.app/Contents/MacOS/Chromium",
                "chrome-*/chrome",
                "chrome-*/chrome.exe",
            ):
                found.extend(p for p in build.glob(pattern) if p.is_file())
    return found


def find_browser() -> str | None:
    """Return a usable Chrome-family executable path, or ``None``."""
    for name in _PATH_NAMES:
        resolved = shutil.which(name)
        if resolved:
            return resolved

    candidates: tuple[str, ...] = ()
    if sys.platform == "darwin":
        candidates = _MAC_PATHS
    elif sys.platform.startswith("win"):
        candidates = _WIN_PATHS
    else:
        candidates = _LINUX_PATHS
    for path in candidates:
        if Path(path).is_file():
            return path

    for path in _playwright_cached():
        return str(path)
    return None


def svg_to_png(
    svg: str, png_path: Path, width: int, height: int, browser: str | None = None
) -> Path | None:
    """Render ``svg`` to ``png_path``. Returns the path, or ``None`` if unable.

    The SVG is wrapped in a zero-margin HTML document rather than screenshotted
    directly: a standalone SVG document gets the browser's default body margin
    and background, which shifts the image and leaves a white border.
    """
    # Drop a card left by an earlier run the same day, so a failed render can't
    # pass the old picture off as this one.
    png_path = png_path.resolve()
    png_path.unlink(missing_ok=True)

    exe = browser or find_browser()
    if not exe:
        return None

    with tempfile.TemporaryDirectory(prefix="psnstats-card-") as tmp:
        page = Path(tmp) / "card.html"
        page.write_text(
            "<!doctype html><meta charset=utf-8>"
            "<style>html,body{margin:0;padding:0;background:transparent;"
            "overflow:hidden}svg{display:block}</style>" + svg,
            encoding="utf-8",
        )
        cmd = [
            exe,
            "--headless",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-sandbox",
            "--force-device-scale-factor=1",
            f"--screenshot={png_path}",
            f"--window-size={width},{height}",
            page.as_uri(),
        ]
        try:
            proc = subprocess.run(cmd, capture_output=True, timeout=90)
        except (OSError, subprocess.SubprocessError):
            return None

    if png_path.exists() and png_path.stat().st_size > 0:
        return png_path
    # Older builds reject bare --headless; retry once with the explicit mode.
    if proc.returncode != 0:
        return _retry_new_headless(exe, svg, png_path, width, height)
    return None


def _retry_new_headless(
    exe: str, svg: str, png_path: Path, width: int, height: int
) -> Path | None:
    with tempfile.TemporaryDirectory(prefix="psnstats-card-") as tmp:
        page = Path(tmp) / "card.html"
        page.write_text(
            "<!doctype html><meta charset=utf-8>"
            "<style>html,body{margin:0;padding:0;overflow:hidden}svg{display:block}</style>"
            + svg,
            encoding="utf-8",
        )
        cmd = [
            exe,
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-sandbox",
            f"--screenshot={png_path}",
            f"--window-size={width},{height}",
            page.as_uri(),
        ]
        try:
            subprocess.run(cmd, capture_output=True, timeout=90)
        except (OSError, subprocess.SubprocessError):
            return None
    return png_path if png_path.exists() and png_path.stat().st_size > 0 else None
