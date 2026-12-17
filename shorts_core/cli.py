"""CLI: shorts run / plan / render / status."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .config import JobConfig
from .pipeline import Pipeline
from .state import JobState


def _cfg_from_args(a) -> JobConfig:
    return JobConfig(
        source=a.source, mode=a.mode, lang=a.lang, target_count=a.count,
        min_duration=a.min_dur, max_duration=a.max_dur,
        reframe=a.reframe, sub_style=a.style, whisper_model=a.model,
    )


def _add_common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--source", required=True, help="файл или URL")
    p.add_argument("--work", default="work", help="корень рабочих папок")
    p.add_argument("--job", default=None, help="job_id (по умолчанию из имени источника)")
    p.add_argument("--mode", default="stream", choices=["movie", "stream", "podcast"])
    p.add_argument("--lang", default="ru")
    p.add_argument("--count", type=int, default=3)
    p.add_argument("--min-dur", type=float, default=22.0, dest="min_dur")
    p.add_argument("--max-dur", type=float, default=55.0, dest="max_dur")
    p.add_argument("--reframe", default="blur_pad",
                   choices=["face_crop", "blur_pad", "split_cam"])
    p.add_argument("--style", default="karaoke_yellow",
                   choices=["karaoke_yellow", "clean_white", "minimal_box"])
    p.add_argument("--model", default="medium", help="модель whisper")


def _job_root(a) -> Path:
    job = a.job or Path(a.source).stem[:40] or "job"
    return Path(a.work) / job


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="shorts", description="Комбайн нарезки шортсов")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run", help="весь пайплайн до готовых файлов")
    _add_common(p_run)
    p_run.add_argument("--profile", default="final", choices=["preview", "final"])

    p_plan = sub.add_parser("plan", help="только анализ и план, без рендера")
    _add_common(p_plan)

    p_render = sub.add_parser("render", help="рендер по готовому clips_plan.json")
    _add_common(p_render)
    p_render.add_argument("--profile", default="final", choices=["preview", "final"])
    p_render.add_argument("--clip", default=None, help="id клипа; по умолчанию все")

    p_status = sub.add_parser("status", help="состояние джоба")
    p_status.add_argument("--work", default="work")
    p_status.add_argument("--job", required=True)

    a = ap.parse_args(argv)

    if a.cmd == "status":
        st = JobState(Path(a.work) / a.job)
        for stage, status in st.summary():
            print(f"{stage:12} {status}")
        return 0

    root = _job_root(a)
    pipe = Pipeline(root, _cfg_from_args(a))

    try:
        if a.cmd == "plan":
            res = pipe.run(render_clips=False)
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif a.cmd == "run":
            res = pipe.run(profile=a.profile)
            failed = [r["clip"] for r in res["results"] if not r["qa"]["passed"]]
            print(f"\nГотово: {len(res['results'])} клипов в {root}")
            for r in res["results"]:
                mark = "OK " if r["qa"]["passed"] else "QA!"
                print(f"  [{mark}] {r['file']}")
            if failed:
                print(f"\nQA не прошли: {', '.join(failed)} — см. clips/<id>/qa.json")
                return 2
        elif a.cmd == "render":
            from .stages.plan import load_plan
            source = pipe.ingest()
            words = json.loads((root / "words.json").read_text(encoding="utf-8"))
            clips = load_plan(root / "clips_plan.json")
            if a.clip:
                clips = [c for c in clips if c.id == a.clip]
            for c in clips:
                out = pipe.render(source, c, words, a.profile)
                pipe.qa(c, out, a.profile)
                print(out)
    except Exception as e:
        print(f"\nОШИБКА: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
