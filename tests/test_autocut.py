"""Auto-Cut: что вырезается, что остаётся, и что после склейки всё в синхроне."""
import subprocess

import pytest

from shorts_core.config import JobConfig, PREVIEW
from shorts_core.stages.autocut import compute, identity, remap_words

W = lambda t, s, e: {"word": t, "start": s, "end": e}


def test_quiet_gap_removed_with_padding():
    words = [W("a", 10.0, 10.5), W("b", 12.0, 12.5)]           # пауза 1.5 с
    cut = compute(words, 10.0, 13.0, min_gap=0.35, pad=0.12, tail=0.35)
    assert cut.removed[0] == (pytest.approx(0.62), pytest.approx(1.88))
    # хвост 0.5 с после последнего слова длиннее tail+pad — срезан до реакции
    assert cut.removed[1] == (pytest.approx(2.85), pytest.approx(3.0))
    assert cut.duration == pytest.approx(3.0 - 1.26 - 0.15)
    assert cut.joins == [pytest.approx(0.62)]   # срезанный хвост — не склейка


def test_short_gap_kept():
    words = [W("a", 0.0, 0.5), W("b", 0.7, 1.0)]               # 0.2 с — естественная речь
    assert compute(words, 0.0, 1.2).removed == []


def test_loud_gap_kept():
    # пауза в словах, но громко (смех/крик) — оставить
    words = [W("a", 0.0, 1.0), W("b", 3.0, 4.0)]
    rms = [{"t": i * 0.05, "rms": -18.0} for i in range(80)]    # ровно громко везде
    cut = compute(words, 0.0, 4.0, rms=rms)
    assert cut.removed == [] and cut.kept_loud == 1


def test_quiet_gap_vs_loud_speech_removed():
    words = [W("a", 0.0, 1.0), W("b", 3.0, 4.0)]
    rms = [{"t": i * 0.05, "rms": (-18.0 if (i * 0.05 < 1 or i * 0.05 >= 3) else -55.0)} for i in range(80)]
    cut = compute(words, 0.0, 4.0, rms=rms)
    assert len(cut.removed) == 1 and cut.kept_loud == 0


def test_leading_silence_trimmed_and_tail_left_for_reaction():
    # хук: речь с первой секунды; после последнего слова остаётся «хвост»
    words = [W("a", 2.0, 2.5)]
    cut = compute(words, 0.0, 5.0, pad=0.12, tail=0.35)
    assert cut.keep[0][0] == pytest.approx(1.88)
    assert cut.keep[-1][1] == pytest.approx(2.85)


def test_no_words_no_cut():
    assert compute([], 0, 10).keep == [(0.0, 10)]


def test_map_time_and_remap_words():
    words = [W("a", 10.0, 10.5), W("b", 12.0, 12.5)]
    cut = compute(words, 10.0, 13.0, min_gap=0.35, pad=0.12, tail=0.35)
    assert cut.map_time(1.0) is None                              # вырезано
    assert cut.map_time(2.0) == pytest.approx(0.62 + 0.12)
    rw = remap_words(words, 10.0, 13.0, cut)
    assert rw[1]["start"] == pytest.approx(0.74)                   # «b» сразу после склейки
    assert rw[0]["start"] == pytest.approx(0.0)


def test_identity():
    c = identity(7.5)
    assert c.duration == 7.5 and c.joins == [] and c.removed_seconds == 0


@pytest.fixture(scope="module")
def beeps(tmp_path_factory):
    """6 с: тон 0–1 с и 4–5 с, тишина между (как «слово — пауза — слово»)."""
    d = tmp_path_factory.mktemp("ac")
    out = d / "beeps.mp4"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error",
                    "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=6",
                    "-f", "lavfi", "-i", "sine=frequency=500:duration=6",
                    "-filter_complex", "[1:a]volume='if(lt(t,1)+between(t,4,5),1,0)':eval=frame[a]",
                    "-map", "0:v", "-map", "[a]", "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)], check=True)
    return out


def test_render_cut_keeps_av_in_sync(beeps, tmp_path):
    from shorts_core import ffmpeg
    from shorts_core.stages.render import render_clip
    keep = [(0.0, 1.1), (3.9, 6.0)]
    out = tmp_path / "cut.mp4"
    render_clip(beeps, 0.0, 6.0, out, strategy="face_crop", profile=PREVIEW,
                cfg=JobConfig(source="x"), keep=keep)
    data = ffmpeg.probe(out)
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    a = next(s for s in data["streams"] if s["codec_type"] == "audio")
    assert float(data["format"]["duration"]) == pytest.approx(3.2, abs=0.1)
    assert float(v["duration"]) == pytest.approx(3.2, abs=0.04)
    assert float(a["duration"]) == pytest.approx(3.2, abs=0.04)   # звук не короче видео


def test_render_cut_removes_the_silence(beeps, tmp_path):
    # после склейки тон должен звучать почти непрерывно — тишина вырезана
    from shorts_core.stages.render import render_clip
    from shorts_core.stages.signals import rms_series
    out = tmp_path / "cut2.mp4"
    render_clip(beeps, 0.0, 6.0, out, strategy="face_crop", profile=PREVIEW,
                cfg=JobConfig(source="x"), keep=[(0.0, 1.0), (4.0, 5.0)])
    r = rms_series(out, window=0.25)
    quiet = [p for p in r if p["rms"] < -40]
    assert len(quiet) <= 1, r


def test_silence_is_measured_not_skipped(beeps):
    """Было: окна с -inf (абсолютная тишина) выбрасывались, и тихая пауза
    выглядела громкой по краям — Auto-Cut её не вырезал."""
    from shorts_core.stages.signals import rms_series
    r = rms_series(beeps, window=0.05)
    assert len(r) >= 115                                   # 6 с / 0.05 — без дыр
    silent = [p for p in r if 1.2 < p["t"] < 3.8]
    assert silent and max(p["rms"] for p in silent) < -60


def test_quiet_pause_in_real_audio_is_cut(beeps):
    from shorts_core.stages.signals import rms_series
    words = [W("a", 0.1, 0.9), W("b", 4.1, 4.9)]
    cut = compute(words, 0.0, 6.0, rms=rms_series(beeps, window=0.05))
    assert cut.kept_loud == 0 and len(cut.removed) >= 1
