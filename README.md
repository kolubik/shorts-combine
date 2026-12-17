# Shorts Combine

Комбайн нарезки вирусных вертикальных роликов (Shorts / Reels / TikTok)
из длинного видео: анализ звуковой дорожки, пословная транскрипция,
отбор моментов, рефрейминг 16:9 -> 9:16, впечатанные караоке-субтитры,
нормализация громкости, QA.

## Установка
    pip install -e .
    # нужен FFmpeg с libass: brew install ffmpeg / winget install Gyan.FFmpeg

## Использование
    shorts plan   --source film.mp4 --lang ru --count 5      # анализ + план, без рендера
    shorts run    --source film.mp4 --profile preview        # быстрые превью 540x960
    shorts render --source film.mp4 --clip 02 --profile final  # финал 1080x1920
    shorts status --job film

Рабочая папка: work/<job>/ — words.json, signals.json, clips_plan.json,
clips/<id>/{clip.ass, preview.mp4, final.mp4, qa.json, frames/}.
Стадии кэшируются по содержимому входов и возобновляются с места падения.

## Приложение (окно)
    pip install -e ".[app]"
    shorts-app                     # окно; без pywebview откроется браузер

Сценарий: «Новый проект» -> файл или ссылка -> «Найти моменты» ->
карточки клипов с превью -> правка границ и опечаток в субтитрах ->
«Финал 1080p» -> «Скачать MP4». Проекты хранятся в
%LOCALAPPDATA%\ShortsCombine\projects (Windows).

## Сборка .exe
Собирается в GitHub Actions на Windows (.github/workflows/build-windows.yml):
тесты на Windows -> PyInstaller -> ffmpeg рядом с .exe -> smoke-тест ->
ShortsCombine-win64.zip в артефактах. Тег v* публикует релиз.
Локально на Windows: pip install -e ".[app,dev]"; pyinstaller ShortsCombine.spec
и положить ffmpeg.exe/ffprobe.exe в dist/ShortsCombine/ffmpeg/.

Модель Whisper скачивается при первом распознавании (medium ~1.5 ГБ).

## Auto-Cut (вырезка пауз)
Паузы ищутся по пословным таймкодам Whisper, а не по громкости (в кино под
паузой часто музыка). Режется только тихая пауза длиннее порога
(по умолчанию 0.35 с); по краям слов остаётся 0.12 с, после последнего
слова — 0.35 с на реакцию. Паузы, где громко (смех, крик, взрыв), остаются.
Субтитры, 3D-слой и QA пересчитываются по карте склеек (clips/<id>/cuts.json).
Включается тумблером Auto-Cut или `autocut: true` в config.json проекта.

## Стадии
ingest -> transcribe -> signals -> plan -> subtitles -> render -> qa
