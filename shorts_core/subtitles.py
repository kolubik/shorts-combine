#!/usr/bin/env python3
"""
Генератор динамических .ass-субтитров (пословная подсветка) для 1080x1920.

Использование:
  python3 make_ass.py --video source.mp4 --start 12.5 --end 48.0 --lang ru \
      --out clip_01.ass --model medium --save-json words.json
  python3 make_ass.py --words-json words.json --start 12.5 --end 48.0 --out clip_01.ass
"""

import argparse
import json
import sys
from pathlib import Path

STYLES = {
    # name: (PrimaryColour, SecondaryColour(highlight), OutlineColour, Outline, Shadow, BorderStyle, BackColour)
    "karaoke_yellow": ("&H00FFFFFF", "&H0000FFFF", "&H00000000", 6, 3, 1, "&H80000000"),
    "clean_white":    ("&H00FFFFFF", "&H00F0F0F0", "&H00000000", 5, 2, 1, "&H80000000"),
    "minimal_box":    ("&H00FFFFFF", "&H0000FFFF", "&H00000000", 0, 0, 3, "&HA0000000"),
}


def ass_header(style: str = "karaoke_yellow", fontsize: int = 76,
               margin_l: int = 80, margin_r: int = 140, margin_v: int = 430) -> str:
    prim, sec, outl, outline, shadow, border, back = STYLES.get(style, STYLES["karaoke_yellow"])
    return f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial Black,{fontsize},{prim},{sec},{outl},{back},-1,0,0,0,100,100,0,0,{border},{outline},{shadow},2,{margin_l},{margin_r},{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def fmt_time(sec: float) -> str:
    sec = max(0.0, sec)
    cs_total = int(round(sec * 100))
    h, rem = divmod(cs_total, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def clean_text(text: str) -> str:
    return (
        text.replace("{", "(")
        .replace("}", ")")
        .replace("\\", "")
        .replace("\n", " ")
        .strip()
    )


def transcribe_words(video: str, model_size: str, lang: str | None) -> list[dict]:
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device="auto", compute_type="default")
    segments, _ = model.transcribe(
        video,
        language=None if lang == "auto" else lang,
        word_timestamps=True,
        vad_filter=True,
    )
    words = []
    for seg in segments:
        for w in (seg.words or []):
            token = clean_text(w.word)
            if token:
                words.append({"word": token, "start": float(w.start), "end": float(w.end)})
    return words


def chunk_words(words: list[dict], max_words: int = 3, max_pause: float = 0.45) -> list[list[dict]]:
    chunks: list[list[dict]] = []
    current: list[dict] = []
    for w in words:
        if current:
            gap = w["start"] - current[-1]["end"]
            if len(current) >= max_words or gap > max_pause:
                chunks.append(current)
                current = []
        current.append(w)
    if current:
        chunks.append(current)
    return chunks


def build_ass(words: list[dict], start: float, end: float, out_path: Path,
              style: str = "karaoke_yellow", max_words: int = 3,
              highlight: str = "&H0000FFFF", fontsize: int = 76,
              margin_v: int = 430) -> int:
    clipped = []
    # Whisper иногда возвращает немонотонные тайминги на стыках VAD-сегментов
    words = sorted(words, key=lambda x: (float(x["start"]), float(x["end"])))
    for w in words:
        if w["end"] <= start or w["start"] >= end:
            continue
        clipped.append({
            "word": clean_text(w["word"]).upper(),
            "start": max(0.0, w["start"] - start),
            "end": min(end - start, w["end"] - start),
        })

    lines = [ass_header(style, fontsize=fontsize, margin_v=margin_v).rstrip()]
    count = 0
    for chunk in chunk_words(clipped, max_words=max_words):
        for i, active in enumerate(chunk):
            t0 = active["start"]
            t1 = chunk[i + 1]["start"] if i + 1 < len(chunk) else active["end"]
            if t1 <= t0:
                t1 = t0 + 0.08

            rendered = []
            for j, item in enumerate(chunk):
                if j == i:
                    rendered.append(f"{{\\c{highlight}\\fscx110\\fscy110}}{item['word']}{{\\r}}")
                else:
                    rendered.append(item["word"])

            lines.append(
                f"Dialogue: 0,{fmt_time(t0)},{fmt_time(t1)},Default,,0,0,0,,{' '.join(rendered)}"
            )
            count += 1

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return count


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--video", help="Путь к исходному видео")
    p.add_argument("--words-json", help="Готовый JSON со списком {word, start, end}")
    p.add_argument("--save-json", help="Куда сохранить транскрипцию целиком")
    p.add_argument("--start", type=float, default=0.0)
    p.add_argument("--end", type=float, required=True)
    p.add_argument("--lang", default="ru")
    p.add_argument("--model", default="medium")
    p.add_argument("--style", default="karaoke_yellow", choices=sorted(STYLES))
    p.add_argument("--max-words", type=int, default=3)
    p.add_argument("--fontsize", type=int, default=76)
    p.add_argument("--margin-v", type=int, default=430)
    p.add_argument("--out", required=True)
    args = p.parse_args()

    if args.words_json:
        words = json.loads(Path(args.words_json).read_text(encoding="utf-8"))
    elif args.video:
        words = transcribe_words(args.video, args.model, args.lang)
        if args.save_json:
            Path(args.save_json).write_text(
                json.dumps(words, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    else:
        sys.exit("Укажите --video или --words-json")

    n = build_ass(
        words, args.start, args.end, Path(args.out),
        style=args.style, max_words=args.max_words,
        highlight=STYLES.get(args.style, STYLES["karaoke_yellow"])[1],
        fontsize=args.fontsize, margin_v=args.margin_v,
    )
    if n == 0:
        print(f"WARN: 0 событий в интервале {args.start}-{args.end}. Проверь таймкоды/words.json")
    print(f"OK: {args.out} ({n} событий)")


if __name__ == "__main__":
    main()
