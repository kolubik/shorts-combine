"""Точка входа приложения: локальный сервер + нативное окно.

На Windows/macOS открывается окно через pywebview (WebView2 / WKWebView).
Если pywebview недоступен — открывается системный браузер.
"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    d = base / "ShortsCombine"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _bundled_ffmpeg() -> None:
    """В собранном .exe ffmpeg лежит рядом — ставим его первым в PATH."""
    root = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    for cand in (root / "ffmpeg", root.parent / "ffmpeg", Path(sys.executable).parent / "ffmpeg"):
        if (cand / ("ffmpeg.exe" if sys.platform == "win32" else "ffmpeg")).exists():
            os.environ["PATH"] = str(cand) + os.pathsep + os.environ.get("PATH", "")
            return


class JsApi:
    def pick_file(self):
        import webview
        res = webview.windows[0].create_file_dialog(
            webview.OPEN_DIALOG,
            file_types=("Видео (*.mp4;*.mkv;*.mov;*.avi;*.webm;*.ts;*.m4v)", "Все файлы (*.*)"))
        return res[0] if res else None


def _windowed_fixes(data: Path) -> None:
    """Исправления для оконного .exe (PyInstaller console=False).

    1. sys.stdout/stderr = None: tqdm при загрузке модели Whisper пишет в
       stderr и роняет приложение. Направляем вывод в лог-файл.
    2. Каждый subprocess (а ffmpeg вызывается десятки раз) открывал бы
       чёрное окно консоли. Ставим CREATE_NO_WINDOW по умолчанию.
    """
    if sys.stdout is None or sys.stderr is None:
        log = open(data / "shorts-combine.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log
    if sys.platform == "win32":
        import subprocess
        _orig = subprocess.Popen.__init__

        def _init(self, *a, **kw):
            kw.setdefault("creationflags", 0)
            kw["creationflags"] |= subprocess.CREATE_NO_WINDOW
            _orig(self, *a, **kw)
        subprocess.Popen.__init__ = _init


def main() -> None:
    data = _data_dir()
    _windowed_fixes(data)

    import uvicorn
    from shorts_app.server import create_app

    _bundled_ffmpeg()
    work = Path(os.environ.get("SHORTS_WORK", data / "projects"))
    port = int(os.environ.get("SHORTS_PORT", 0)) or _free_port()
    url = f"http://127.0.0.1:{port}/"

    server = uvicorn.Server(uvicorn.Config(create_app(work), host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True).start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.05)

    if os.environ.get("SHORTS_HEADLESS"):
        print(f"Shorts Combine: {url}  (проекты: {work})", flush=True)
        threading.Event().wait()
        return
    try:
        import webview
        webview.create_window("Shorts Combine", url, width=1360, height=860,
                              min_size=(980, 640), js_api=JsApi(), background_color="#0d0e11")
        webview.start()
    except Exception:
        webbrowser.open(url)
        print(f"Открыто в браузере: {url}  (Ctrl+C — выход)", flush=True)
        threading.Event().wait()


if __name__ == "__main__":
    main()
