# Быстрый запуск YouTube Potroshitel

## 1. Подготовка

Установите Git и Python 3.11 или новее. На Windows при установке Python включите добавление в PATH. Для установки зависимостей и модели нужен интернет и несколько гигабайт свободного места.

Клонируйте репозиторий и перейдите в папку:

```text
git clone https://github.com/WalkingFrozenFish/YT_extractor.git
cd YT_extractor
```

Если репозиторий закрытый, владельцу нужно предоставить вам доступ на GitHub.

## 2. Установка

Windows, PowerShell

```powershell
.\setup_windows.bat
```

macOS, Терминал

```bash
./setup_macos.command
```

Выберите модель Whisper и подтвердите установку. Для автоматического выбора модели добавьте `--yes` к команде запуска. Мастер создаст `.venv`, установит зависимости и скачает модель. Повторная настройка использует сохранённую модель при запуске с `--yes`.

## 3. Первый курс

Замените адрес в примере ссылкой на нужное видео. Можно передать несколько ссылок через пробел. Для импорта файла используйте `collection import go путь_к_файлу.txt` вместо команды `collection add`.

Windows, PowerShell

```powershell
.\.venv\Scripts\python.exe yt_potrohitel.py collection add go "https://www.youtube.com/watch?v=VIDEO_ID"
.\.venv\Scripts\python.exe yt_potrohitel.py process --set go --transcribe --frames
.\.venv\Scripts\python.exe yt_potrohitel.py status --set go
```

macOS, Терминал

```bash
.venv/bin/python yt_potrohitel.py collection add go "https://www.youtube.com/watch?v=VIDEO_ID"
.venv/bin/python yt_potrohitel.py process --set go --transcribe --frames
.venv/bin/python yt_potrohitel.py status --set go
```

Сбор идёт последовательно и может занять время. Видео и кадры занимают место в `data/`. Для короткой пробы добавьте к команде `process` параметры `--limit 1`.

## 4. Конспект и PDF

В `data/go/lessons/001/analysis_input.md` лежат материалы первого урока. Напишите `notes.md` рядом с ним по правилам `PROCESSING_PROMPT.md` или попросите агента в чате подготовить конспекты. Инструкции для агента находятся в `AGENTS.md`. При желании можно использовать `draft-notes` с работающим OpenAI-совместимым сервером, например через параметр `--base-url`.

Проверьте конспект. После проверки одобрите нужный урок и экспортируйте PDF. На Windows

```powershell
.\.venv\Scripts\python.exe yt_potrohitel.py approve 001 --set go
.\.venv\Scripts\python.exe yt_potrohitel.py export 001 --set go
```

На macOS

```bash
.venv/bin/python yt_potrohitel.py approve 001 --set go
.venv/bin/python yt_potrohitel.py export 001 --set go
```

PDF появится в `data/go/output/`. Кадры и расшифровки стоит сверять с видео.

## Что хранится локально

Курсы, скачанные видео, кадры, конспекты и PDF в `data/`, окружение `.venv`, модели в `.cache` и настройки `.potrohitel.json` исключены из Git. После клонирования добавьте свои ссылки и выполните установку. Если видео недоступно, проверьте его доступность в браузере и повторите обработку. Подробности и команды приведены в `README.md`.
