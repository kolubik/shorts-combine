"""Локальный API для интерфейса. Работает только на 127.0.0.1."""
from __future__ import annotations

import json
import threading
import time
import traceback
import uuid
from dataclasses import asdict
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from shorts_core import ffmpeg as ff

from shorts_core.config import JobConfig
from shorts_core.pipeline import Pipeline
from shorts_core.stages.plan import Clip, load_plan

UI_DIR = Path(__file__).parent / "ui"
UI = UI_DIR / "index.html"
OVERLAY_FPS = 30
MAX_SCENE_BYTES = 512 * 1024


def load_cut(root: Path, c: Clip):
    """Карта Auto-Cut, с которой отрендерено превью клипа (cuts.json)."""
    from shorts_core.stages import autocut
    f = root / "clips" / c.id / "cuts.json"
    if f.exists():
        try:
            cut = autocut.from_dict(json.loads(f.read_text(encoding="utf-8")))
            if abs(cut.source_duration - c.duration) < 0.01:   # границы клипа не менялись
                return cut
        except (ValueError, KeyError):
            pass
    return autocut.identity(c.duration)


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
                cut = load_cut(self.root, c)
                clips.append({
                    **asdict(c), "duration": round(c.duration, 2),
                    "out_duration": round(cut.duration, 2),
                    "autocut": {"removed_seconds": round(cut.removed_seconds, 2),
                                "pauses": len(cut.removed), "kept_loud": cut.kept_loud},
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
    viral_hook: bool = True
    autocut: bool = False


class ConfigEdit(BaseModel):
    sub_style: str | None = None
    autocut: bool | None = None
    autocut_gap: float | None = None


class ClipEdit(BaseModel):
    start_sec: float | None = None
    end_sec: float | None = None
    hook_line: str | None = None
    reframe_strategy: str | None = None


class WordsEdit(BaseModel):
    words: list[dict]


def create_app(work: Path) -> FastAPI:
    app = FastAPI(title="Shorts Combine")
    app.mount("/ui", StaticFiles(directory=UI_DIR), name="ui")
    jobs = Jobs(work)

    def clip_dir(job: Job, cid: str) -> Path:
        if not cid.isdigit() or len(cid) > 3:
            raise HTTPException(400, "некорректный id клипа")
        return job.root / "clips" / cid

    def find_clip(job: Job, cid: str) -> Clip:
        c = next((c for c in load_plan(job.root / "clips_plan.json") if c.id == cid), None)
        if not c:
            raise HTTPException(404, "клип не найден")
        return c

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
        data = body.model_dump()
        hook = data.pop("viral_hook")
        cfg = JobConfig(**data, extra={"viral_hook": hook})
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

    @app.patch("/api/jobs/{jid}/config")
    def edit_config(jid: str, body: ConfigEdit):
        from shorts_core.subtitles import STYLES
        job = jobs.get(jid)
        if body.sub_style:
            if body.sub_style not in STYLES:
                raise HTTPException(400, "неизвестный стиль субтитров")
            job.cfg.sub_style = body.sub_style
        if body.autocut is not None:
            job.cfg.autocut = body.autocut
        if body.autocut_gap is not None:
            if not 0.15 <= body.autocut_gap <= 3:
                raise HTTPException(400, "порог паузы: 0.15–3 с")
            job.cfg.autocut_gap = body.autocut_gap
        job.cfg.save(job.root / "config.json")
        return {"ok": True}

    @app.post("/api/jobs/{jid}/rerender")
    def rerender(jid: str):
        """Пересобрать превью всех клипов (после смены Auto-Cut или стиля)."""
        job = jobs.get(jid)

        def go():
            clips = load_plan(job.root / "clips_plan.json")
            words = json.loads((job.root / "words.json").read_text(encoding="utf-8"))
            for i, c in enumerate(clips):
                job.stage = f"превью {c.id}"
                out = job.pipe.render(job.root / "source.mp4", c, words, "preview",
                                      on_progress=lambda f, i=i: setattr(job, "progress", (i + f) / len(clips)))
                job.pipe.qa(c, out, "preview")
        _run_bg(job, "превью", go)
        return {"ok": True}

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
        cut = load_cut(job.root, c)
        return [dict(w, i=i, t=cut.map_time(max(0.0, w["start"] - c.start_sec)))
                for i, w in enumerate(words)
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
    def render(jid: str, cid: str, profile: str = "preview", overlay: bool = False,
               captions: bool = True):
        if profile not in ("preview", "final"):
            raise HTTPException(400, "profile: preview | final")
        job = jobs.get(jid)

        def go():
            c = next(c for c in load_plan(job.root / "clips_plan.json") if c.id == cid)
            words = json.loads((job.root / "words.json").read_text(encoding="utf-8"))
            ov = job.root / "clips" / cid / "overlay" if overlay else None
            if ov is not None and not any(ov.glob("*.png")):
                raise RuntimeError("3D-слой не загружен")
            out = job.pipe.render(job.root / "source.mp4", c, words, profile,
                                  on_progress=lambda f: setattr(job, "progress", f),
                                  overlay_dir=ov, captions=captions)
            job.pipe.qa(c, out, profile)
        _run_bg(job, f"{profile} {cid}", go)
        return {"ok": True}

    @app.get("/api/jobs/{jid}/clips/{cid}/audio")
    def clip_audio(jid: str, cid: str):
        """Волна клипа с шагом 50 мс (таймлайн и 3D Sync) + склейки внутри клипа."""
        from shorts_core.stages.signals import rms_series
        job = jobs.get(jid); c = find_clip(job, cid); d = clip_dir(job, cid)
        media = d / "preview.mp4"
        if not media.exists():
            raise HTTPException(409, "превью ещё не готово")
        cache = d / "audio.json"
        stamp = f"{media.stat().st_mtime_ns}"
        if cache.exists():
            data = json.loads(cache.read_text(encoding="utf-8"))
            if data.get("stamp") == stamp:
                return data
        r = rms_series(media, window=0.05)
        vals = [p["rms"] for p in r] or [-60.0]
        lo, hi = max(min(vals), -60.0), max(vals)
        norm = [round(max(0.0, (max(v, lo) - lo) / ((hi - lo) or 1)), 3) for v in vals]
        sig = job.root / "signals.json"
        cut = load_cut(job.root, c)
        cuts = []
        if sig.exists():
            for t in json.loads(sig.read_text())["cuts"]:
                if c.start_sec < t < c.end_sec:
                    m = cut.map_time(t - c.start_sec)
                    if m is not None:
                        cuts.append(round(m, 2))
        data = {"stamp": stamp, "step": 0.05, "rms": norm,
                "duration": round(cut.duration, 3), "cuts": cuts, "joins": cut.joins}
        cache.write_text(json.dumps(data), encoding="utf-8")
        return data

    @app.get("/api/jobs/{jid}/clips/{cid}/strip.jpg")
    def strip(jid: str, cid: str):
        """Раскадровка клипа одной картинкой: 12 кадров в ряд."""
        job = jobs.get(jid); c = find_clip(job, cid); d = clip_dir(job, cid)
        media = d / "preview.mp4"
        if not media.exists():
            raise HTTPException(404)
        out = d / "strip.jpg"
        if not out.exists() or out.stat().st_mtime < media.stat().st_mtime:
            n = 12
            ff.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(media), "-vf",
                    f"fps={n}/{max(load_cut(job.root, c).duration, 0.1):.3f},scale=90:160,tile={n}x1",
                    "-frames:v", "1", "-q:v", "4", str(out)])
        return FileResponse(out)

    @app.get("/api/jobs/{jid}/clips/{cid}/scene")
    def get_scene(jid: str, cid: str):
        f = clip_dir(jobs.get(jid), cid) / "scene.json"
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}

    @app.put("/api/jobs/{jid}/clips/{cid}/scene")
    async def put_scene(jid: str, cid: str, request: Request):
        body = await request.body()
        if len(body) > MAX_SCENE_BYTES:
            raise HTTPException(413, "сцена слишком большая")
        try:
            json.loads(body)
        except ValueError:
            raise HTTPException(400, "сцена — не JSON")
        d = clip_dir(jobs.get(jid), cid); d.mkdir(parents=True, exist_ok=True)
        (d / "scene.json").write_bytes(body)
        return {"ok": True}

    @app.post("/api/jobs/{jid}/clips/{cid}/overlay/begin")
    def overlay_begin(jid: str, cid: str):
        """Начать приём 3D-слоя: очистить старые кадры, сообщить параметры."""
        import shutil
        job = jobs.get(jid); c = find_clip(job, cid)
        d = clip_dir(job, cid) / "overlay"
        shutil.rmtree(d, ignore_errors=True); d.mkdir(parents=True)
        frames = int(round(load_cut(job.root, c).duration * OVERLAY_FPS))
        return {"fps": OVERLAY_FPS, "frames": frames, "width": 1080, "height": 1920}

    @app.put("/api/jobs/{jid}/clips/{cid}/overlay/{idx}")
    async def overlay_frame(jid: str, cid: str, idx: int, request: Request):
        d = clip_dir(jobs.get(jid), cid) / "overlay"
        if not d.is_dir() or not 0 <= idx < 100000:
            raise HTTPException(400, "сначала overlay/begin")
        body = await request.body()
        if body[:8] != b"\x89PNG\r\n\x1a\n":
            raise HTTPException(400, "ожидается PNG")
        (d / f"{idx + 1:05d}.png").write_bytes(body)   # ffmpeg %05d начинает с 00001
        return {"ok": True}

    @app.delete("/api/jobs/{jid}/clips/{cid}/overlay")
    def overlay_clear(jid: str, cid: str):
        import shutil
        shutil.rmtree(clip_dir(jobs.get(jid), cid) / "overlay", ignore_errors=True)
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
