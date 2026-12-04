# YouTube Potroshitel

Локальный конвейер для подготовки конспектов по урокам YouTube. На первом этапе он собирает источники и формирует пакет материалов для проверки/написания конспекта. Скачивание моделей не выполняется при подготовке проекта.

## Быстрый старт

1. Установить Python 3.11 или новее.
2. Создать виртуальное окружение и установить зависимости.

   Windows PowerShell:

   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```

   macOS:

   ```bash
   python3 -m venv .venv
   source .venv/bin/activate
   python -m pip install -r requirements.txt
   ```

3. Добавить ссылки по одной на строку в `links.txt`.
4. Подготовить материалы первого урока:

   ```powershell
   python yt_potrohitel.py process --limit 1
   ```

Команда получит метаданные и попробует сохранить субтитры, но **не скачает видео и не скачает модель распознавания**. Если субтитров нет, урок получит статус `needs_transcription`.

Для распознавания аудио после установки модели:

```powershell
python yt_potrohitel.py process --limit 1 --transcribe --model medium
```

На Apple Silicon faster-whisper работает на CPU; программа автоматически выбирает `cpu` и `int8`. Чтобы явно указать настройки или попробовать более лёгкую модель:

```bash
python yt_potrohitel.py process --limit 1 --transcribe --model small --device cpu --compute-type int8
```

Для отдельного анализа кадров (скачивается видеоряд урока):

```powershell
python yt_potrohitel.py process --limit 1 --frames
```

На macOS для кадров потребуется FFmpeg, например `brew install ffmpeg`.

Можно совместить флаги `--transcribe --frames`. Обработка продолжает работу с уже сохранёнными исходниками.

## Папки и статусы

Уроки получают номера по порядку в `links.txt`: `lessons/001/`, `lessons/002/` и так далее. Номера после обработки не меняются. Добавляйте новые ссылки в конец списка.
Файл `index.json` обновляется автоматически и содержит краткий статус очереди.

В папке урока находятся:

- `lesson.json` — URL, ID YouTube, название, канал, длительность и время обработки;
- `status.json` — состояние каждого этапа, ошибка и время последнего обновления;
- `source/` — субтитры, скачанное аудио/видео и нормализованная расшифровка;
- `frames/` — выбранные кадры и контактный лист, если включён `--frames`;
- `analysis_input.md` — пакет источников, который передаётся модели для написания конспекта;
- `notes.md` — конспект для проверки человеком;
- `lesson.html` и `lesson.pdf` — экспорт после проверки.

Состояния: `queued`, `collecting`, `needs_transcription`, `ready_for_notes`, `awaiting_review`, `approved`, `complete`, `failed`.

## Написание и проверка конспекта

Программа не вызывает платную облачную модель и не скачивает LLM. После подготовки урока откройте `analysis_input.md` в Codex и попросите его следовать `PROCESSING_PROMPT.md`, создав `notes.md`. Конспект должен сохранять ссылки с таймкодами у каждого смыслового блока, отмечать неясные места и не выдавать внешние пояснения за слова преподавателя.

Проверьте `notes.md`, внесите правки и одобрите урок:

```powershell
python yt_potrohitel.py review 001
python yt_potrohitel.py approve 001
python yt_potrohitel.py export 001
```

PDF создаётся из Markdown через HTML/CSS и Playwright Chromium. Если браузер не установлен:

```powershell
python -m playwright install chromium
```

## Очередь

```powershell
python yt_potrohitel.py status
python yt_potrohitel.py process --start 2 --limit 3
```

Ошибки одного урока сохраняются в его статусе. Запустите `process` повторно, чтобы продолжить обработку. Команда `--force` пересобирает метаданные/субтитры; она не удаляет файлы урока.

## Ограничения первой версии

- Субтитры YouTube могут отсутствовать или содержать ошибки.
- Кадры извлекаются по смене сцены; это кандидаты для просмотра, а не автоматическое понимание схем.
- Для понимания схем и составления конспекта требуется отдельная vision/LLM-модель или ручная проверка. На этом этапе программа создаёт исходный пакет для Codex.
- Загрузка видео и аудио зависит от доступности ролика и работы YouTube/yt-dlp.
