"""Рендер клипа в 9:16: видео -> (3D-слой) -> впечатанные субтитры."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from .. import ffmpeg
from ..config import JobConfig, RenderProfile


def _base_chain(strategy: str, w: int, h: int) -> str:
    """Граф фильтров кадрирования. Выход — метка [vbase]."""
    if strategy == "blur_pad":
        # Широкий кадр целиком + размытая подложка. Ничего не обрезается.
        return (f"[0:v]split=2[bg][fg];"
                f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},boxblur=25:5[bg2];"
                f"[fg]scale={w}:-2[fg2];"
                f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2[vbase]")
    if strategy == "split_cam":
        top_h = int(h * 0.6) // 2 * 2
        return (f"[0:v]split=2[a][b];"
                f"[a]crop=iw:ih*0.75:0:0,scale={w}:{top_h}[top];"
                f"[b]crop=iw*0.25:ih*0.25:0:ih*0.75,scale={w}:{h - top_h}[bot];"
                f"[top][bot]vstack=inputs=2[vbase]")
    # face_crop: центральный кроп 9:16
    return f"[0:v]crop=ih*9/16:ih:(iw-ih*9/16)/2:0,scale={w}:{h}[vbase]"


def overlay_frames(overlay_dir: Path | None) -> int:
    if not overlay_dir or not overlay_dir.is_dir():
        return 0
    return len(list(overlay_dir.glob("*.png")))


def render_clip(source: Path, start: float, end: float, out: Path, *,
                strategy: str = "blur_pad", ass: Path | None = None,
                profile: RenderProfile, cfg: JobConfig,
                loudnorm: dict | None = None,
                overlay_dir: Path | None = None, overlay_fps: int = 30,
                on_progress: Callable[[float], None] | None = None) -> Path:
    duration = round(end - start, 3)
    if duration <= 0:
        raise ValueError(f"пустой интервал: {start}..{end}")
    w, h = profile.width, profile.height
    source = Path(source).resolve()
    out = Path(out).resolve()

    # ВАЖНО: -ss до -i + -t. Связка -ss/-to до -i отсчитывает -to от
    # начала файла, а не от точки входа, и даёт неверную длительность.
    args = ["ffmpeg", "-y", "-loglevel", "error",
            "-ss", f"{start:.3f}", "-i", str(source), "-t", f"{duration:.3f}"]

    graph = _base_chain(strategy, w, h)
    last = "vbase"

    # 3D-слой: PNG-последовательность с альфой, отрендеренная в браузере.
    # Кладётся МЕЖДУ видео и субтитрами — титры всегда поверх объектов.
    if overlay_frames(overlay_dir):
        args += ["-framerate", str(overlay_fps),
                 "-i", str((overlay_dir / "%05d.png").resolve())]
        graph += (f";[1:v]scale={w}:{h},format=rgba[ov]"
                  f";[{last}][ov]overlay=0:0:format=auto:eof_action=pass[v3d]")
        last = "v3d"

    if ass:
        graph += f";[{last}]ass={ass.name}[vout]"   # имя без пути: запускаем из папки ass
        last = "vout"

    args += ["-filter_complex", graph, "-map", f"[{last}]", "-map", "0:a:0?"]

    if loudnorm:
        af = (f"loudnorm=I={cfg.loudness_target}:TP=-1.5:LRA=11"
              f":measured_I={loudnorm['input_i']}:measured_TP={loudnorm['input_tp']}"
              f":measured_LRA={loudnorm['input_lra']}:measured_thresh={loudnorm['input_thresh']}"
              f":linear=true")
    else:
        af = f"loudnorm=I={cfg.loudness_target}:TP=-1.5:LRA=11"

    # Пишем во временный файл и атомарно переименовываем: иначе плеер
    # читает недописанный final.mp4, а прерванный рендер оставляет битый
    # файл, который выглядит как готовый.
    tmp_out = out.with_name(out.stem + ".part.mp4")
    args += ["-af", af, "-t", f"{duration:.3f}",
             "-c:v", "libx264", "-preset", profile.preset, "-crf", str(profile.crf),
             "-pix_fmt", "yuv420p", "-r", str(profile.fps),
             "-c:a", "aac", "-b:a", profile.audio_bitrate, "-ar", "48000",
             "-movflags", "+faststart", str(tmp_out)]

    cwd = os.getcwd()
    try:
        if ass:
            os.chdir(ass.parent)  # ass= резолвится относительно cwd
        ffmpeg.run(args, total_duration=duration, on_progress=on_progress)
        tmp_out.replace(out)
    finally:
        os.chdir(cwd)
        tmp_out.unlink(missing_ok=True)
    return out
