"""Auto-Cut: вырезка пауз внутри клипа.

Паузы ищутся по пословным таймкодам Whisper, а не по громкости: в кино
под паузой часто играет музыка или шумит фон, и порог по громкости там
не находит тишины. Но пауза бывает самым сильным моментом (смех, крик,
взрыв), поэтому промежуток без слов вырезается, только если он ещё и
тихий относительно речи в этом клипе.

Все времена здесь — локальные для клипа: 0 = начало клипа в исходнике.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field


@dataclass
class CutMap:
    keep: list[tuple[float, float]]          # оставленные отрезки, локальное время
    source_duration: float                    # длительность клипа до вырезки
    removed: list[tuple[float, float]] = field(default_factory=list)
    kept_loud: int = 0                        # пауз, сохранённых из-за громкости

    @property
    def duration(self) -> float:
        return sum(e - s for s, e in self.keep)

    @property
    def removed_seconds(self) -> float:
        return self.source_duration - self.duration

    @property
    def joins(self) -> list[float]:
        """Точки склеек в новом времени — для меток ✂ на таймлайне."""
        out, acc = [], 0.0
        for s, e in self.keep[:-1]:
            acc += e - s
            out.append(round(acc, 3))
        return out

    def map_time(self, t: float) -> float | None:
        """Локальное время до вырезки -> время после. None — момент вырезан."""
        acc = 0.0
        for s, e in self.keep:
            if t < s:
                return None
            if t <= e:
                return acc + (t - s)
            acc += e - s
        return None

    def to_dict(self) -> dict:
        return {"keep": [[round(s, 3), round(e, 3)] for s, e in self.keep],
                "removed": [[round(s, 3), round(e, 3)] for s, e in self.removed],
                "duration": round(self.duration, 3),
                "source_duration": round(self.source_duration, 3),
                "removed_seconds": round(self.removed_seconds, 3),
                "joins": self.joins, "kept_loud": self.kept_loud}


def identity(duration: float) -> CutMap:
    return CutMap(keep=[(0.0, duration)], source_duration=duration)


def _loud(gap: tuple[float, float], rms: list[dict], speech_level: float,
          tolerance_db: float) -> bool:
    """В паузе громко (смех, крик, взрыв) — её не трогаем."""
    vals = [p["rms"] for p in rms if gap[0] <= p["t"] < gap[1]]
    if not vals:
        return False
    vals.sort()
    p90 = vals[min(len(vals) - 1, int(len(vals) * 0.9))]
    return p90 >= speech_level - tolerance_db


def compute(words: list[dict], clip_start: float, clip_end: float, *,
            min_gap: float = 0.35, pad: float = 0.12, tail: float = 0.35,
            rms: list[dict] | None = None, tolerance_db: float = 10.0,
            min_segment: float = 0.2) -> CutMap:
    """Карта вырезки для клипа.

    words — абсолютные таймкоды (как в words.json); rms — громкость клипа
    в локальном времени с мелким шагом (rms_series(..., start=clip_start)).
    Вырезается пауза длиннее min_gap; по краям слов остаётся pad, чтобы не
    съесть атаку и затухание звука. После последнего слова — tail: место
    для реакции, чтобы ролик не обрывался на полуслове.
    """
    dur = clip_end - clip_start
    local = sorted(
        (max(0.0, w["start"] - clip_start), min(dur, w["end"] - clip_start))
        for w in words if w["end"] > clip_start and w["start"] < clip_end)
    if not local:
        return identity(dur)

    # Уровень речи: медиана громкости на отрезках со словами
    speech_level = -20.0
    if rms:
        starts = [s for s, _ in local]
        in_speech = []
        for p in rms:
            i = bisect_right(starts, p["t"]) - 1
            if i >= 0 and local[i][0] <= p["t"] <= local[i][1]:
                in_speech.append(p["rms"])
        if in_speech:
            in_speech.sort()
            speech_level = in_speech[len(in_speech) // 2]

    # Кандидаты на вырезку: до первого слова, между словами, после последнего
    gaps: list[tuple[float, float, float, float]] = []   # (gap_s, gap_e, cut_s, cut_e)
    if local[0][0] > min_gap:
        gaps.append((0.0, local[0][0], 0.0, local[0][0] - pad))
    for (_, e1), (s2, _) in zip(local, local[1:]):
        if s2 - e1 > min_gap:
            gaps.append((e1, s2, e1 + pad, s2 - pad))
    last_end = local[-1][1]
    if dur - last_end > tail + pad:
        gaps.append((last_end, dur, last_end + tail, dur))

    removed, kept_loud = [], 0
    for gs, ge, cs, ce in gaps:
        if ce - cs <= 0.05:
            continue
        # громкость меряем по середине паузы: края — затухание самих слов
        if rms and _loud((gs + pad, ge - pad), rms, speech_level, tolerance_db):
            kept_loud += 1
            continue
        removed.append((cs, ce))

    keep, cur = [], 0.0
    for cs, ce in removed:
        if cs > cur:
            keep.append((cur, cs))
        cur = max(cur, ce)
    if cur < dur:
        keep.append((cur, dur))
    # Обрезки короче пары кадров дают мигание — приклеиваем их к соседу
    keep = [k for k in keep if k[1] - k[0] >= min_segment] or [(0.0, dur)]
    return CutMap(keep=keep, source_duration=dur, removed=removed, kept_loud=kept_loud)


def remap_words(words: list[dict], clip_start: float, clip_end: float,
                cut: CutMap) -> list[dict]:
    """Слова в новом времени клипа (0 = начало). Для субтитров .ass."""
    out = []
    for w in words:
        if w["end"] <= clip_start or w["start"] >= clip_end:
            continue
        s = cut.map_time(max(0.0, w["start"] - clip_start))
        e = cut.map_time(min(clip_end - clip_start, w["end"] - clip_start))
        if s is None and e is None:
            continue
        s = e - 0.05 if s is None else s
        e = s + 0.05 if e is None else e
        out.append({**w, "start": s, "end": max(e, s + 0.02)})
    return out


def from_dict(d: dict) -> CutMap:
    return CutMap(keep=[tuple(k) for k in d["keep"]], source_duration=d["source_duration"],
                  removed=[tuple(r) for r in d.get("removed", [])], kept_loud=d.get("kept_loud", 0))
