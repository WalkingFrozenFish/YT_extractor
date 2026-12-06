#!/usr/bin/env python3
"""Interactive setup wizard for YouTube Potroshitel."""

from __future__ import annotations

import concurrent.futures
import argparse
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import venv
from collections import deque
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parent
VENV_DIR = ROOT / ".venv"
CACHE_DIR = ROOT / ".cache" / "setup"
WHEEL_DIR = CACHE_DIR / "wheels"
MODEL_DIR = ROOT / ".cache" / "whisper"
SETTINGS_FILE = ROOT / ".potrohitel.json"
REQUIREMENTS_FILE = ROOT / "requirements.txt"
MIN_PYTHON = (3, 11)

MODEL_REPOS = {
    "tiny": "Systran/faster-whisper-tiny",
    "base": "Systran/faster-whisper-base",
    "small": "Systran/faster-whisper-small",
    "medium": "Systran/faster-whisper-medium",
}
MODEL_REQUIRED_FILES = {"config.json", "model.bin", "tokenizer.json"}
MODEL_OPTIONAL_FILES = {"vocabulary.txt", "vocabulary.json", "preprocessor_config.json"}
MODEL_SPACE_ESTIMATE = {
    "tiny": 250 * 1024**2,
    "base": 400 * 1024**2,
    "small": 800 * 1024**2,
    "medium": 2 * 1024**3,
}
OTHER_SPACE_ESTIMATE = 2 * 1024**3

_lock = threading.Lock()
_statuses: dict[str, str] = {}


def python_executable() -> Path:
    return VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def set_status(name: str, value: str) -> None:
    with _lock:
        _statuses[name] = value


def show_statuses(stop: threading.Event) -> None:
    while not stop.is_set():
        with _lock:
            rows = [f"{name}: {value}" for name, value in _statuses.items()]
        if rows:
            print("\r" + "  |  ".join(rows), end="", flush=True)
        stop.wait(1.5)
    print()


def check_environment() -> None:
    version = sys.version_info[:2]
    if version < MIN_PYTHON:
        raise RuntimeError(
            f"Нужен Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} или новее. "
            "Установи Python с https://www.python.org/downloads/ и запусти setup_windows.bat "
            "или setup_macos.command снова."
        )
    system = platform.system()
    if system not in {"Darwin", "Windows"}:
        raise RuntimeError(
            f"Мастер пока поддерживает macOS и Windows. Обнаружена система: {system}."
        )
    if importlib.util.find_spec("ensurepip") is None:
        raise RuntimeError(
            "В этой сборке Python отсутствует ensurepip, нужный для создания окружения. "
            "Установи обычную сборку Python с python.org и повтори запуск."
        )
    print(f"Система: {platform.platform()}")
    print(f"Python: {platform.python_version()} ({sys.executable})")


def choose_model() -> str:
    choices = {"1": "small", "2": "medium", "3": "base", "4": "tiny"}
    print("\nВыбери модель распознавания речи:")
    print("  1. small  — меньше и быстрее, хороший вариант для начала")
    print("  2. medium — точнее, загрузка около 1.5 ГБ")
    print("  3. base   — компактнее, качество ниже")
    print("  4. tiny   — самая компактная и быстрая")
    while True:
        answer = input("Модель [1, по умолчанию small]: ").strip() or "1"
        if answer in choices:
            return choices[answer]
        print("Введи 1, 2, 3 или 4.")


def check_disk_space(model: str, assume_yes: bool = False) -> None:
    available = shutil.disk_usage(ROOT).free
    required = MODEL_SPACE_ESTIMATE[model] + OTHER_SPACE_ESTIMATE
    if available >= required:
        print(f"Свободное место: {available / 1024**3:.1f} ГБ — достаточно для установки.")
        return
    print(
        f"Предупреждение: свободно {available / 1024**3:.1f} ГБ, "
        f"для этой установки желательно около {required / 1024**3:.1f} ГБ."
    )
    if assume_yes:
        print("Продолжаю настройку в автоматическом режиме.")
        return
    answer = input("Продолжить всё равно? [y/N]: ").strip().lower()
    if answer not in {"y", "yes", "д", "да"}:
        raise RuntimeError("Установка остановлена: освободи место и запусти мастер повторно.")


def check_network(model: str) -> None:
    checks = [("PyPI", "https://pypi.org/simple/")]
    model_dir = MODEL_DIR / model
    has_model = all((model_dir / name).exists() for name in MODEL_REQUIRED_FILES) and any(
        (model_dir / name).exists() for name in {"vocabulary.txt", "vocabulary.json"}
    )
    if not has_model:
        checks.append(("Hugging Face", f"https://huggingface.co/api/models/{MODEL_REPOS[model]}"))
    for name, url in checks:
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "YouTube-Potroshitel-Setup/1.0"})
            with urllib.request.urlopen(request, timeout=15) as response:
                response.read(1)
        except (urllib.error.URLError, TimeoutError) as exc:
            raise RuntimeError(f"Нет доступа к {name}. Проверь интернет и повтори запуск. Детали: {exc}") from exc
    print("Интернет доступен для загрузки необходимых компонентов.")


def create_venv() -> None:
    if python_executable().exists():
        result = subprocess.run(
            [str(python_executable()), "-m", "pip", "--version"],
            text=True,
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            print(f"\nВиртуальное окружение уже есть: {VENV_DIR}")
            return
        print("\nВ существующем .venv отсутствует pip; пробую восстановить его…")
        repair = subprocess.run(
            [str(python_executable()), "-m", "ensurepip", "--upgrade"],
            check=False,
        )
        if repair.returncode:
            raise RuntimeError("Не удалось восстановить pip в .venv. Удали папку .venv и запусти мастер снова.")
        return
    print("\nСоздаю виртуальное окружение .venv…")
    try:
        venv.EnvBuilder(with_pip=True, clear=False).create(VENV_DIR)
    except Exception as exc:
        raise RuntimeError(f"Не удалось создать .venv или включить pip: {exc}") from exc


def requirements_download() -> None:
    WHEEL_DIR.mkdir(parents=True, exist_ok=True)
    set_status("Python-пакеты", "загружаются")
    command = [
        str(python_executable()),
        "-m",
        "pip",
        "download",
        "--disable-pip-version-check",
        "--progress-bar",
        "on",
        "--verbose",
        "--dest",
        str(WHEEL_DIR),
        "-r",
        str(REQUIREMENTS_FILE),
    ]
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    recent_output: deque[str] = deque(maxlen=40)
    assert process.stdout is not None
    for raw_line in process.stdout:
        line = raw_line.strip()
        if not line:
            continue
        recent_output.append(line)
        collecting = re.search(r"Collecting\s+([A-Za-z0-9_.-]+)", line)
        downloading = re.search(r"Downloading\s+(https?://\S+)", line)
        if downloading:
            artifact = unquote(urlparse(downloading.group(1).rstrip(").,;")).path.rsplit("/", 1)[-1])
            set_status("Python-пакеты", f"загружается {artifact}")
        elif collecting:
            set_status("Python-пакеты", f"подготавливается {collecting.group(1)}")
    return_code = process.wait()
    if return_code:
        set_status("Python-пакеты", "ошибка")
        raise RuntimeError("Не удалось загрузить Python-пакеты:\n" + "\n".join(recent_output))
    set_status("Python-пакеты", "загружены")


def model_file_list(model: str) -> list[str]:
    repo = MODEL_REPOS[model]
    request = urllib.request.Request(
        f"https://huggingface.co/api/models/{repo}?blobs=true",
        headers={"User-Agent": "YouTube-Potroshitel-Setup/1.0"},
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            data = json.load(response)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Не удалось получить список файлов модели {repo}: {exc}") from exc

    siblings = data.get("siblings", [])
    names = {item.get("rfilename") for item in siblings}
    missing = MODEL_REQUIRED_FILES - names
    if missing:
        raise RuntimeError(f"В репозитории модели не найдены обязательные файлы: {', '.join(sorted(missing))}")
    return sorted((MODEL_REQUIRED_FILES | MODEL_OPTIONAL_FILES) & names)


def download_model_file(repo: str, filename: str, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_suffix(target.suffix + ".part")
    offset = partial.stat().st_size if partial.exists() else 0
    url = f"https://huggingface.co/{repo}/resolve/main/{filename}"
    headers = {"User-Agent": "YouTube-Potroshitel-Setup/1.0"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = urllib.request.Request(url, headers=headers)
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except (urllib.error.URLError, TimeoutError) as exc:
        raise RuntimeError(f"Не удалось начать загрузку {filename}: {exc}") from exc

    with response:
        status = getattr(response, "status", 200)
        if offset and status != 206:
            offset = 0
        total = response.headers.get("Content-Length")
        total_bytes = offset + int(total) if total and total.isdigit() else None
        mode = "ab" if offset else "wb"
        received = offset
        last_report = 0.0
        with partial.open(mode) as output:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                output.write(chunk)
                received += len(chunk)
                now = time.monotonic()
                if now - last_report >= 0.5:
                    if total_bytes:
                        progress = f"{received * 100 // total_bytes}%"
                    else:
                        progress = f"{received // (1024 * 1024)} МБ"
                    set_status(f"Модель / {filename}", progress)
                    last_report = now
        if total_bytes is not None and received != total_bytes:
            raise RuntimeError(f"Файл {filename} скачан не полностью ({received} из {total_bytes} байт).")
    partial.replace(target)


def model_download(model: str) -> None:
    repo = MODEL_REPOS[model]
    target_dir = MODEL_DIR / model
    has_vocabulary = any((target_dir / name).exists() for name in {"vocabulary.txt", "vocabulary.json"})
    if all((target_dir / name).exists() for name in MODEL_REQUIRED_FILES) and has_vocabulary:
        set_status("Whisper-модель", f"{model} уже загружена")
        return
    files = model_file_list(model)
    set_status("Whisper-модель", f"загружается {model} ({len(files)} файлов)")
    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            tasks = [pool.submit(download_model_file, repo, name, target_dir / name) for name in files]
            for task in concurrent.futures.as_completed(tasks):
                task.result()
    except Exception:
        set_status("Whisper-модель", "ошибка")
        raise
    set_status("Whisper-модель", f"{model} загружена")


def download_phase(model: str) -> None:
    global _statuses
    _statuses = {"Python-пакеты": "ожидают загрузки", "Whisper-модель": "ожидает загрузки"}
    stop = threading.Event()
    display = threading.Thread(target=show_statuses, args=(stop,), daemon=True)
    display.start()
    errors: list[BaseException] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(requirements_download), pool.submit(model_download, model)]
        for job in concurrent.futures.as_completed(jobs):
            try:
                job.result()
            except BaseException as exc:
                errors.append(exc)
    stop.set()
    display.join(timeout=2)
    print("Статусы загрузки:")
    with _lock:
        for name, value in _statuses.items():
            print(f"  {name}: {value}")
    if errors:
        raise RuntimeError("\n\n".join(str(error) for error in errors))


def install_packages() -> None:
    print("\nВсе загрузки завершены. Устанавливаю пакеты из локальной папки…")
    result = subprocess.run(
        [
            str(python_executable()),
            "-m",
            "pip",
            "install",
            "--disable-pip-version-check",
            "--no-index",
            "--find-links",
            str(WHEEL_DIR),
            "-r",
            str(REQUIREMENTS_FILE),
        ],
        check=False,
    )
    if result.returncode:
        raise RuntimeError("Установка Python-пакетов завершилась с ошибкой.")
    shutil.rmtree(WHEEL_DIR, ignore_errors=True)


def verify_setup(model: str) -> None:
    print("\nПроверяю установленные компоненты…")
    check_script = (
        "import yt_dlp, faster_whisper, PIL, markdown, reportlab, imageio_ffmpeg; "
        "print('Импорты: OK'); print('FFmpeg:', imageio_ffmpeg.get_ffmpeg_exe())"
    )
    result = subprocess.run([str(python_executable()), "-c", check_script], text=True, check=False)
    model_config = MODEL_DIR / model / "config.json"
    if result.returncode or not model_config.exists():
        raise RuntimeError("Проверка не пройдена: смотри ошибки выше и запусти мастер повторно.")
    SETTINGS_FILE.write_text(
        json.dumps(
            {"default_model": model, "device": "cpu", "compute_type": "int8", "model_dir": str((MODEL_DIR / model).relative_to(ROOT))},
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Мастер настройки YouTube Potroshitel")
    parser.add_argument("--yes", action="store_true", help="Продолжать без вопросов, используя сохранённую модель или small")
    parser.add_argument("--model", choices=sorted(MODEL_REPOS), help="Whisper-модель для установки")
    args = parser.parse_args(argv)
    print("YouTube Potroshitel — мастер установки\n")
    try:
        check_environment()
        settings = {}
        try:
            settings = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            pass
        model = args.model or (settings.get("default_model") if args.yes else None)
        if model not in MODEL_REPOS:
            model = "small" if args.yes else None
        if model is None:
            model = choose_model()
        else:
            print(f"Модель распознавания речи: {model}")
        check_disk_space(model, assume_yes=args.yes)
        check_network(model)
        create_venv()
        print("\nЗагружу параллельно Python-зависимости и выбранную Whisper-модель.")
        print("После проверки загрузок установлю Python-пакеты, включая локальный генератор PDF.")
        if not args.yes and input("Начать настройку? [Y/n]: ").strip().lower() in {"n", "no", "н", "нет"}:
            print("Настройка отменена.")
            return 0
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        download_phase(model)
        install_packages()
        verify_setup(model)
    except KeyboardInterrupt:
        print("\nНастройка прервана. Запусти мастер снова — незавершённые файлы модели будут докачаны.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"\nОшибка настройки: {exc}", file=sys.stderr)
        print("Можно исправить проблему и запустить мастер повторно.", file=sys.stderr)
        return 1

    print("\nНастройка завершена.")
    print(f"Запускай команды так: {python_executable()} yt_potrohitel.py status")
    print("Выбранная модель хранится локально; при обработке не потребуется скачивать её повторно.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
