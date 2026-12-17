"""Конфигурация джоба и профили рендера."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Literal
import json

Mode = Literal["movie", "stream", "podcast"]
Reframe = Literal["face_crop", "blur_pad", "split_cam"]
SubStyle = Literal["karaoke_yellow", "clean_white", "minimal_box"]


@dataclass
class RenderProfile:
    """Профиль кодирования. preview — дешёвый, для ревью; final — на выдачу."""
    name: str
    width: int
    height: int
    crf: int
    preset: str
    fps: int
    audio_bitrate: str = "192k"

    @property
    def scale(self) -> str:
        return f"{self.width}:{self.height}"


PREVIEW = RenderProfile("preview", 540, 960, 28, "ultrafast", 30, "96k")
FINAL = RenderProfile("final", 1080, 1920, 18, "medium", 30, "192k")
PROFILES = {"preview": PREVIEW, "final": FINAL}


@dataclass
class JobConfig:
    source: str
    mode: Mode = "stream"
    lang: str = "ru"
    target_count: int = 3
    min_duration: float = 22.0
    max_duration: float = 55.0
    reframe: Reframe = "blur_pad"
    sub_style: SubStyle = "karaoke_yellow"
    max_words_per_line: int = 3
    whisper_model: str = "medium"
    loudness_target: float = -14.0
    #  Границы клипа подтягиваются к паузам в речи с этим допуском
    snap_tolerance: float = 1.5
    # Auto-Cut: вырезать тихие паузы длиннее autocut_gap секунд
    autocut: bool = False
    autocut_gap: float = 0.35
    extra: dict = field(default_factory=dict)

    # Влияют только на рендер — не должны сбрасывать кэш отбора моментов
    RENDER_ONLY = ("sub_style", "autocut", "autocut_gap", "max_words_per_line", "loudness_target")

    def to_dict(self) -> dict:
        return asdict(self)

    def plan_key(self) -> dict:
        return {k: v for k, v in asdict(self).items() if k not in self.RENDER_ONLY}

    @classmethod
    def from_dict(cls, d: dict) -> "JobConfig":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)

    def save(self, path: Path) -> None:
        path.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "JobConfig":
        return cls.from_dict(json.loads(path.read_text(encoding="utf-8")))
