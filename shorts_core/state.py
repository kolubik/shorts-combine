"""state.json: какие стадии пройдены и на каких входах.

Стадия пересчитывается, только если изменился хэш её входов. Это
даёт возобновление с места падения и защищает от повторной
транскрипции двухчасового исходника из-за правки заголовка.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

STAGES = ["ingest", "transcribe", "signals", "plan", "subtitles", "render", "qa"]


def file_fingerprint(path: Path, sample: int = 8 << 20) -> str:
    """Хэш по размеру + первым и последним 8 МБ.

    Полный sha256 двухчасового файла читает десятки гигабайт с диска;
    для инвалидации кэша этого достаточно.
    """
    size = path.stat().st_size
    h = hashlib.sha256(str(size).encode())
    with path.open("rb") as f:
        h.update(f.read(sample))
        if size > sample * 2:
            f.seek(-sample, 2)
            h.update(f.read(sample))
    return h.hexdigest()[:32]


def key_of(*parts: Any) -> str:
    blob = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


def content_key(path: Path) -> str:
    """Хэш содержимого артефакта. Ключ стадии должен зависеть от того,
    ЧТО пришло на вход, а не от размеров (len(words) и т.п.): иначе
    изменившиеся сигналы с тем же числом записей не инвалидируют план."""
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()[:32]


class JobState:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.path = self.root / "state.json"
        self.data: dict = {"stages": {}, "created_at": time.time()}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass  # битый state не должен хоронить джоб — пересчитаем
        self.data.setdefault("stages", {})

    def flush(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.path)  # атомарно: Ctrl-C не оставит обрезанный state

    def is_fresh(self, stage: str, input_key: str) -> bool:
        rec = self.data["stages"].get(stage)
        if not rec or rec.get("status") != "done" or rec.get("input_key") != input_key:
            return False
        return all(Path(p).exists() for p in rec.get("outputs", []))

    def mark(self, stage: str, input_key: str, outputs: list[str], info: dict | None = None) -> None:
        self.data["stages"][stage] = {
            "status": "done",
            "input_key": input_key,
            "outputs": [str(p) for p in outputs],
            "finished_at": time.time(),
            "info": info or {},
        }
        self.flush()

    def fail(self, stage: str, error: str) -> None:
        self.data["stages"][stage] = {"status": "failed", "error": error, "finished_at": time.time()}
        self.flush()

    def summary(self) -> list[tuple[str, str]]:
        return [(s, self.data["stages"].get(s, {}).get("status", "pending")) for s in STAGES]
