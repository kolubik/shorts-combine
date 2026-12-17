"""Рендер клипа в 9:16: видео -> (3D-слой) -> впечатанные субтитры."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable

from .. import ffmpeg
from ..config import JobConfig, RenderProfile


def _cut_chain(keep: list[tuple[float, float]]) -> str:
    """Склейка оставленных отрезков (Auto-Cut). Выход — [vcut] и [acut].

    Видео и звук режутся одними границами — иначе рассинхрон. На стыках
    звука микрофейды по 10 мс: без них каждая склейка щёлкает.
    """
    parts, pairs = [], []
    for i, (s, e) in enumerate(keep):
        d = e - s
        fade = min(0.01, d / 4)
        parts.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{i}]")
        parts.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS,"
                     f"afade=t=in:d={fade:.3f},afade=t=out:st={d - fade:.3f}:d={fade:.3f}[a{i}]")
        pairs.append(f"[v{i}][a{i}]")
    parts.append(f"{''.join(pairs)}concat=n={len(keep)}:v=1:a=1[vcut][acut]")
    return ";".join(parts)


def _base_chain(strategy: str, w: int, h: int, src: str = "0:v") -> str:
    """Граф фильтров кадрирования. Выход — метка [vbase]."""
    if strategy == "blur_pad":
        # Широкий кадр целиком + размытая подложка. Ничего не обрезается.
        return (f"[{src}]split=2[bg][fg];"
                f"[bg]scale={w}:{h}:force_original_aspect_ratio=increase,"
                f"crop={w}:{h},boxblur=25:5[bg2];"
                f"[fg]scale={w}:-2[fg2];"
                f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2[vbase]")
    if strategy == "split_cam":
        top_h = int(h * 0.6) // 2 * 2
        return (f"[{src}]split=2[a][b];"
                f"[a]crop=iw:ih*0.75:0:0,scale={w}:{top_h}[top];"
                f"[b]crop=iw*0.25:ih*0.25:0:ih*0.75,scale={w}:{h - top_h}[bot];"
                f"[top][bot]vstack=inputs=2[vbase]")
    # face_crop: центральный кроп 9:16
    return f"[{src}]crop=ih*9/16:ih:(iw-ih*9/16)/2:0,scale={w}:{h}[vbase]"


def overlay_frames(overlay_dir: Path | None) -> int:
    if not overlay_dir or not overlay_dir.is_dir():
        return 0
    return len(list(overlay_dir.glob("*.png")))


def render_clip(source: Path, start: float, end: float, out: Path, *,
                strategy: str = "blur_pad", ass: Path | None = None,
                profile: RenderProfile, cfg: JobConfig,
                loudnorm: dict | None = None,
                overlay_dir: Path | None = None, overlay_fps: int = 30,
                keep: list[tuple[float, float]] | None = None,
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

    # Auto-Cut: склеиваем оставленные отрезки до кадрирования
    cut = bool(keep) and not (len(keep) == 1 and keep[0][0] <= 0.001
                              and keep[0][1] >= duration - 0.001)
    if cut:
        graph = _cut_chain(keep) + ";" + _base_chain(strategy, w, h, "vcut")
        audio_in = "acut"
        out_duration = round(sum(e - s for s, e in keep), 3)
    else:
        graph = _base_chain(strategy, w, h)
        audio_in = "0:a:0"
        out_duration = duration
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

    if loudnorm:
        af = (f"loudnorm=I={cfg.loudness_target}:TP=-1.5:LRA=11"
              f":measured_I={loudnorm['input_i']}:measured_TP={loudnorm['input_tp']}"
              f":measured_LRA={loudnorm['input_lra']}:measured_thresh={loudnorm['input_thresh']}"
              f":linear=true")
    else:
        af = f"loudnorm=I={cfg.loudness_target}:TP=-1.5:LRA=11"
    # loudnorm работает на 192 кГц и на выходе теряет последние ~0.1–0.25 с
    # звука (сдвига нет, только хвост). Явно возвращаем 48 кГц и добиваем
    # тишиной: -t ниже обрежет звук ровно по длине видео — потоки равны.
    graph += f";[{audio_in}]{af},aresample=48000,apad[aout]"
    args += ["-filter_complex", graph, "-map", f"[{last}]", "-map", "[aout]"]

    # Пишем во временный файл и атомарно переименовываем: иначе плеер
    # читает недописанный final.mp4, а прерванный рендер оставляет битый
    # файл, который выглядит как готовый.
    tmp_out = out.with_name(out.stem + ".part.mp4")
    args += ["-t", f"{out_duration:.3f}",
             "-c:v", "libx264", "-preset", profile.preset, "-crf", str(profile.crf),
             "-pix_fmt", "yuv420p", "-r", str(profile.fps),
             "-c:a", "aac", "-b:a", profile.audio_bitrate, "-ar", "48000",
             "-movflags", "+faststart", str(tmp_out)]

    cwd = os.getcwd()
    try:
        if ass:
            os.chdir(ass.parent)  # ass= резолвится относительно cwd
        ffmpeg.run(args, total_duration=out_duration, on_progress=on_progress)
        tmp_out.replace(out)
    finally:
        os.chdir(cwd)
        tmp_out.unlink(missing_ok=True)
    return out
