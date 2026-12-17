"""Регрессии: каждый тест — баг, найденный на живом прогоне."""
import json
import subprocess
from pathlib import Path

import pytest

from shorts_core.config import JobConfig, PREVIEW, FINAL
from shorts_core.stages.plan import phrase_bounds, snap_to_speech
from shorts_core.state import JobState, content_key, key_of
from shorts_core.subtitles import build_ass, fmt_time

W = lambda t, s, e: {"word": t, "start": s, "end": e}


def test_snap_lands_on_phrase_start_not_mid_sentence():
    # Было: клип начинался с "wrong." — хвоста прошлой фразы
    # "goes" — середина предложения: перед ним слово без паузы,
    # а начало этого предложения (26.5) дальше допуска
    words = [W("This", 26.5, 26.8), W("everything", 26.85, 29.95),
             W("goes", 30.0, 30.3), W("wrong.", 30.35, 30.7),
             W("That", 31.6, 31.8), W("is", 31.85, 32.0), W("insane.", 32.05, 32.5)]
    cfg = JobConfig(source="x", snap_tolerance=1.5)
    t = snap_to_speech(30.4, words, cfg, edge="start")
    assert t == pytest.approx(31.6 - 0.15)


def test_phrase_bounds_split_on_pause_and_punctuation():
    words = [W("a", 0, .2), W("b.", .25, .4), W("c", .45, .6), W("d", 1.5, 1.7)]
    starts, ends = phrase_bounds(words)
    assert starts == [0, .45, 1.5]      # после точки и после паузы
    assert ends == [.4, .6, 1.7]


def test_cache_key_depends_on_content_not_length(tmp_path):
    # Было: ключ плана = len(...), новые сигналы с тем же числом записей
    # не инвалидировали план
    f = tmp_path / "signals.json"
    f.write_text(json.dumps({"rms": [{"t": 0, "rms": -30}]}))
    k1 = key_of("plan", content_key(f))
    f.write_text(json.dumps({"rms": [{"t": 0, "rms": -10}]}))
    assert key_of("plan", content_key(f)) != k1


def test_state_is_fresh_requires_outputs(tmp_path):
    st = JobState(tmp_path)
    out = tmp_path / "x.json"; out.write_text("1")
    st.mark("plan", "k", [out])
    assert st.is_fresh("plan", "k")
    assert not st.is_fresh("plan", "other")
    out.unlink()
    assert not st.is_fresh("plan", "k")    # артефакт удалён — пересчитать


def test_fmt_time_no_rounding_overflow():
    assert fmt_time(59.999) == "0:01:00.00"
    assert fmt_time(3661.5) == "1:01:01.50"


def test_ass_sorted_and_clipped(tmp_path):
    # Было: немонотонные тайминги Whisper ломали длительности реплик
    words = [W("b", 11.0, 11.3), W("a", 10.5, 10.8), W("out", 30, 31)]
    n = build_ass(words, 10.0, 20.0, tmp_path / "c.ass")
    text = (tmp_path / "c.ass").read_text(encoding="utf-8-sig")
    assert n == 2 and "OUT" not in text
    assert text.index("{\\c&H0000FFFF\\fscx110\\fscy110}A{\\r}") < text.index("{\\c&H0000FFFF\\fscx110\\fscy110}B{\\r}")


@pytest.fixture(scope="module")
def tone(tmp_path_factory):
    """10 с: тихий тон и громкий всплеск на 6-й секунде."""
    d = tmp_path_factory.mktemp("media")
    out = d / "tone.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=10",
                    "-f", "lavfi", "-i", "sine=frequency=300:duration=10",
                    "-filter_complex",
                    "[1:a]volume='if(between(t,6,7),1.0,0.05)':eval=frame[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)], check=True)
    return out


def test_rms_is_windowed_and_finds_peak(tone):
    # Было: 0 окон (re.match против префикса) и накопительное среднее
    # (reset в кадрах, а не в сэмплах)
    from shorts_core.stages.signals import rms_series
    r = rms_series(tone)
    assert 9 <= len(r) <= 11
    assert int(max(r, key=lambda x: x["rms"])["t"]) == 6


def test_render_duration_exact_and_atomic(tone, tmp_path):
    # Было: -ss/-to до -i давал неверную длительность; ffmpeg писал прямо
    # в итоговый файл, который плеер читал недописанным
    from shorts_core import ffmpeg
    from shorts_core.stages.render import render_clip
    out = tmp_path / "preview.mp4"
    render_clip(tone, 2.0, 7.5, out, strategy="blur_pad", ass=None,
                profile=PREVIEW, cfg=JobConfig(source="x"))
    info = ffmpeg.media_info(out)
    assert abs(info["duration"] - 5.5) < 0.1
    assert (info["width"], info["height"]) == (PREVIEW.width, PREVIEW.height)
    assert not list(tmp_path.glob("*.part.mp4"))


def test_qa_profile_aware(tone, tmp_path):
    # Было: QA требовал 1080x1920 даже от превью 540x960
    from shorts_core.stages.render import render_clip
    from shorts_core.stages.qa import check_clip
    out = tmp_path / "p.mp4"
    cfg = JobConfig(source="x")
    render_clip(tone, 0, 6, out, strategy="face_crop", profile=PREVIEW, cfg=cfg)
    rep = check_clip(out, 6.0, cfg, profile=PREVIEW)
    res = next(c for c in rep["checks"] if c["check"] == "resolution")
    assert res["ok"]
    loud = next(c for c in rep["checks"] if c["check"] == "loudness")
    assert loud["severity"] == "warn"


def test_overlay_layer_composited_under_subtitles(tone, tmp_path):
    """3D-слой (PNG с альфой) накладывается на видео; прозрачные места
    не затирают картинку, непрозрачные — видны в кадре."""
    from shorts_core import ffmpeg
    from shorts_core.stages.render import render_clip
    ov = tmp_path / "overlay"; ov.mkdir()
    # 30 кадров: прозрачный фон, красный квадрат в центре
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi",
                    "-i", "color=c=red@1.0:s=200x200:d=1,format=rgba",
                    "-f", "lavfi", "-i", "color=c=black@0.0:s=540x960:d=1,format=rgba",
                    "-filter_complex", "[1][0]overlay=170:380,format=rgba",
                    "-frames:v", "30", str(ov / "%05d.png")], check=True)
    out = tmp_path / "o.mp4"
    render_clip(tone, 0, 3, out, strategy="face_crop", profile=PREVIEW,
                cfg=JobConfig(source="x"), overlay_dir=ov)
    frame = tmp_path / "f.png"
    ffmpeg.extract_frame(out, 0.5, frame)
    px = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(frame), "-vf",
                         "crop=1:1:270:480,format=rgb24", "-f", "rawvideo", "-"],
                        capture_output=True).stdout
    corner = subprocess.run(["ffmpeg", "-loglevel", "error", "-i", str(frame), "-vf",
                             "crop=1:1:20:20,format=rgb24", "-f", "rawvideo", "-"],
                            capture_output=True).stdout
    assert px[0] > 200 and px[1] < 60 and px[2] < 60      # центр — красный квадрат
    assert not (corner[0] > 200 and corner[1] < 60)        # угол — исходное видео
    assert abs(ffmpeg.media_info(out)["duration"] - 3.0) < 0.1  # слой короче — видео не обрезано


def test_audio_not_shorter_than_video(tone, tmp_path):
    """Было: loudnorm терял последние ~0.1–0.25 с звука, поток звука короче видео."""
    from shorts_core import ffmpeg
    from shorts_core.stages.render import render_clip
    out = tmp_path / "a.mp4"
    render_clip(tone, 1.0, 4.2, out, strategy="face_crop", profile=PREVIEW, cfg=JobConfig(source="x"))
    st = {s["codec_type"]: float(s["duration"]) for s in ffmpeg.probe(out)["streams"]}
    assert st["audio"] == pytest.approx(3.2, abs=0.04)
    assert st["video"] == pytest.approx(3.2, abs=0.04)
