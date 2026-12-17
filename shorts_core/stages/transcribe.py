"""Пословная транскрипция. Самая дорогая стадия — кэшируется жёстко."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable


SAMPLE_RATE = 16000


def load_audio(media: Path):
    """Моно float32 16 кГц через ffmpeg — формат, который ждёт Whisper."""
    import subprocess
    import numpy as np

    r = subprocess.run(
        ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", str(media),
         "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
        capture_output=True)
    if r.returncode != 0:
        raise RuntimeError(f"не удалось декодировать звук: {r.stderr.decode(errors='ignore')[-400:]}")
    return np.frombuffer(r.stdout, np.int16).astype(np.float32) / 32768.0


def _load_model(WhisperModel, model_size: str, log):
    """CUDA, если есть и работает; иначе CPU.

    device="auto" выбирает CUDA при наличии NVIDIA, но без DLL cuDNN/cuBLAS
    падает уже на первом сегменте. Проверяем пробным прогоном на секунде
    тишины и при сбое откатываемся на CPU.
    """
    import numpy as np
    try:
        m = WhisperModel(model_size, device="cuda", compute_type="float16")
        list(m.transcribe(np.zeros(16000, dtype=np.float32))[0])
        log("распознавание на видеокарте (CUDA)")
        return m
    except Exception as e:
        log(f"видеокарта недоступна ({type(e).__name__}) — распознаю на процессоре")
        return WhisperModel(model_size, device="cpu", compute_type="int8")


def transcribe(media: Path, out_json: Path, *, lang: str = "ru",
               model_size: str = "medium",
               on_log: Callable[[str], None] | None = None) -> list[dict]:
    from faster_whisper import WhisperModel

    log = on_log or (lambda _: None)
    log(f"загрузка модели {model_size}")
    model = _load_model(WhisperModel, model_size, log)

    # Звук декодирует ffmpeg, а не PyAV внутри faster-whisper: у разных
    # версий av ломается API (metadata_errors и т.п.), а ffmpeg нам и так нужен.
    audio = load_audio(media)
    log(f"аудио: {len(audio) / SAMPLE_RATE:.1f}s")
    segments, info = model.transcribe(
        audio,
        language=None if lang == "auto" else lang,
        word_timestamps=True,
        vad_filter=True,
    )
    log(f"язык: {info.language} (p={info.language_probability:.2f})")

    words: list[dict] = []
    for seg in segments:
        for w in (seg.words or []):
            token = w.word.strip()
            if token:
                words.append({"word": token, "start": float(w.start), "end": float(w.end)})
        if len(words) % 200 < 5:
            log(f"слов: {len(words)}")

    words.sort(key=lambda x: (x["start"], x["end"]))
    out_json.write_text(json.dumps(words, ensure_ascii=False, indent=2), encoding="utf-8")
    log(f"готово: {len(words)} слов")
    return words
