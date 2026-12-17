"""Обёртка над ffmpeg/ffprobe с парсингом прогресса."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Iterable


class FFmpegError(RuntimeError):
    pass


def require_tools() -> dict[str, str | None]:
    tools = {t: shutil.which(t) for t in ("ffmpeg", "ffprobe")}
    missing = [t for t, p in tools.items() if not p]
    if missing:
        raise FFmpegError(
            f"Не найдены: {', '.join(missing)}. Установите FFmpeg "
            "(brew install ffmpeg / winget install Gyan.FFmpeg / apt install ffmpeg)"
        )
    return tools


def has_filter(name: str) -> bool:
    out = subprocess.run(["ffmpeg", "-hide_banner", "-filters"],
                         capture_output=True, text=True).stdout
    return re.search(rf"^\s*\S+\s+{re.escape(name)}\s", out, re.M) is not None


def probe(path: Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
        capture_output=True, text=True)
    if r.returncode != 0:
        raise FFmpegError(f"ffprobe failed: {r.stderr.strip()[:300]}")
    return json.loads(r.stdout)


def media_info(path: Path) -> dict:
    """Нормализованная сводка: размеры, fps, длительность, наличие звука."""
    data = probe(path)
    v = next((s for s in data["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in data["streams"] if s["codec_type"] == "audio"), None)
    fps = 0.0
    if v and v.get("r_frame_rate", "0/0") != "0/0":
        num, _, den = v["r_frame_rate"].partition("/")
        fps = float(num) / float(den or 1)
    return {
        "width": int(v["width"]) if v else 0,
        "height": int(v["height"]) if v else 0,
        "fps": round(fps, 3),
        "duration": float(data["format"].get("duration", 0.0)),
        "has_audio": a is not None,
        "vcodec": v.get("codec_name") if v else None,
        "acodec": a.get("codec_name") if a else None,
        "pix_fmt": v.get("pix_fmt") if v else None,
    }


def run(args: Iterable[str], *, total_duration: float | None = None,
        on_progress: Callable[[float], None] | None = None) -> str:
    """Запуск ffmpeg. При on_progress читает -progress и отдаёт долю 0..1."""
    argv = list(args)
    if on_progress and total_duration:
        argv = argv[:1] + ["-progress", "pipe:1", "-nostats"] + argv[1:]

    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if on_progress and total_duration:
        for line in proc.stdout:
            if line.startswith("out_time_us="):
                raw = line.split("=", 1)[1].strip()
                if raw.isdigit():
                    on_progress(min(1.0, int(raw) / 1e6 / total_duration))
    _, err = proc.communicate()
    if proc.returncode != 0:
        raise FFmpegError(f"ffmpeg failed:\n{err.strip()[-1500:]}")
    return err


def measure_loudness(path: Path) -> dict:
    """Первый проход loudnorm. Однопроходная нормализация врёт до +-2 LUFS."""
    err = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af",
         "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"],
        capture_output=True, text=True).stderr
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", err, re.S)
    if not m:
        raise FFmpegError("loudnorm не вернул JSON — проверьте, что в файле есть звук")
    return json.loads(m.group(0))


def measure_ebur128(path: Path) -> dict:
    """Итоговый замер громкости готового файла (для QA)."""
    err = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
         "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True).stderr
    tail = err[-2500:]
    def grab(label: str) -> float | None:
        m = re.search(rf"{label}:\s*(-?\d+\.?\d*)", tail)
        return float(m.group(1)) if m else None
    return {"integrated_lufs": grab("I"), "true_peak_dbtp": grab("Peak"),
            "lra": grab("LRA")}


def extract_frame(src: Path, at: float, dst: Path) -> Path:
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{at:.3f}", "-i", str(src),
         "-frames:v", "1", str(dst)])
    return dst
