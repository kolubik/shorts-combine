"""Численные сигналы для поиска моментов.

Видео модели не отдаём: извлекаем дешёвые детерминированные признаки,
из них собираем окна-кандидаты. Воспроизводимо и отлаживаемо.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path


def rms_series(media: Path, window: float = 1.0) -> list[dict]:
    """Громкость по окнам через astats. Пики = смех, крик, реакция."""
    sr = 48000
    # reset у astats считается в КАДРАХ, а не в сэмплах (кадр ~1024 сэмпла).
    # Поэтому сначала режем звук на кадры ровно по window секунд, затем
    # reset=1 — одно значение RMS на окно.
    n = max(1, int(sr * window))
    err = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(media), "-vn",
         "-af", f"aresample={sr},asetnsamples=n={n}:p=0,astats=metadata=1:reset=1,"
                "ametadata=print:key=lavfi.astats.Overall.RMS_level",
         "-f", "null", "-"],
        capture_output=True, text=True).stderr

    out: list[dict] = []
    t = None
    for line in err.splitlines():
        # строки идут с префиксом "[Parsed_ametadata_N @ 0x...]" — search, не match
        m = re.search(r"frame:\d+\s+pts:\d+\s+pts_time:([\d.]+)", line)
        if m:
            t = float(m.group(1))
        elif "RMS_level=" in line and t is not None:
            raw = line.split("=", 1)[1].strip()
            try:
                val = float(raw)
            except ValueError:
                continue  # astats печатает -inf на тишине
            out.append({"t": t, "rms": val})
    return out


def scene_cuts(media: Path, threshold: float = 27.0) -> list[float]:
    """Границы склеек. Плотность склеек = экшен."""
    from scenedetect import open_video, SceneManager
    from scenedetect.detectors import ContentDetector

    video = open_video(str(media))
    sm = SceneManager()
    sm.add_detector(ContentDetector(threshold=threshold))
    sm.detect_scenes(video, show_progress=False)
    return [s[0].get_seconds() for s in sm.get_scene_list()]


def word_density(words: list[dict], duration: float, window: float = 5.0) -> list[dict]:
    """Плотность речи: пустые участки — плохие точки входа."""
    if duration <= 0:
        return []
    buckets: list[dict] = []
    n = int(duration // window) + 1
    counts = [0] * n
    questions = [0] * n
    for w in words:
        i = min(n - 1, int(w["start"] // window))
        counts[i] += 1
        if w["word"].rstrip().endswith(("?", "!")):
            questions[i] += 1
    for i in range(n):
        buckets.append({"t": i * window, "words": counts[i], "emotive": questions[i]})
    return buckets


def collect(media: Path, words: list[dict], duration: float, out_json: Path) -> dict:
    data = {
        "rms": rms_series(media),
        "cuts": scene_cuts(media),
        "density": word_density(words, duration),
        "duration": duration,
    }
    out_json.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data
