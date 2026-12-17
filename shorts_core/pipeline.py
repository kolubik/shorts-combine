"""Оркестратор: стадии поверх JobState, с резюмированием."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from . import ffmpeg
from .config import JobConfig, PROFILES
from .state import JobState, content_key, file_fingerprint, key_of
from .stages import autocut as autocut_stage
from .stages import plan as plan_stage
from .stages import qa as qa_stage
from .stages import signals as signals_stage
from .stages import transcribe as transcribe_stage
from .subtitles import build_ass, STYLES

Logger = Callable[[str], None]


class Pipeline:
    def __init__(self, root: Path, cfg: JobConfig, log: Logger | None = None):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.cfg = cfg
        self.state = JobState(self.root)
        self.log = log or (lambda m: print(f"  {m}", flush=True))
        cfg.save(self.root / "config.json")

    # ---------- стадии ----------

    def ingest(self) -> Path:
        dst = self.root / "source.mp4"
        src = self.cfg.source
        key = key_of("ingest", src)

        if self.state.is_fresh("ingest", key):
            self.log("ingest: из кэша")
            return dst

        if src.startswith(("http://", "https://")):
            if not shutil.which("yt-dlp"):
                raise RuntimeError("yt-dlp не установлен: pip install -U yt-dlp")
            self.log(f"скачиваю {src}")
            r = subprocess.run(
                ["yt-dlp", "-f",
                 "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/best[height<=1080]",
                 "-o", str(dst), src], capture_output=True, text=True)
            if r.returncode != 0:
                raise RuntimeError(f"yt-dlp failed: {r.stderr.strip()[-800:]}")
        else:
            p = Path(src).expanduser().resolve()
            if not p.exists():
                raise FileNotFoundError(f"нет такого файла: {p}")
            if p != dst:
                # Симлинк вместо копии: исходники бывают по 20 ГБ
                if dst.exists() or dst.is_symlink():
                    dst.unlink()
                # Симлинк -> жёсткая ссылка -> копия. На Windows симлинк
                # без режима разработчика запрещён, а копировать 20 ГБ
                # фильма нельзя; hardlink на NTFS работает без прав админа.
                import os
                try:
                    dst.symlink_to(p)
                except OSError:
                    try:
                        os.link(p, dst)
                    except OSError:
                        self.log("ссылка невозможна (другой диск?) — копирую исходник")
                        shutil.copy2(p, dst)

        info = ffmpeg.media_info(dst)
        if not info["has_audio"]:
            raise RuntimeError("в исходнике нет аудиодорожки — анализ речи невозможен")
        (self.root / "source_info.json").write_text(
            json.dumps(info, ensure_ascii=False, indent=2), encoding="utf-8")
        self.state.mark("ingest", key, [dst, self.root / "source_info.json"], info)
        self.log(f"исходник: {info['width']}x{info['height']} "
                 f"{info['fps']}fps {info['duration']:.1f}s")
        return dst

    def transcribe(self, media: Path) -> list[dict]:
        out = self.root / "words.json"
        key = key_of("transcribe", file_fingerprint(media),
                     self.cfg.whisper_model, self.cfg.lang)
        if self.state.is_fresh("transcribe", key):
            self.log("транскрипт: из кэша")
            return json.loads(out.read_text(encoding="utf-8"))

        words = transcribe_stage.transcribe(
            media, out, lang=self.cfg.lang,
            model_size=self.cfg.whisper_model, on_log=self.log)
        self.state.mark("transcribe", key, [out], {"words": len(words)})
        return words

    def signals(self, media: Path, words: list[dict]) -> dict:
        out = self.root / "signals.json"
        key = key_of("signals", file_fingerprint(media),
                     content_key(self.root / "words.json"))
        if self.state.is_fresh("signals", key):
            self.log("сигналы: из кэша")
            return json.loads(out.read_text(encoding="utf-8"))

        duration = ffmpeg.media_info(media)["duration"]
        self.log("считаю громкость и склейки")
        data = signals_stage.collect(media, words, duration, out)
        self.state.mark("signals", key, [out],
                        {"peaks": len(data["rms"]), "cuts": len(data["cuts"])})
        self.log(f"сигналы: {len(data['rms'])} окон громкости, {len(data['cuts'])} склеек")
        return data

    def plan(self, signals: dict, words: list[dict]) -> list[plan_stage.Clip]:
        out = self.root / "clips_plan.json"
        key = key_of("plan", self.cfg.plan_key(),
                     content_key(self.root / "words.json"),
                     content_key(self.root / "signals.json"))
        if self.state.is_fresh("plan", key):
            self.log("план: из кэша")
            return plan_stage.load_plan(out)

        clips = plan_stage.build_plan(signals, words, self.cfg, out)
        self.state.mark("plan", key, [out], {"clips": len(clips)})
        for c in clips:
            self.log(f"клип {c.id}: {c.start_sec:.1f}-{c.end_sec:.1f}s "
                     f"({c.duration:.1f}s) score={c.score_vvsa} — {c.rationale}")
        return clips

    def cut_map(self, clip: plan_stage.Clip, words: list[dict]) -> "autocut_stage.CutMap":
        """Карта Auto-Cut клипа; без Auto-Cut — тождественная. Пишется в cuts.json."""
        d = self.root / "clips" / clip.id
        d.mkdir(parents=True, exist_ok=True)
        if self.cfg.autocut:
            from .stages.signals import rms_series
            rms = rms_series(self.root / "source.mp4", window=0.05,
                             start=clip.start_sec, duration=clip.duration)
            cut = autocut_stage.compute(words, clip.start_sec, clip.end_sec,
                                        min_gap=self.cfg.autocut_gap, rms=rms)
        else:
            cut = autocut_stage.identity(clip.duration)
        (d / "cuts.json").write_text(json.dumps(cut.to_dict()), encoding="utf-8")
        return cut

    def subtitles(self, clip: plan_stage.Clip, words: list[dict],
                  cut: "autocut_stage.CutMap | None" = None) -> Path:
        d = self.root / "clips" / clip.id
        d.mkdir(parents=True, exist_ok=True)
        out = d / "clip.ass"
        start, end = clip.start_sec, clip.end_sec
        if cut is not None and cut.removed:
            # слова в новом времени клипа: субтитры идут ровно по склеенному видео
            words = autocut_stage.remap_words(words, clip.start_sec, clip.end_sec, cut)
            start, end = 0.0, cut.duration
        n = build_ass(
            words, start, end, out,
            style=self.cfg.sub_style, max_words=self.cfg.max_words_per_line,
            highlight=STYLES[self.cfg.sub_style][1])
        if n == 0:
            self.log(f"клип {clip.id}: ВНИМАНИЕ — 0 субтитров в интервале")
        return out

    def render(self, source: Path, clip: plan_stage.Clip, words: list[dict],
               profile_name: str = "final",
               on_progress: Callable[[float], None] | None = None,
               overlay_dir: Path | None = None, captions: bool = True) -> Path:
        from .stages.render import render_clip

        prof = PROFILES[profile_name]
        d = self.root / "clips" / clip.id
        out = d / f"{profile_name}.mp4"
        cut = self.cut_map(clip, words)
        if cut.removed:
            self.log(f"клип {clip.id}: Auto-Cut — вырезано {cut.removed_seconds:.1f}с пауз "
                     f"({len(cut.removed)} шт.), сохранено громких пауз: {cut.kept_loud}")
        ass = self.subtitles(clip, words, cut) if captions else None

        loud = None
        if profile_name == "final":
            self.log(f"клип {clip.id}: замер громкости (1-й проход)")
            tmp = d / "audio_probe.m4a"
            ffmpeg.run(["ffmpeg", "-y", "-loglevel", "error",
                        "-ss", f"{clip.start_sec:.3f}", "-i", str(source),
                        "-t", f"{clip.duration:.3f}", "-vn", "-c:a", "aac", str(tmp)])
            try:
                loud = ffmpeg.measure_loudness(tmp)
            except ffmpeg.FFmpegError as e:
                self.log(f"клип {clip.id}: two-pass loudnorm недоступен ({e})")
            finally:
                tmp.unlink(missing_ok=True)

        self.log(f"клип {clip.id}: рендер {profile_name} ({clip.duration:.1f}s)")
        render_clip(source, clip.start_sec, clip.end_sec, out,
                    strategy=clip.reframe_strategy, ass=ass,
                    profile=prof, cfg=self.cfg, loudnorm=loud,
                    overlay_dir=overlay_dir, keep=cut.keep, on_progress=on_progress)
        return out

    def qa(self, clip: plan_stage.Clip, rendered: Path, profile: str = "final") -> dict:
        d = rendered.parent
        expected = clip.duration
        cuts = d / "cuts.json"
        if cuts.exists():
            expected = json.loads(cuts.read_text(encoding="utf-8"))["duration"]
        report = qa_stage.check_clip(rendered, expected, self.cfg, d / "frames",
                                     profile=PROFILES[profile])
        qa_stage.write_report(report, d / "qa.json")
        status = "PASS" if report["passed"] else "FAIL"
        self.log(f"клип {clip.id}: QA {status}")
        for c in report["checks"]:
            if not c["ok"]:
                mark = "✗" if c["severity"] == "error" else "⚠"
                self.log(f"    {mark} {c['check']}: {c['detail']}")
        return report

    # ---------- полный прогон ----------

    def run(self, profile: str = "final", render_clips: bool = True) -> dict:
        ffmpeg.require_tools()
        if not ffmpeg.has_filter("ass"):
            raise RuntimeError("FFmpeg собран без libass — субтитры не впечатать")

        source = self.ingest()
        words = self.transcribe(source)
        signals = self.signals(source, words)
        clips = self.plan(signals, words)

        results = []
        if render_clips:
            for clip in clips:
                out = self.render(source, clip, words, profile)
                results.append({"clip": clip.id, "file": str(out),
                                "qa": self.qa(clip, out, profile)})
        return {"root": str(self.root), "clips": len(clips), "results": results}
