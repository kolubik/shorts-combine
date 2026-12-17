"""Локальный API для интерфейса. Работает только на 127.0.0.1."""
from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from shorts_core.config import JobConfig
from shorts_core.pipeline import Pipeline
from shorts_core.stages.plan import Clip, load_plan

UI = Path(__file__).parent / "ui" / "index.html"


class Job:
    def __init__(self, root: Path, cfg: JobConfig):
        self.id = root.name
        self.root = root
        self.cfg = cfg
        self.logs: list[str] = []
        self.status = "idle"          # idle | running | done | error
        self.stage = ""
        self.progress = 0.0
        self.error = ""
        self.lock = threading.Lock()  # один тяжёлый процесс на джоб
        self.pipe = Pipeline(root, cfg, log=self.log)

    def log(self, msg: str) -> None:
        self.logs.append(f"{time.strftime('%H:%M:%S')}  {msg}")
        del self.logs[:-400]

    def snapshot(self) -> dict:
        plan_file = self.root / "clips_plan.json"
        clips = []
        if plan_file.exists():
            for c in load_plan(plan_file):
                d = self.root / "clips" / c.id
                qa = d / "qa.json"
                clips.append({
                    **asdict(c), "duration": round(c.duration, 2),
                    "preview": (d / "preview.mp4").exists(),
                    "final": (d / "final.mp4").exists(),
                    "qa": json.loads(qa.read_text(encoding="utf-8")) if qa.exists() else None,
                })
        return {
            "id": self.id, "config": self.cfg.to_dict(), "status": self.status,
            "stage": self.stage, "progress": round(self.progress, 3),
            "error": self.error, "logs": self.logs[-80:],
            "stages": self._stages(clips), "clips": clips,
        }


    def _stages(self, clips: list[dict]) -> list[tuple[str, str]]:
        """Субтитры/рендер/QA идут по клипам и не пишутся в state проекта —
        выводим их статус из того, что реально лежит на диске."""
        per_clip = {
            "subtitles": any((self.root / "clips" / c["id"] / "clip.ass").exists() for c in clips),
            "render": any(c["preview"] or c["final"] for c in clips),
            "qa": any(c["qa"] for c in clips),
        }
        out = []
        for stage, status in self.pipe.state.summary():
            if stage in per_clip and status == "pending" and per_clip[stage]:
                status = "done"
            out.append((stage, status))
        return out


class Jobs:
    def __init__(self, work: Path):
        self.work = work
        self.items: dict[str, Job] = {}
        work.mkdir(parents=True, exist_ok=True)
        for d in sorted(work.iterdir()):
            cfg_file = d / "config.json"
            if cfg_file.exists():
                try:
                    self.items[d.name] = Job(d, JobConfig.load(cfg_file))
                except Exception:
                    pass  # чужая или битая папка не должна ронять приложение

    def get(self, jid: str) -> Job:
        if jid not in self.items:
            raise HTTPException(404, "джоб не найден")
        return self.items[jid]


def _run_bg(job: Job, stage: str, fn) -> None:
    if not job.lock.acquire(blocking=False):
        raise HTTPException(409, "по этому джобу уже идёт обработка")

    def worker():
        job.status, job.stage, job.progress, job.error = "running", stage, 0.0, ""
        try:
            fn()
            job.status = "done"
        except Exception as e:
            job.status, job.error = "error", str(e)
            job.log(f"ОШИБКА: {e}")
            job.log(traceback.format_exc().splitlines()[-1])
        finally:
            job.stage = ""
            job.lock.release()

    threading.Thread(target=worker, daemon=True).start()


class NewJob(BaseModel):
    source: str
    mode: str = "movie"
    lang: str = "ru"
    target_count: int = 3
    min_duration: float = 22
    max_duration: float = 55
    reframe: str = "blur_pad"
    sub_style: str = "karaoke_yellow"
    whisper_model: str = "medium"


class ClipEdit(BaseModel):
    start_sec: float | None = None
    end_sec: float | None = None
    hook_line: str | None = None
    reframe_strategy: str | None = None


class WordsEdit(BaseModel):
    words: list[dict]


def create_app(work: Path) -> FastAPI:
    app = FastAPI(title="Shorts Combine")
    jobs = Jobs(work)

    @app.get("/", response_class=HTMLResponse)
    def index():
        return UI.read_text(encoding="utf-8")

    @app.get("/api/jobs")
    def list_jobs():
        return [{"id": j.id, "source": j.cfg.source, "status": j.status,
                 "clips": len(j.snapshot()["clips"])} for j in jobs.items.values()]

    @app.post("/api/jobs")
    def new_job(body: NewJob):
        src = body.source.strip()
        if not src:
            raise HTTPException(400, "укажите файл или ссылку")
        if not src.startswith(("http://", "https://")) and not Path(src).expanduser().exists():
            raise HTTPException(400, f"файл не найден: {src}")
        stem = "".join(ch for ch in Path(src).stem if ch.isalnum() or ch in "-_")[:24] or "job"
        jid = f"{stem}-{uuid.uuid4().hex[:6]}"
        cfg = JobConfig(**body.model_dump())
        job = Job(work / jid, cfg)
        jobs.items[jid] = job

        def analyze():
            job.stage = "анализ"
            job.pipe.run(render_clips=False)
            clips = load_plan(job.root / "clips_plan.json")
            src_path = job.root / "source.mp4"
            words = json.loads((job.root / "words.json").read_text(encoding="utf-8"))
            for i, c in enumerate(clips):
                job.stage = f"превью {c.id}"
                base = i / max(1, len(clips))
                job.pipe.render(src_path, c, words, "preview",
                                on_progress=lambda f, b=base: setattr(
                                    job, "progress", b + f / max(1, len(clips))))
                job.pipe.qa(c, job.root / "clips" / c.id / "preview.mp4", "preview")
        _run_bg(job, "анализ", analyze)
        return {"id": jid}

    @app.get("/api/jobs/{jid}")
    def get_job(jid: str):
        return jobs.get(jid).snapshot()

    @app.patch("/api/jobs/{jid}/clips/{cid}")
    def edit_clip(jid: str, cid: str, body: ClipEdit):
        job = jobs.get(jid)
        plan_file = job.root / "clips_plan.json"
        clips = load_plan(plan_file)
        info = json.loads((job.root / "source_info.json").read_text(encoding="utf-8"))
        for c in clips:
            if c.id == cid:
                for k, v in body.model_dump(exclude_none=True).items():
                    setattr(c, k, v)
                if not (0 <= c.start_sec < c.end_sec <= info["duration"] + 0.01):
                    raise HTTPException(400, "некорректные границы клипа")
                if c.duration > 180:
                    raise HTTPException(400, "клип длиннее 3 минут")
                break
        else:
            raise HTTPException(404, "клип не найден")
        plan_file.write_text(json.dumps([asdict(c) for c in clips],
                                        ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True}

    @app.get("/api/jobs/{jid}/clips/{cid}/words")
    def clip_words(jid: str, cid: str):
        job = jobs.get(jid)
        c = next((c for c in load_plan(job.root / "clips_plan.json") if c.id == cid), None)
        if not c:
            raise HTTPException(404, "клип не найден")
        words = json.loads((job.root / "words.json").read_text(encoding="utf-8"))
        return [dict(w, i=i) for i, w in enumerate(words)
                if w["end"] > c.start_sec and w["start"] < c.end_sec]

    @app.put("/api/jobs/{jid}/words")
    def edit_words(jid: str, body: WordsEdit):
        """Правка опечаток Whisper. Меняется только текст, тайминги — нет."""
        job = jobs.get(jid)
        f = job.root / "words.json"
        words = json.loads(f.read_text(encoding="utf-8"))
        for w in body.words:
            i = int(w["i"])
            if 0 <= i < len(words):
                text = str(w.get("word", "")).strip()
                if text:
                    words[i]["word"] = text
        f.write_text(json.dumps(words, ensure_ascii=False, indent=2), encoding="utf-8")
        return {"ok": True}

    @app.post("/api/jobs/{jid}/clips/{cid}/render")
    def render(jid: str, cid: str, profile: str = "preview"):
        if profile not in ("preview", "final"):
            raise HTTPException(400, "profile: preview | final")
        job = jobs.get(jid)

        def go():
            c = next(c for c in load_plan(job.root / "clips_plan.json") if c.id == cid)
            words = json.loads((job.root / "words.json").read_text(encoding="utf-8"))
            out = job.pipe.render(job.root / "source.mp4", c, words, profile,
                                  on_progress=lambda f: setattr(job, "progress", f))
            job.pipe.qa(c, out, profile)
        _run_bg(job, f"{profile} {cid}", go)
        return {"ok": True}

    @app.get("/media/{jid}/{cid}/{name}")
    def media(jid: str, cid: str, name: str):
        if name not in ("preview.mp4", "final.mp4", "hook.png", "mid.png", "tail.png"):
            raise HTTPException(404)
        job = jobs.get(jid)
        sub = "frames/" if name.endswith(".png") else ""
        f = (job.root / "clips" / cid / f"{sub}{name}").resolve()
        if not f.is_relative_to(job.root.resolve()) or not f.exists():
            raise HTTPException(404)
        return FileResponse(f)

    return app
