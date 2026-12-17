# -*- mode: python ; coding: utf-8 -*-
# Сборка: pyinstaller ShortsCombine.spec   (onedir: быстрый старт, без распаковки в %TEMP%)
from PyInstaller.utils.hooks import collect_all

datas = [("shorts_app/ui", "shorts_app/ui")]
binaries, hidden = [], ["uvicorn.logging", "uvicorn.loops.auto", "uvicorn.protocols.http.auto",
                        "uvicorn.protocols.websockets.auto", "uvicorn.lifespan.on"]
# faster_whisper: модель VAD (silero onnx) в assets; ctranslate2/onnxruntime: нативные DLL
for pkg in ("faster_whisper", "ctranslate2", "onnxruntime", "tokenizers", "webview", "scenedetect"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hidden += h

a = Analysis(["run_app.py"], pathex=["."], binaries=binaries, datas=datas,
             hiddenimports=hidden, excludes=["matplotlib", "tkinter", "IPython", "pytest"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="ShortsCombine",
          console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, upx=False, name="ShortsCombine")
