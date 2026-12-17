"""QA-гейт: проверки как код, а не на глаз."""
from __future__ import annotations

import json
from pathlib import Path

from .. import ffmpeg
from ..config import JobConfig, RenderProfile, FINAL


def check_clip(path: Path, expected_duration: float, cfg: JobConfig,
               frames_dir: Path | None = None,
               profile: RenderProfile = FINAL) -> dict:
    # Превью рендерится однопроходным loudnorm ради скорости, поэтому там
    # громкость — предупреждение, а не провал. На финале — строго.
    strict = profile.name == "final"
    info = ffmpeg.media_info(path)
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str, severity: str = "error") -> None:
        checks.append({"check": name, "ok": bool(ok), "detail": detail,
                       "severity": severity})

    want = (profile.width, profile.height)
    got = (info["width"], info["height"])
    add("resolution", got == want,
        f"{got[0]}x{got[1]}" + ("" if got == want else f" (нужно {want[0]}x{want[1]})"))
    add("pix_fmt", info["pix_fmt"] == "yuv420p", str(info["pix_fmt"]))
    add("codecs", info["vcodec"] == "h264" and info["acodec"] == "aac",
        f"{info['vcodec']}+{info['acodec']}")
    add("fps", info["fps"] in (30.0, 60.0), str(info["fps"]))
    add("duration_vs_plan", abs(info["duration"] - expected_duration) < 0.5,
        f"{info['duration']:.2f}s, план {expected_duration:.2f}s")
    add("duration_limit", info["duration"] < 59.5, f"{info['duration']:.2f}s")

    loud = {}
    if info["has_audio"]:
        loud = ffmpeg.measure_ebur128(path)
        i = loud.get("integrated_lufs")
        tp = loud.get("true_peak_dbtp")
        sev = "error" if strict else "warn"
        add("loudness", i is not None and abs(i - cfg.loudness_target) <= 1.5,
            f"{i} LUFS (цель {cfg.loudness_target})", sev)
        add("true_peak", tp is not None and tp <= -1.0, f"{tp} dBTP", sev)
    else:
        add("has_audio", False, "аудиодорожки нет")

    frames: list[str] = []
    if frames_dir and info["duration"] > 3:
        frames_dir.mkdir(parents=True, exist_ok=True)
        for label, at in (("hook", 1.0), ("mid", info["duration"] / 2),
                          ("tail", max(0.0, info["duration"] - 2.0))):
            dst = frames_dir / f"{label}.png"
            try:
                ffmpeg.extract_frame(path, at, dst)
                frames.append(str(dst))
            except ffmpeg.FFmpegError:
                pass
    # Кадры проверяет человек или video-eyes: не обрезано ли лицо,
    # читаются ли субтитры, не лезут ли они в зону кнопок.
    add("frames_extracted", len(frames) == 3 or info["duration"] <= 3,
        f"{len(frames)} кадров для визуальной проверки")

    report = {
        "file": str(path), "info": info, "loudness": loud,
        "checks": checks, "frames": frames,
        "passed": all(c["ok"] for c in checks if c["severity"] == "error"),
        "warnings": [c["check"] for c in checks
                     if not c["ok"] and c["severity"] == "warn"],
    }
    return report


def write_report(report: dict, path: Path) -> None:
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
