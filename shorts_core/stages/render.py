"""Рендер клипа в 9:16 с впечатанными субтитрами."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .. import ffmpeg
from ..config import JobConfig, RenderProfile


def _vfilter(strategy: str, prof: RenderProfile, ass_name: str | None) -> tuple[list[str], bool]:
    """Возвращает (аргументы фильтра, использован ли filter_complex)."""
    w, h = prof.width, prof.height
    burn = f",ass={ass_name}" if ass_name else ""

    if strategy == "blur_pad":
        # Широкий кадр целиком + размытая подложка. Ничего не обрезается.
        fc = (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h},boxblur=25:5[bg2];"
            f"[fg]scale={w}:-2[fg2];"
            f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2{burn}"
        )
        return ["-filter_complex", fc], True

    if strategy == "split_cam":
        # Верх — игра, низ — вебка. Координаты вебки задаются в extra.
        top_h = int(h * 0.6) // 2 * 2
        bot_h = h - top_h
        fc = (
            f"[0:v]split=2[a][b];"
            f"[a]crop=iw:ih*0.75:0:0,scale={w}:{top_h}[top];"
            f"[b]crop=iw*0.25:ih*0.25:0:ih*0.75,scale={w}:{bot_h}[bot];"
            f"[top][bot]vstack=inputs=2{burn}"
        )
        return ["-filter_complex", fc], True

    # face_crop: центральный кроп 9:16. Головы по краям кадра срежет.
    vf = f"crop=ih*9/16:ih:(iw-ih*9/16)/2:0,scale={w}:{h}{burn}"
    return ["-vf", vf], False


def render_clip(source: Path, start: float, end: float, out: Path, *,
                strategy: str = "blur_pad", ass: Path | None = None,
                profile: RenderProfile, cfg: JobConfig,
                loudnorm: dict | None = None,
                on_progress: Callable[[float], None] | None = None) -> Path:
    duration = round(end - start, 3)
    if duration <= 0:
        raise ValueError(f"пустой интервал: {start}..{end}")

    # ВАЖНО: -ss до -i + -t. Связка -ss/-to до -i отсчитывает -to от
    # начала файла, а не от точки входа, и даёт неверную длительность.
    args = ["ffmpeg", "-y", "-loglevel", "error",
            "-ss", f"{start:.3f}", "-i", str(source), "-t", f"{duration:.3f}"]

    fargs, _ = _vfilter(strategy, profile, ass.name if ass else None)
    args += fargs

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
    tmp_out = Path(out).with_name(Path(out).stem + ".part.mp4")
    args += ["-af", af,
             "-c:v", "libx264", "-preset", profile.preset, "-crf", str(profile.crf),
             "-pix_fmt", "yuv420p", "-r", str(profile.fps),
             "-c:a", "aac", "-b:a", profile.audio_bitrate, "-ar", "48000",
             "-movflags", "+faststart", str(tmp_out)]

    # ass= резолвится относительно cwd, поэтому запускаем из папки клипа
    import os
    cwd = os.getcwd()
    try:
        if ass:
            os.chdir(ass.parent)
            args[args.index(str(source))] = str(Path(source).resolve())
            args[-1] = str(tmp_out.resolve())
        ffmpeg.run(args, total_duration=duration, on_progress=on_progress)
        tmp_out.replace(out)
    finally:
        os.chdir(cwd)
        Path(tmp_out).unlink(missing_ok=True)
    return out
