#!/usr/bin/env python3
"""Prepare time-coded source packets for YouTube lesson notes."""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
import traceback
import platform
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote, urljoin, urlparse

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
SETTINGS_FILE = ROOT / ".potrohitel.json"
MODEL_CACHE_DIR = ROOT / ".cache" / "whisper"


class CollectionPaths:
    def __init__(self, name: str) -> None:
        self.name = name
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", name):
            raise ValueError("Имя набора может содержать латинские буквы, цифры, дефис и подчёркивание")
        self.root = DATA_DIR / name
        self.links_file = self.root / "links.txt"
        self.lessons_dir = self.root / "lessons"
        self.index_file = self.root / "index.json"
        self.output_dir = self.root / "output"

    def lesson_dir(self, number: int) -> Path:
        return self.lessons_dir / f"{number:03d}"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def load_settings() -> dict[str, Any]:
    return read_json(SETTINGS_FILE, {})


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def sync_index(folder: Path, index_file: Path) -> None:
    """Maintain the selected collection's compact lesson index."""
    try:
        number = int(folder.name)
    except ValueError:
        return
    metadata = read_json(folder / "lesson.json", {})
    status = read_json(folder / "status.json", {})
    index = read_json(index_file, {"lessons": []})
    entries = {item.get("lesson_number"): item for item in index.get("lessons", [])}
    entries[number] = {
        "lesson_number": number,
        "folder": str(folder.relative_to(ROOT)).replace("\\", "/"),
        "video_id": metadata.get("video_id"),
        "title": metadata.get("title"),
        "url": metadata.get("url"),
        "state": status.get("state", "queued"),
        "updated_at": status.get("updated_at"),
    }
    index["updated_at"] = now_iso()
    index["lessons"] = [entries[key] for key in sorted(entries)]
    write_json(index_file, index)


def load_links(links_file: Path) -> list[str]:
    if not links_file.exists():
        links_file.parent.mkdir(parents=True, exist_ok=True)
        links_file.write_text("# YouTube-ссылки по одной на строку\n", encoding="utf-8")
    links: list[str] = []
    for line in links_file.read_text(encoding="utf-8-sig").splitlines():
        value = line.strip()
        if value and not value.startswith("#"):
            links.append(value)
    return links


def parse_link_lines(text: str) -> list[str]:
    links = [
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    invalid = [link for link in links if urlparse(link).scheme not in {"http", "https"}]
    if invalid:
        preview = ", ".join(invalid[:3])
        raise ValueError(f"Найдены строки без http/https URL: {preview}")
    return list(dict.fromkeys(links))


def update_status(folder: Path, state: str, index_file: Path, **values: Any) -> dict[str, Any]:
    path = folder / "status.json"
    status = read_json(path, {"stages": {}})
    status["state"] = state
    status["updated_at"] = now_iso()
    status.update(values)
    write_json(path, status)
    sync_index(folder, index_file)
    return status


def load_ytdlp():
    try:
        import yt_dlp
    except ImportError as exc:
        raise RuntimeError("Не установлен yt-dlp. Выполните: python -m pip install -r requirements.txt") from exc
    return yt_dlp


def collect_metadata_and_subtitles(url: str, folder: Path, force: bool = False) -> tuple[dict[str, Any], Path | None]:
    yt_dlp = load_ytdlp()
    source = folder / "source"
    source.mkdir(parents=True, exist_ok=True)
    metadata_path = folder / "lesson.json"
    metadata = read_json(metadata_path, {})

    metadata_options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(metadata_options) as ydl:
        info = ydl.extract_info(url, download=False)
        if info is None:
            raise RuntimeError("yt-dlp не вернул информацию о видео")
        if not metadata or force:
            webpage_url = info.get("webpage_url") or url
            metadata = {
                "lesson_number": int(folder.name),
                "video_id": info.get("id"),
                "url": webpage_url,
                "title": info.get("title") or f"Урок {folder.name}",
                "channel": info.get("channel") or info.get("uploader"),
                "duration_seconds": info.get("duration"),
                "upload_date": info.get("upload_date"),
                "language": info.get("language"),
                "created_at": now_iso(),
            }
            write_json(metadata_path, metadata)

    def subtitle_files() -> list[Path]:
        return sorted(source.glob("*.vtt")) + sorted(source.glob("*.srt"))

    def pick_language(paths: list[Path], language: str) -> Path | None:
        for path in paths:
            match = re.search(r"\.([a-z]{2,3}(?:[-_][a-z0-9]+)*)\.(?:vtt|srt)$", path.name, re.IGNORECASE)
            if match and match.group(1).lower().replace("_", "-").split("-")[0] == language:
                return path
        return None

    def download_language(languages: list[str]) -> None:
        subtitle_options = {
            "quiet": True,
            "no_warnings": True,
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": languages,
            "subtitlesformat": "vtt/best",
            "outtmpl": str(source / "%(id)s.%(ext)s"),
            "ignoreerrors": False,
            "noplaylist": True,
        }
        try:
            with yt_dlp.YoutubeDL(subtitle_options) as ydl:
                ydl.extract_info(url, download=True)
        except yt_dlp.utils.DownloadError as exc:
            print(f"Предупреждение: не удалось получить {languages[0]}-субтитры ({exc}).")

    existing = subtitle_files()
    subtitle = pick_language(existing, "ru")
    if force or subtitle is None:
        # Try Russian first even when an older run left only English subtitles behind.
        download_language(["ru", "ru-*"])
        existing = subtitle_files()
        subtitle = pick_language(existing, "ru")

    if subtitle is None:
        subtitle = pick_language(existing, "en")
    if force or subtitle is None:
        download_language(["en", "en-*"])
        existing = subtitle_files()
        subtitle = pick_language(existing, "en")

    if subtitle is None:
        print("Предупреждение: субтитры не удалось получить; продолжу обработку без них.")
    return metadata, subtitle


def timestamp_seconds(value: str) -> float:
    parts = value.replace(",", ".").split(":")
    try:
        numbers = [float(part) for part in parts]
    except ValueError:
        return 0.0
    if len(numbers) == 3:
        return numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    if len(numbers) == 2:
        return numbers[0] * 60 + numbers[1]
    return 0.0


def clean_caption(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\{\\an\d+\}", "", text)
    return html.unescape(text).replace("\ufeff", "").strip()


def parse_subtitles(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8-sig", errors="replace")
    segments: list[dict[str, Any]] = []
    lines = raw.splitlines()
    i = 0
    time_pattern = re.compile(r"(\d{1,2}:\d{2}:\d{2}[.,]\d{3}|\d{2}:\d{2}[.,]\d{3})\s+-->\s+(\d{1,2}:\d{2}:\d{2}[.,]\d{3}|\d{2}:\d{2}[.,]\d{3})")
    while i < len(lines):
        match = time_pattern.search(lines[i])
        if not match:
            i += 1
            continue
        start_text, end_text = match.groups()
        i += 1
        text_lines: list[str] = []
        while i < len(lines) and lines[i].strip():
            line = lines[i].strip()
            if not line.isdigit() and not line.startswith(("NOTE", "STYLE")):
                cleaned = clean_caption(line)
                if cleaned and (not text_lines or cleaned != text_lines[-1]):
                    text_lines.append(cleaned)
            i += 1
        text = " ".join(text_lines).strip()
        if text:
            segments.append({
                "start": timestamp_seconds(start_text),
                "end": timestamp_seconds(end_text),
                "text": text,
                "source": path.name,
            })
    return segments


def download_audio(url: str, source: Path) -> Path:
    yt_dlp = load_ytdlp()
    source.mkdir(parents=True, exist_ok=True)
    template = str(source / "audio.%(ext)s")
    options = {
        "quiet": True,
        "no_warnings": True,
        "format": "bestaudio/best",
        "outtmpl": template,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        ydl.download([url])
    candidates = [p for p in source.glob("audio.*") if p.suffix.lower() not in {".part", ".json"}]
    if not candidates:
        raise RuntimeError("Не найден скачанный аудиофайл")
    return max(candidates, key=lambda p: p.stat().st_size)


def transcribe_audio(audio_path: Path, model_name: str, device: str, compute_type: str) -> list[dict[str, Any]]:
    try:
        from faster_whisper import WhisperModel
    except ImportError as exc:
        raise RuntimeError("Для ASR установите faster-whisper: python -m pip install faster-whisper") from exc
    # Prefer the model fetched by the setup wizard; fall back to faster-whisper's normal download.
    local_model = MODEL_CACHE_DIR / model_name
    model_source = str(local_model) if (local_model / "config.json").exists() else model_name
    model = WhisperModel(model_source, device=device, compute_type=compute_type)
    segments, _info = model.transcribe(str(audio_path), beam_size=5, vad_filter=True)
    return [{"start": float(s.start), "end": float(s.end), "text": s.text.strip(), "source": "faster-whisper"} for s in segments]


def seconds_to_clock(seconds: float) -> str:
    total = max(0, int(seconds))
    return f"{total // 3600:02d}:{(total % 3600) // 60:02d}:{total % 60:02d}"


def make_youtube_link(metadata: dict[str, Any], start: float) -> str:
    base = metadata.get("url") or ""
    video_id = metadata.get("video_id")
    if video_id:
        base = f"https://www.youtube.com/watch?v={quote(str(video_id))}"
    separator = "&" if "?" in base else "?"
    return f"{base}{separator}t={max(0, int(start))}s"


def save_transcript(folder: Path, metadata: dict[str, Any], segments: list[dict[str, Any]]) -> None:
    source = folder / "source"
    write_json(source / "transcript.json", {
        "video_id": metadata.get("video_id"),
        "segments": segments,
    })
    lines = []
    for segment in segments:
        lines.append(f"[{seconds_to_clock(segment['start'])}–{seconds_to_clock(segment['end'])}] {segment['text']}")
    (source / "transcript.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")


def extract_frames(url: str, folder: Path, metadata: dict[str, Any], threshold: float = 0.30) -> list[dict[str, Any]]:
    yt_dlp = load_ytdlp()
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        try:
            import imageio_ffmpeg
            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
        except ImportError:
            ffmpeg = None
    if not ffmpeg:
        raise RuntimeError("Для извлечения кадров установите FFmpeg и добавьте ffmpeg в PATH")
    source = folder / "source"
    frames_dir = folder / "frames"
    source.mkdir(parents=True, exist_ok=True)
    frames_dir.mkdir(parents=True, exist_ok=True)
    video_path = source / "video.mp4"
    if not video_path.exists():
        options = {
            "quiet": True,
            "no_warnings": True,
            "format": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
            "merge_output_format": "mp4",
            "outtmpl": str(source / "video.%(ext)s"),
            "noplaylist": True,
        }
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.download([url])
        videos = [p for p in source.glob("video.*") if p.suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}]
        if not videos:
            raise RuntimeError("Не найден скачанный видеоролик")
        video_path = videos[0]

    for old in frames_dir.glob("scene-*.jpg"):
        old.unlink()
    output_template = frames_dir / "scene-%05d.jpg"
    vf = f"select='gt(scene,{threshold})',showinfo"
    command = [ffmpeg, "-hide_banner", "-i", str(video_path), "-vf", vf, "-vsync", "vfr", "-q:v", "3", str(output_template)]
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise RuntimeError("FFmpeg не смог извлечь кадры: " + (result.stderr[-1200:] or "неизвестная ошибка"))

    times = [float(x) for x in re.findall(r"pts_time:([0-9]+(?:\.[0-9]+)?)", result.stderr)]
    images = sorted(frames_dir.glob("scene-*.jpg"))
    records = []
    for index, image in enumerate(images):
        seconds = times[index] if index < len(times) else 0.0
        records.append({
            "file": image.name,
            "seconds": seconds,
            "timestamp": seconds_to_clock(seconds),
            "source_url": make_youtube_link(metadata, seconds),
        })
    write_json(frames_dir / "frames.json", {"threshold": threshold, "frames": records})
    create_contact_sheet(frames_dir, images, records)
    return records


def create_contact_sheet(frames_dir: Path, images: list[Path], records: list[dict[str, Any]]) -> None:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return
    if not images:
        return
    columns = 3
    cell_w, cell_h = 400, 250
    rows = (len(images) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * cell_w, rows * cell_h), "white")
    draw = ImageDraw.Draw(sheet)
    for index, (path, record) in enumerate(zip(images, records)):
        with Image.open(path) as image:
            image = image.convert("RGB")
            image.thumbnail((cell_w - 12, cell_h - 42))
            x = (index % columns) * cell_w + (cell_w - image.width) // 2
            y = (index // columns) * cell_h + 5
            sheet.paste(image, (x, y))
        label = f"{record['timestamp']}  {record['file']}"
        draw.text(((index % columns) * cell_w + 8, (index // columns) * cell_h + cell_h - 30), label, fill="black")
    sheet.save(frames_dir / "contact-sheet.jpg", quality=88)


def write_analysis_packet(folder: Path, metadata: dict[str, Any], segments: list[dict[str, Any]], frames: list[dict[str, Any]]) -> None:
    packet: list[str] = [
        f"# Материалы урока {int(folder.name):03d}",
        "",
        f"- **Название:** {metadata.get('title', 'Без названия')}",
        f"- **Канал:** {metadata.get('channel') or 'Неизвестно'}",
        f"- **Длительность:** {seconds_to_clock(float(metadata.get('duration_seconds') or 0))}",
        f"- **Видео:** {metadata.get('url', '')}",
        "",
        "## Указатели на кадры",
        "",
    ]
    if frames:
        for frame in frames:
            packet.append(f"- `{frame['timestamp']}` — `frames/{frame['file']}` · [Открыть момент]({frame['source_url']})")
    else:
        packet.append("Кадры не извлекались. При необходимости запустите обработку с `--frames`.")
    packet.extend(["", "## Транскрипт с таймкодами", ""])
    if segments:
        for segment in segments:
            start = float(segment.get("start", 0))
            end = float(segment.get("end", start))
            link = make_youtube_link(metadata, start)
            packet.append(f"### {seconds_to_clock(start)}–{seconds_to_clock(end)} · [Открыть фрагмент]({link})")
            packet.append("")
            packet.append(str(segment.get("text", "")).strip())
            packet.append("")
    else:
        packet.append("Расшифровка пока отсутствует.")
    (folder / "analysis_input.md").write_text("\n".join(packet).rstrip() + "\n", encoding="utf-8")


def process_one(number: int, url: str, args: argparse.Namespace, collection: CollectionPaths) -> None:
    folder = collection.lesson_dir(number)
    folder.mkdir(parents=True, exist_ok=True)
    status = read_json(folder / "status.json", {"stages": {}})
    if status.get("state") in {"approved", "complete"} and not args.force:
        print(f"{number:03d}: уже одобрен/готов, пропуск")
        return
    update_status(folder, "collecting", index_file=collection.index_file, error=None)
    metadata, subtitle_path = collect_metadata_and_subtitles(url, folder, force=args.force)
    segments: list[dict[str, Any]] = []
    if subtitle_path:
        segments = parse_subtitles(subtitle_path)
        if segments:
            save_transcript(folder, metadata, segments)
            status = read_json(folder / "status.json", {"stages": {}})
            status.setdefault("stages", {})["transcript"] = {"status": "complete", "method": f"subtitle:{subtitle_path.name}", "updated_at": now_iso()}
            write_json(folder / "status.json", status)

    transcript_path = folder / "source" / "transcript.json"
    if not segments and transcript_path.exists() and not args.force:
        segments = read_json(transcript_path, {}).get("segments", [])

    if not segments and args.transcribe:
        audio = download_audio(url, folder / "source")
        segments = transcribe_audio(audio, args.model, args.device, args.compute_type)
        save_transcript(folder, metadata, segments)
        status = read_json(folder / "status.json", {"stages": {}})
        status.setdefault("stages", {})["transcript"] = {"status": "complete", "method": f"faster-whisper:{args.model}", "updated_at": now_iso()}
        write_json(folder / "status.json", status)

    frames: list[dict[str, Any]] = []
    frame_index = folder / "frames" / "frames.json"
    if args.frames:
        frames = extract_frames(url, folder, metadata, args.scene_threshold)
        status = read_json(folder / "status.json", {"stages": {}})
        status.setdefault("stages", {})["frames"] = {"status": "complete", "count": len(frames), "updated_at": now_iso()}
        write_json(folder / "status.json", status)
    elif frame_index.exists():
        frames = read_json(frame_index, {}).get("frames", [])

    write_analysis_packet(folder, metadata, segments, frames)
    state = "ready_for_notes" if segments else "needs_transcription"
    status = read_json(folder / "status.json", {"stages": {}})
    status["stages"] = status.get("stages", {})
    status["stages"]["metadata"] = {"status": "complete", "updated_at": now_iso()}
    status["stages"]["subtitles"] = {"status": "found" if subtitle_path else "not_found", "file": subtitle_path.name if subtitle_path else None, "updated_at": now_iso()}
    status["stages"]["analysis_packet"] = {"status": "complete", "updated_at": now_iso()}
    status["state"] = state
    status["error"] = None
    status["updated_at"] = now_iso()
    write_json(folder / "status.json", status)
    sync_index(folder, collection.index_file)
    print(f"{number:03d}: {metadata.get('title')} — {state}")


def command_process(args: argparse.Namespace) -> int:
    collection = CollectionPaths(args.set_name)
    links = load_links(collection.links_file)
    if not links:
        print(f"{collection.links_file.relative_to(ROOT)} пуст. Добавьте ссылки по одной на строку.")
        return 0
    start = max(1, args.start)
    last = min(len(links), start + max(1, args.limit) - 1) if args.limit else len(links)
    failed = 0
    for number in range(start, last + 1):
        try:
            process_one(number, links[number - 1], args, collection)
        except Exception as exc:
            failed += 1
            folder = collection.lesson_dir(number)
            folder.mkdir(parents=True, exist_ok=True)
            update_status(folder, "failed", index_file=collection.index_file, error=str(exc), traceback=traceback.format_exc()[-5000:])
            print(f"{number:03d}: ошибка: {exc}", file=sys.stderr)
    return 1 if failed else 0


def command_status(_args: argparse.Namespace) -> int:
    collection = CollectionPaths(_args.set_name)
    links = load_links(collection.links_file)
    print(f"Набор {collection.name}: уроков в links.txt: {len(links)}")
    for number in range(1, len(links) + 1):
        folder = collection.lesson_dir(number)
        metadata = read_json(folder / "lesson.json", {})
        status = read_json(folder / "status.json", {})
        print(f"{number:03d}  {status.get('state', 'queued'):20}  {metadata.get('title', links[number - 1])}")
    return 0


def command_collection(args: argparse.Namespace) -> int:
    if args.collection_action == "list":
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        names = sorted(path.name for path in DATA_DIR.iterdir() if path.is_dir() and (path / "links.txt").exists())
        if not names:
            print("Наборов пока нет. Создай первый: python yt_potrohitel.py collection create <имя>")
            return 0
        print("Наборы ссылок:")
        for name in names:
            print(f"  {name}")
        return 0

    if args.collection_action == "import":
        try:
            collection = CollectionPaths(args.name)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        source_file = Path(args.source_file).expanduser()
        if not source_file.is_absolute():
            source_file = Path.cwd() / source_file
        if not source_file.is_file():
            print(f"Не найден файл со ссылками: {source_file}", file=sys.stderr)
            return 2
        try:
            incoming_text = source_file.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError) as exc:
            print(f"Не удалось прочитать файл со ссылками: {exc}", file=sys.stderr)
            return 2
        try:
            incoming = parse_link_lines(incoming_text)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        if not incoming:
            print("В файле не найдено ссылок.", file=sys.stderr)
            return 2
        current = []
        if collection.links_file.exists():
            current = load_links(collection.links_file)
        if current and not (args.append or args.replace):
            print(f"В наборе {args.name} уже есть ссылки. Используй --append или --replace.", file=sys.stderr)
            return 2
        if args.append:
            known = set(current)
            merged = list(current)
            for link in incoming:
                if link not in known:
                    merged.append(link)
                    known.add(link)
        else:
            merged = incoming
        collection.root.mkdir(parents=True, exist_ok=True)
        collection.lessons_dir.mkdir(parents=True, exist_ok=True)
        collection.links_file.write_text("# YouTube-ссылки по одной на строку\n" + "\n".join(merged) + "\n", encoding="utf-8")
        action = "Добавлено" if args.append else "Импортировано"
        count = len(merged) - len(current) if args.append else len(merged)
        print(f"{action} ссылок: {count}")
        print(f"Набор: {collection.name} · файл: {collection.links_file.relative_to(ROOT)}")
        return 0

    if args.collection_action == "add":
        try:
            collection = CollectionPaths(args.name)
            incoming = parse_link_lines("\n".join(args.links))
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        current = load_links(collection.links_file) if collection.links_file.exists() else []
        known = set(current)
        merged = list(current)
        for link in incoming:
            if link not in known:
                merged.append(link)
                known.add(link)
        collection.root.mkdir(parents=True, exist_ok=True)
        collection.lessons_dir.mkdir(parents=True, exist_ok=True)
        collection.links_file.write_text("# YouTube-ссылки по одной на строку\n" + "\n".join(merged) + "\n", encoding="utf-8")
        added = len(merged) - len(current)
        action = "Добавлено" if added else "Новых ссылок нет"
        print(f"{action}: {added} · всего в наборе: {len(merged)}")
        print(f"Набор: {collection.name} · файл: {collection.links_file.relative_to(ROOT)}")
        return 0

    try:
        collection = CollectionPaths(args.name)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if collection.root.exists():
        print(f"Набор уже существует: {collection.root}", file=sys.stderr)
        return 2
    collection.root.mkdir(parents=True, exist_ok=True)
    collection.lessons_dir.mkdir(parents=True, exist_ok=True)
    collection.links_file.write_text("# YouTube-ссылки по одной на строку\n", encoding="utf-8")
    print(f"Создан набор «{collection.name}»: {collection.links_file.relative_to(ROOT)}")
    print("Добавь ссылки через `collection add` или `collection import`, затем запусти `process --set " + collection.name + "`.")
    return 0


def command_approve(args: argparse.Namespace) -> int:
    try:
        number = int(args.lesson)
    except ValueError:
        print("Номер урока должен быть числом, например 001", file=sys.stderr)
        return 2
    collection = CollectionPaths(args.set_name)
    folder = collection.lesson_dir(number)
    notes = folder / "notes.md"
    if not notes.exists():
        print(f"Не найден {notes}", file=sys.stderr)
        return 1
    update_status(folder, "approved", index_file=collection.index_file, approved_at=now_iso(), error=None)
    print(f"Урок {number:03d} одобрен")
    return 0


def command_review(args: argparse.Namespace) -> int:
    try:
        number = int(args.lesson)
    except ValueError:
        print("Номер урока должен быть числом, например 001", file=sys.stderr)
        return 2
    collection = CollectionPaths(args.set_name)
    folder = collection.lesson_dir(number)
    if not (folder / "notes.md").exists():
        print(f"Не найден {folder / 'notes.md'}", file=sys.stderr)
        return 1
    update_status(folder, "awaiting_review", index_file=collection.index_file, notes_updated_at=now_iso(), error=None)
    print(f"Урок {number:03d} отмечен как ожидающий проверки")
    return 0


def local_chat_request(base_url: str, model: str | None, messages: list[dict[str, str]], api_key: str | None) -> tuple[str, str]:
    base = base_url.rstrip("/") + "/"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    if not model:
        models_request = urllib.request.Request(urljoin(base, "models"), headers=headers)
        try:
            with urllib.request.urlopen(models_request, timeout=15) as response:
                model_data = json.load(response)
            model = str(model_data["data"][0]["id"])
        except (urllib.error.URLError, TimeoutError, KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Не удалось определить модель через {base}models; укажи --model явно. Причина: {exc}") from exc

    request_body = json.dumps({
        "model": model,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": 3500,
    }).encode("utf-8")
    request = urllib.request.Request(base + "chat/completions", data=request_body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=600) as response:
            result = json.load(response)
    except urllib.error.HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")[-2000:]
        raise RuntimeError(f"Локальный сервер вернул HTTP {exc.code}: {details}") from exc
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Не удалось получить ответ от локальной модели: {exc}") from exc

    try:
        choice = result["choices"][0]
        content = choice["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError("Ответ локальной модели не содержит choices[0].message.content") from exc
    if choice.get("finish_reason") == "length":
        raise RuntimeError("Ответ оборван лимитом модели; уменьши --chunk-chars или увеличь лимит ответа в локальном сервере")
    if isinstance(content, list):
        content = "\n".join(str(part.get("text", "")) for part in content if isinstance(part, dict))
    content = str(content).strip()
    if not content:
        raise RuntimeError("Локальная модель вернула пустой ответ")
    if content.startswith("```markdown"):
        content = content[len("```markdown"):].strip()
    elif content.startswith("```"):
        content = content[3:].strip()
    if content.endswith("```"):
        content = content[:-3].strip()
    return content, model


def transcript_chunks(analysis_input: str, max_chars: int) -> tuple[str, list[str]]:
    marker = "## Транскрипт с таймкодами"
    marker_index = analysis_input.find(marker)
    if marker_index < 0:
        raise RuntimeError("В analysis_input.md не найден раздел транскрипта")
    context = analysis_input[:marker_index].strip()
    transcript = analysis_input[marker_index + len(marker):].strip()
    blocks = [block.strip() for block in re.split(r"(?=^### )", transcript, flags=re.MULTILINE) if block.strip()]
    if not blocks:
        raise RuntimeError("В analysis_input.md нет фрагментов транскрипта")
    chunks: list[str] = []
    current: list[str] = []
    current_size = 0
    for block in blocks:
        if current and current_size + len(block) + 2 > max_chars:
            chunks.append("\n\n".join(current))
            current = []
            current_size = 0
        current.append(block)
        current_size += len(block) + 2
    if current:
        chunks.append("\n\n".join(current))
    return context, chunks


def draft_notes_for_lesson(number: int, collection: CollectionPaths, args: argparse.Namespace) -> str:
    folder = collection.lesson_dir(number)
    input_path = folder / "analysis_input.md"
    notes_path = folder / "notes.md"
    if not input_path.exists():
        return "нет analysis_input.md, пропуск"
    if notes_path.exists() and not args.force:
        return "уже есть notes.md, пропуск (для перезаписи используй --force)"

    analysis_input = input_path.read_text(encoding="utf-8")
    context, chunks = transcript_chunks(analysis_input, args.chunk_chars)
    instructions_path = ROOT / "PROCESSING_PROMPT.md"
    instructions = instructions_path.read_text(encoding="utf-8")
    api_key = os.environ.get("POTROHITEL_LLM_API_KEY")
    summaries: list[str] = []
    model_used: str | None = args.model
    total_chunks = len(chunks)

    for index, chunk in enumerate(chunks, start=1):
        print(f"{number:03d}: локальная модель, фрагмент {index}/{total_chunks}", flush=True)
        user_content = (
            f"Подготовь компактный, но содержательный черновой конспект только по этому фрагменту урока "
            f"{number:03d}. Сохраняй таймкоды и URL источников буквально. Не делай общий вывод за весь урок.\n\n"
            f"Данные урока и указатели на кадры (сами изображения модели не передаются; не описывай их содержимое):\n{context}\n\n"
            f"Фрагмент транскрипта:\n{chunk}"
        )
        summary, model_used = local_chat_request(
            args.base_url,
            model_used,
            [{"role": "system", "content": instructions}, {"role": "user", "content": user_content}],
            api_key,
        )
        summaries.append(summary)

    if len(summaries) == 1:
        notes = summaries[0]
    else:
        merge_prompt = (
            f"Собери из черновиков единый связный конспект урока {number:03d} на русском языке. "
            "Убери повторы, сохрани все уникальные важные темы, примеры и ссылки с таймкодами. "
            "Не добавляй сведения, отсутствующие в черновиках. Сами изображения модели не передавались: "
            "не описывай кадры по именам файлов и оставь спорные визуальные моменты для ручной проверки. "
            "Верни только Markdown конспекта."
        )
        notes, model_used = local_chat_request(
            args.base_url,
            model_used,
            [
                {"role": "system", "content": instructions},
                {"role": "user", "content": f"Контекст урока:\n{context}\n\nЧерновики по фрагментам:\n\n" + "\n\n---\n\n".join(summaries) + "\n\n" + merge_prompt},
            ],
            api_key,
        )

    notes_path.write_text(notes.rstrip() + "\n", encoding="utf-8")
    status = update_status(
        folder,
        "awaiting_review",
        index_file=collection.index_file,
        notes_updated_at=now_iso(),
        notes_provider="openai-compatible-local",
        notes_model=model_used,
        notes_base_url=args.base_url,
        error=None,
    )
    status.setdefault("stages", {})["notes"] = {
        "status": "complete",
        "provider": "openai-compatible-local",
        "model": model_used,
        "updated_at": now_iso(),
    }
    write_json(folder / "status.json", status)
    sync_index(folder, collection.index_file)
    return f"черновик создан ({model_used}, {total_chunks} фрагм.)"


def command_draft_notes(args: argparse.Namespace) -> int:
    if args.chunk_chars < 1000:
        print("--chunk-chars должен быть не меньше 1000.", file=sys.stderr)
        return 2
    collection = CollectionPaths(args.set_name)
    links = load_links(collection.links_file)
    if not links:
        print(f"В {collection.links_file.relative_to(ROOT)} нет ссылок.", file=sys.stderr)
        return 2
    start = max(1, args.start)
    end = min(len(links), start + max(1, args.limit) - 1) if args.limit else len(links)
    failed = 0
    for number in range(start, end + 1):
        try:
            result = draft_notes_for_lesson(number, collection, args)
            print(f"{number:03d}: {result}")
        except Exception as exc:
            failed += 1
            print(f"{number:03d}: ошибка подготовки конспекта: {exc}", file=sys.stderr)
    if failed:
        print(f"Ошибок локальной генерации: {failed}", file=sys.stderr)
        return 1
    return 0


def export_lesson_pdf(number: int, collection: CollectionPaths) -> None:
    folder = collection.lesson_dir(number)
    status = read_json(folder / "status.json", {})
    if status.get("state") != "approved":
        raise RuntimeError("урок не одобрен для экспорта")
    metadata = read_json(folder / "lesson.json", {})
    notes_path = folder / "notes.md"
    if not notes_path.exists():
        raise RuntimeError("Сначала создайте notes.md")
    try:
        from pdf_export import create_pdf
    except ImportError as exc:
        raise RuntimeError("Для PDF установите ReportLab: запусти мастер настройки проекта.") from exc
    title = str(metadata.get("title") or f"Урок {number:03d}")
    safe_title = re.sub(r"[^\w.-]+", "_", title, flags=re.UNICODE).strip("._-")[:80] or f"Урок_{number:03d}"
    collection.output_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = collection.output_dir / f"{number:03d}_{safe_title}.pdf"
    try:
        create_pdf(
            notes_path.read_text(encoding="utf-8"),
            pdf_path,
            title,
            str(metadata.get("url") or ""),
            folder,
        )
    except ImportError as exc:
        raise RuntimeError("Для PDF установите ReportLab: запусти мастер настройки проекта.") from exc
    update_status(folder, "complete", index_file=collection.index_file, pdf=str(pdf_path.relative_to(ROOT)), completed_at=now_iso())
    print(f"Создан: {pdf_path}")


def command_export(args: argparse.Namespace) -> int:
    collection = CollectionPaths(args.set_name)
    if args.all_lessons:
        if args.lesson is not None:
            print("Не указывай номер урока вместе с --all.", file=sys.stderr)
            return 2
        links = load_links(collection.links_file)
        if not links:
            print(f"В {collection.links_file.relative_to(ROOT)} нет ссылок.", file=sys.stderr)
            return 2
        numbers = [
            number for number in range(1, len(links) + 1)
            if read_json(collection.lesson_dir(number) / "status.json", {}).get("state") == "approved"
        ]
        if not numbers:
            print("Нет одобренных уроков для экспорта.")
            return 0
        skipped = len(links) - len(numbers)
        if skipped:
            print(f"Пропускаю неодобренные уроки: {skipped}")
    else:
        try:
            if args.lesson is None:
                raise ValueError
            numbers = [int(args.lesson)]
        except ValueError:
            print("Укажи номер урока или используй --all.", file=sys.stderr)
            return 2

    failed = 0
    for number in numbers:
        try:
            export_lesson_pdf(number, collection)
        except Exception as exc:
            failed += 1
            print(f"{number:03d}: PDF не создан: {exc}", file=sys.stderr)
    if failed:
        print(f"Не удалось экспортировать уроков: {failed}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Подготовка источников и конспектов уроков YouTube")
    sub = parser.add_subparsers(dest="command", required=True)
    process = sub.add_parser("process", help="Подготовить источники для конспектов")
    process.add_argument("--set", dest="set_name", required=True, help="Набор ссылок из data/<имя>/")
    process.add_argument("--start", type=int, default=1, help="Номер первого урока")
    process.add_argument("--limit", type=int, default=0, help="Максимум уроков (0 = все)")
    process.add_argument("--force", action="store_true", help="Повторно получить метаданные и субтитры")
    process.add_argument("--transcribe", action="store_true", help="Скачать аудио и распознать, если субтитров нет")
    settings = load_settings()
    process.add_argument("--model", default=settings.get("default_model", "medium"), help="Имя модели; мастер сохраняет выбранную модель локально")
    default_device = settings.get("device") or ("cuda" if platform.system() == "Windows" else "cpu")
    default_compute = settings.get("compute_type") or ("float16" if default_device == "cuda" else "int8")
    process.add_argument("--device", choices=["cuda", "cpu"], default=default_device)
    process.add_argument("--compute-type", default=default_compute)
    process.add_argument("--frames", action="store_true", help="Скачать видео и извлечь кадры на сменах сцен")
    process.add_argument("--scene-threshold", type=float, default=0.30)
    process.set_defaults(func=command_process)
    draft_notes = sub.add_parser("draft-notes", help="Создать черновики notes.md локальной LLM через OpenAI-совместимый API")
    draft_notes.add_argument("--set", dest="set_name", required=True, help="Набор ссылок для обработки")
    draft_notes.add_argument("--base-url", default=settings.get("notes_base_url", "http://127.0.0.1:1234/v1"), help="Базовый URL локального API")
    draft_notes.add_argument("--model", default=settings.get("notes_model"), help="ID модели; если не указан, берётся первая из /models")
    draft_notes.add_argument("--start", type=int, default=1, help="Номер первого урока")
    draft_notes.add_argument("--limit", type=int, default=0, help="Максимум уроков (0 = все)")
    draft_notes.add_argument("--chunk-chars", type=int, default=16000, help="Приблизительный размер фрагмента транскрипта")
    draft_notes.add_argument("--force", action="store_true", help="Перезаписать существующие notes.md")
    draft_notes.set_defaults(func=command_draft_notes)
    status = sub.add_parser("status", help="Показать очередь и статусы")
    status.add_argument("--set", dest="set_name", required=True, help="Показать очередь указанного набора")
    status.set_defaults(func=command_status)
    approve = sub.add_parser("approve", help="Отметить проверенный notes.md одобренным")
    approve.add_argument("lesson", help="Номер, например 001")
    approve.add_argument("--set", dest="set_name", required=True, help="Набор, в котором находится урок")
    approve.set_defaults(func=command_approve)
    review = sub.add_parser("review", help="Отметить созданный notes.md как ожидающий проверки")
    review.add_argument("lesson", help="Номер, например 001")
    review.add_argument("--set", dest="set_name", required=True, help="Набор, в котором находится урок")
    review.set_defaults(func=command_review)
    export = sub.add_parser("export", help="Собрать одобренный конспект в PDF")
    export.add_argument("lesson", nargs="?", help="Номер, например 001; можно опустить с --all")
    export.add_argument("--set", dest="set_name", required=True, help="Набор, в котором находится урок")
    export.add_argument("--all", dest="all_lessons", action="store_true", help="Экспортировать все одобренные уроки набора")
    export.set_defaults(func=command_export)
    collection = sub.add_parser("collection", help="Создать или показать наборы ссылок")
    collection_sub = collection.add_subparsers(dest="collection_action", required=True)
    collection_create = collection_sub.add_parser("create", help="Создать набор ссылок")
    collection_create.add_argument("name", help="Латинское имя папки, например programming")
    collection_create.set_defaults(func=command_collection)
    collection_list = collection_sub.add_parser("list", help="Показать созданные наборы")
    collection_list.set_defaults(func=command_collection)
    collection_import = collection_sub.add_parser("import", help="Импортировать файл со ссылками в набор")
    collection_import.add_argument("name", help="Имя набора, например go")
    collection_import.add_argument("source_file", help="Путь к загруженному файлу со ссылками")
    import_mode = collection_import.add_mutually_exclusive_group()
    import_mode.add_argument("--append", action="store_true", help="Добавить новые ссылки к существующим, без дублей")
    import_mode.add_argument("--replace", action="store_true", help="Заменить список ссылок в наборе")
    collection_import.set_defaults(func=command_collection)
    collection_add = collection_sub.add_parser("add", help="Добавить ссылки, переданные текстом, в набор")
    collection_add.add_argument("name", help="Имя набора, например go")
    collection_add.add_argument("links", nargs="+", help="Одна или несколько http/https-ссылок на YouTube")
    collection_add.set_defaults(func=command_collection)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
