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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
LINKS_FILE = ROOT / "links.txt"
LESSONS_DIR = ROOT / "lessons"
INDEX_FILE = ROOT / "index.json"


def now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def sync_index(folder: Path) -> None:
    """Maintain a compact root index so the queue is easy to inspect."""
    try:
        number = int(folder.name)
    except ValueError:
        return
    metadata = read_json(folder / "lesson.json", {})
    status = read_json(folder / "status.json", {})
    index = read_json(INDEX_FILE, {"lessons": []})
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
    write_json(INDEX_FILE, index)


def load_links() -> list[str]:
    if not LINKS_FILE.exists():
        LINKS_FILE.write_text("# YouTube-ссылки по одной на строку\n", encoding="utf-8")
    links: list[str] = []
    for line in LINKS_FILE.read_text(encoding="utf-8-sig").splitlines():
        value = line.strip()
        if value and not value.startswith("#"):
            links.append(value)
    return links


def lesson_dir(number: int) -> Path:
    return LESSONS_DIR / f"{number:03d}"


def update_status(folder: Path, state: str, **values: Any) -> dict[str, Any]:
    path = folder / "status.json"
    status = read_json(path, {"stages": {}})
    status["state"] = state
    status["updated_at"] = now_iso()
    status.update(values)
    write_json(path, status)
    sync_index(folder)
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

    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "writesubtitles": True,
        "writeautomaticsub": True,
        "subtitleslangs": ["ru", "ru-*", "en", "en-*"],
        "subtitlesformat": "vtt/best",
        "outtmpl": str(source / "%(id)s.%(ext)s"),
        "ignoreerrors": False,
        "noplaylist": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=force or not metadata)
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

    subtitle_files = sorted(source.glob("*.vtt")) + sorted(source.glob("*.srt"))
    subtitle = subtitle_files[0] if subtitle_files else None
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
    # faster-whisper downloads model weights on first use. This function is only called with --transcribe.
    model = WhisperModel(model_name, device=device, compute_type=compute_type)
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


def process_one(number: int, url: str, args: argparse.Namespace) -> None:
    folder = lesson_dir(number)
    folder.mkdir(parents=True, exist_ok=True)
    status = read_json(folder / "status.json", {"stages": {}})
    if status.get("state") in {"approved", "complete"} and not args.force:
        print(f"{number:03d}: уже одобрен/готов, пропуск")
        return
    update_status(folder, "collecting", error=None)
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
    sync_index(folder)
    print(f"{number:03d}: {metadata.get('title')} — {state}")


def command_process(args: argparse.Namespace) -> int:
    links = load_links()
    if not links:
        print("links.txt пуст. Добавьте ссылки по одной на строку.")
        return 0
    start = max(1, args.start)
    last = min(len(links), start + max(1, args.limit) - 1) if args.limit else len(links)
    failed = 0
    for number in range(start, last + 1):
        try:
            process_one(number, links[number - 1], args)
        except Exception as exc:
            failed += 1
            folder = lesson_dir(number)
            folder.mkdir(parents=True, exist_ok=True)
            update_status(folder, "failed", error=str(exc), traceback=traceback.format_exc()[-5000:])
            print(f"{number:03d}: ошибка: {exc}", file=sys.stderr)
    return 1 if failed else 0


def command_status(_args: argparse.Namespace) -> int:
    links = load_links()
    print(f"Уроков в links.txt: {len(links)}")
    for number in range(1, len(links) + 1):
        folder = lesson_dir(number)
        metadata = read_json(folder / "lesson.json", {})
        status = read_json(folder / "status.json", {})
        print(f"{number:03d}  {status.get('state', 'queued'):20}  {metadata.get('title', links[number - 1])}")
    return 0


def command_approve(args: argparse.Namespace) -> int:
    try:
        number = int(args.lesson)
    except ValueError:
        print("Номер урока должен быть числом, например 001", file=sys.stderr)
        return 2
    folder = lesson_dir(number)
    notes = folder / "notes.md"
    if not notes.exists():
        print(f"Не найден {notes}", file=sys.stderr)
        return 1
    update_status(folder, "approved", approved_at=now_iso(), error=None)
    print(f"Урок {number:03d} одобрен")
    return 0


def command_review(args: argparse.Namespace) -> int:
    try:
        number = int(args.lesson)
    except ValueError:
        print("Номер урока должен быть числом, например 001", file=sys.stderr)
        return 2
    folder = lesson_dir(number)
    if not (folder / "notes.md").exists():
        print(f"Не найден {folder / 'notes.md'}", file=sys.stderr)
        return 1
    update_status(folder, "awaiting_review", notes_updated_at=now_iso(), error=None)
    print(f"Урок {number:03d} отмечен как ожидающий проверки")
    return 0


def markdown_to_html(folder: Path, metadata: dict[str, Any]) -> Path:
    try:
        import markdown
    except ImportError as exc:
        raise RuntimeError("Для PDF установите Markdown: python -m pip install Markdown") from exc
    notes_path = folder / "notes.md"
    if not notes_path.exists():
        raise RuntimeError("Сначала создайте notes.md")
    body = markdown.markdown(notes_path.read_text(encoding="utf-8"), extensions=["tables", "fenced_code", "toc"])
    title = html.escape(str(metadata.get("title") or f"Урок {folder.name}"))
    page = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8"><title>{title}</title>
<style>
@page {{ size: A4; margin: 19mm 17mm 20mm; @bottom-right {{ content: counter(page); color: #64748b; font-size: 9pt; }} }}
body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #18212f; font-size: 11pt; line-height: 1.62; }}
h1,h2,h3 {{ color: #123047; line-height: 1.25; break-after: avoid; }} h1 {{ font-size: 25pt; border-bottom: 2px solid #d6e4ec; padding-bottom: 9pt; }} h2 {{ margin-top: 26pt; font-size: 18pt; }} h3 {{ margin-top: 18pt; font-size: 13pt; }}
p,li {{ orphans: 3; widows: 3; }} a {{ color: #126b8a; text-decoration: none; }} blockquote {{ margin: 14pt 0; padding: 10pt 14pt; background: #f0f6f8; border-left: 3px solid #2b8aa2; color: #435365; }}
pre {{ white-space: pre-wrap; background: #f4f6f8; padding: 10pt; border-radius: 5pt; font-size: 9pt; }} code {{ font-family: Consolas, monospace; }} img {{ max-width: 100%; max-height: 220mm; object-fit: contain; }} table {{ border-collapse: collapse; width: 100%; }} th,td {{ border: 1px solid #d7e0e7; padding: 6pt; vertical-align: top; }} th {{ background: #eef4f7; }}
.lesson-meta {{ color: #64748b; font-size: 9.5pt; margin-bottom: 20pt; }}
</style></head><body><div class="lesson-meta">{title} · Источник: <a href="{html.escape(str(metadata.get('url') or ''))}">YouTube</a></div>{body}</body></html>"""
    html_path = folder / "lesson.html"
    html_path.write_text(page, encoding="utf-8")
    return html_path


def command_export(args: argparse.Namespace) -> int:
    try:
        number = int(args.lesson)
    except ValueError:
        print("Номер урока должен быть числом, например 001", file=sys.stderr)
        return 2
    folder = lesson_dir(number)
    status = read_json(folder / "status.json", {})
    if status.get("state") != "approved":
        print("Сначала проверьте notes.md и выполните команду approve.", file=sys.stderr)
        return 1
    metadata = read_json(folder / "lesson.json", {})
    html_path = markdown_to_html(folder, metadata)
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Для PDF установите Playwright: python -m pip install playwright") from exc
    pdf_path = folder / "lesson.pdf"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.goto(html_path.as_uri(), wait_until="load")
        page.pdf(path=str(pdf_path), format="A4", print_background=True, prefer_css_page_size=True)
        browser.close()
    update_status(folder, "complete", pdf=str(pdf_path.relative_to(ROOT)), completed_at=now_iso())
    print(f"Создан: {pdf_path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Подготовка источников и конспектов уроков YouTube")
    sub = parser.add_subparsers(dest="command", required=True)
    process = sub.add_parser("process", help="Подготовить источники для конспектов")
    process.add_argument("--start", type=int, default=1, help="Номер первого урока")
    process.add_argument("--limit", type=int, default=0, help="Максимум уроков (0 = все)")
    process.add_argument("--force", action="store_true", help="Повторно получить метаданные и субтитры")
    process.add_argument("--transcribe", action="store_true", help="Скачать аудио и распознать, если субтитров нет")
    process.add_argument("--model", default="medium", help="Имя faster-whisper модели; веса загрузятся при первом запуске ASR")
    default_device = "cuda" if platform.system() == "Windows" else "cpu"
    default_compute = "float16" if default_device == "cuda" else "int8"
    process.add_argument("--device", choices=["cuda", "cpu"], default=default_device)
    process.add_argument("--compute-type", default=default_compute)
    process.add_argument("--frames", action="store_true", help="Скачать видео и извлечь кадры на сменах сцен")
    process.add_argument("--scene-threshold", type=float, default=0.30)
    process.set_defaults(func=command_process)
    status = sub.add_parser("status", help="Показать очередь и статусы")
    status.set_defaults(func=command_status)
    approve = sub.add_parser("approve", help="Отметить проверенный notes.md одобренным")
    approve.add_argument("lesson", help="Номер, например 001")
    approve.set_defaults(func=command_approve)
    review = sub.add_parser("review", help="Отметить созданный notes.md как ожидающий проверки")
    review.add_argument("lesson", help="Номер, например 001")
    review.set_defaults(func=command_review)
    export = sub.add_parser("export", help="Собрать одобренный конспект в PDF")
    export.add_argument("lesson", help="Номер, например 001")
    export.set_defaults(func=command_export)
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
