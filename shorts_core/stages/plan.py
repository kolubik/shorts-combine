"""Отбор моментов: сигналы -> окна-кандидаты -> clips_plan.json.

Скоринг детерминированный. LLM, если он есть, только переранжирует
верхушку и пишет hook_line — но план валиден и без него.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, asdict
from pathlib import Path

from ..config import JobConfig


@dataclass
class Clip:
    id: str
    start_sec: float
    end_sec: float
    hook_line: str
    reframe_strategy: str
    score_vvsa: float
    rationale: str

    @property
    def duration(self) -> float:
        return self.end_sec - self.start_sec


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    return s[min(len(s) - 1, int(len(s) * q))]


def find_peaks(rms: list[dict], q: float = 0.88) -> list[float]:
    """Моменты, где громкость выбивается за верхний процентиль."""
    vals = [p["rms"] for p in rms]
    if not vals:
        return []
    thr = _percentile(vals, q)
    peaks, last = [], -99.0
    for p in rms:
        if p["rms"] >= thr and p["t"] - last > 3.0:
            peaks.append(p["t"])
            last = p["t"]
    return peaks


def phrase_bounds(words: list[dict], min_gap: float = 0.3) -> tuple[list[float], list[float]]:
    """Начала и концы фраз: слово, перед которым пауза >= min_gap, начинает
    фразу; знак конца предложения тоже её закрывает."""
    starts, ends = [], []
    for i, w in enumerate(words):
        prev = words[i - 1] if i else None
        gap = w["start"] - prev["end"] if prev else 99.0
        ended = prev is not None and prev["word"].rstrip().endswith((".", "!", "?", "…"))
        if gap >= min_gap or ended:
            starts.append(w["start"])
            if prev is not None:
                ends.append(prev["end"])
    if words:
        ends.append(words[-1]["end"])
    return starts, ends


def snap_to_speech(t: float, words: list[dict], cfg: JobConfig, *, edge: str) -> float:
    """Подтянуть границу к началу/концу ФРАЗЫ, а не просто слова.

    Обрыв на полуслове — главная причина, по которой нарезка выглядит
    дёшево. Сначала ищем границу фразы в пределах snap_tolerance, при
    неудаче расширяем окно вдвое, и только потом — ближайшее слово.
    """
    starts, ends = phrase_bounds(words)
    pool = starts if edge == "start" else ends
    pad = -0.15 if edge == "start" else 0.15
    for tol in (cfg.snap_tolerance, cfg.snap_tolerance * 2):
        cands = [x for x in pool if abs(x - t) <= tol]
        if cands:
            return min(cands, key=lambda x: abs(x - t)) + pad
    key = "start" if edge == "start" else "end"
    cands = [w[key] for w in words if abs(w[key] - t) <= cfg.snap_tolerance]
    return (min(cands, key=lambda x: abs(x - t)) + pad) if cands else t


def _hook_line(words: list[dict], start: float, limit: int = 12) -> str:
    toks = [w["word"] for w in words if start <= w["start"] < start + 6.0][:limit]
    return " ".join(toks).strip() or "(без речи в первых секундах)"


def _score(window: tuple[float, float], signals: dict, words: list[dict]) -> tuple[float, str]:
    start, end = window
    reasons = []
    score = 5.0

    # Речь в первых 2.5 с — главный фактор удержания
    opening = [w for w in words if start <= w["start"] < start + 2.5]
    if len(opening) >= 3:
        score += 2.0
        reasons.append("речь с первой секунды")
    elif not opening:
        score -= 2.5
        reasons.append("тихий старт — зритель смахнёт")

    # Плотность склеек = динамика картинки
    cuts_in = [c for c in signals.get("cuts", []) if start <= c <= end]
    if len(cuts_in) >= 3:
        score += 1.0
        reasons.append(f"{len(cuts_in)} склеек")

    # Эмоциональные конструкции
    emotive = sum(1 for w in words if start <= w["start"] <= end
                  and w["word"].rstrip().endswith(("?", "!")))
    if emotive:
        score += min(1.5, emotive * 0.5)
        reasons.append(f"{emotive} эмоц. реплик")

    # Громкостный пик внутри окна
    peaks = [p for p in signals.get("rms", []) if start <= p["t"] <= end]
    if peaks:
        vals = [p["rms"] for p in peaks]
        if max(vals) - (sum(vals) / len(vals)) > 6:
            score += 1.0
            reasons.append("всплеск громкости")

    return max(1.0, min(10.0, score)), "; ".join(reasons) or "нейтральное окно"


def build_plan(signals: dict, words: list[dict], cfg: JobConfig, out_json: Path) -> list[Clip]:
    duration = signals.get("duration", 0.0)
    target = (cfg.min_duration + cfg.max_duration) / 2

    # Viral Hook выключен — равномерная сетка вместо пиков звука
    hook = cfg.extra.get("viral_hook", True)
    anchors = find_peaks(signals.get("rms", [])) if hook else []
    if not anchors:
        # Нет звуковых пиков (немое видео / ровный подкаст) — равномерная сетка
        step = max(target, 30.0)
        anchors = [t for t in _frange(step, max(step, duration - target), step)]

    candidates: list[tuple[float, float]] = []
    for a in anchors:
        start = max(0.0, a - 4.0)          # пик как затравка, чуть раньше него
        end = min(duration, start + target)
        if end - start < cfg.min_duration:
            continue
        start = snap_to_speech(start, words, cfg, edge="start")
        end = snap_to_speech(end, words, cfg, edge="end")
        start = max(0.0, start)
        end = min(duration, end)
        dur = end - start
        if not (cfg.min_duration <= dur <= cfg.max_duration):
            end = min(duration, start + min(cfg.max_duration, max(cfg.min_duration, dur)))
        if end - start >= cfg.min_duration:
            candidates.append((round(start, 2), round(end, 2)))

    # Снять перекрытия: соседние окна дали бы два почти одинаковых шортса
    candidates.sort()
    deduped: list[tuple[float, float]] = []
    for s, e in candidates:
        if deduped and s < deduped[-1][1] - 2.0:
            continue
        deduped.append((s, e))

    scored = [(c, *_score(c, signals, words)) for c in deduped]
    scored.sort(key=lambda x: -x[1])

    clips: list[Clip] = []
    for i, ((s, e), sc, why) in enumerate(scored[: cfg.target_count], start=1):
        clips.append(Clip(
            id=f"{i:02d}", start_sec=s, end_sec=e,
            hook_line=_hook_line(words, s),
            reframe_strategy=cfg.reframe,
            score_vvsa=round(sc, 1), rationale=why,
        ))

    out_json.write_text(
        json.dumps([asdict(c) for c in clips], ensure_ascii=False, indent=2), encoding="utf-8")
    return clips


def load_plan(path: Path) -> list[Clip]:
    return [Clip(**d) for d in json.loads(path.read_text(encoding="utf-8"))]


def _frange(start: float, stop: float, step: float):
    t = start
    while t < stop:
        yield t
        t += step
