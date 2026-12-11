"""Automated highlight clipper for raw gameplay recordings using FFmpeg and Gemini."""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import uuid
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import APIError
from pydantic import BaseModel, Field

PROJECT_DIR = Path(__file__).resolve().parent

ANALYSIS_PROMPT_TEMPLATE = """You are an expert gaming video editor reviewing raw gameplay footage of {game_name}. There is NO microphone commentary—rely strictly on visual action, HUD changes, and in-game audio cues.

Watch the entire video carefully and identify the best standalone highlight clips (typically 10 to 45 seconds each).

Prioritize moments with:
- Visual peaks: clean parries, dodges, finishers, multi-kills, boss phase transitions, clutch survivals at low health, cinematic vistas/set-pieces, or funny physics glitches.
- Audio peaks: sword clashes, hit-marker chimes, explosions, dramatic music swells, or sudden silence right before a big strike.

Rules:
- Use exact MM:SS timestamps matching the video timeline.
- Skip menus, inventory management, pause screens, loading screens, and uneventful traversal.
- Start each clip slightly before the setup of the play (not mid-swing) and end right after the payoff settles.
- Score each clip strictly from 1 to 10 (only give 8+ to moments worth sharing on YouTube/Discord).
- If nothing notable happens in the recording, return an empty list."""


class HighlightClip(BaseModel):
    """Structured highlight clip returned by Gemini."""

    start_time: str = Field(description='Clip start timestamp in "MM:SS" format.')
    end_time: str = Field(description='Clip end timestamp in "MM:SS" format.')
    title: str = Field(description="Short filesystem-safe slug describing the moment.")
    event_type: str = Field(description="Category of gameplay moment (e.g. parry, finisher, boss_phase, vista).")
    reason: str = Field(description="Brief explanation of the visual/audio cues that make this a highlight.")
    hype_score: int = Field(ge=1, le=10, description="Strict highlight score from 1 to 10.")


@dataclass
class PreparedSegment:
    """Padded and potentially merged clip segment ready for FFmpeg cutting."""

    start_sec: float
    end_sec: float
    title: str
    event_type: str
    reason: str
    hype_score: int
    source_clips: list[dict[str, Any]]
    output_file: str | None = None


def parse_timestamp(ts: str) -> float:
    """Parse an MM:SS or HH:MM:SS timestamp string into total seconds."""
    cleaned = ts.strip()
    parts = cleaned.split(":")
    if len(parts) == 2:
        minutes, seconds = parts
        return int(minutes) * 60 + float(seconds)
    if len(parts) == 3:
        hours, minutes, seconds = parts
        return int(hours) * 3600 + int(minutes) * 60 + float(seconds)
    raise ValueError(f"Unsupported timestamp format: {ts!r}")


def format_ffmpeg_timestamp(seconds: float) -> str:
    """Format seconds into HH:MM:SS.mmm for FFmpeg."""
    total_ms = max(0, round(seconds * 1000))
    hours, rem_ms = divmod(total_ms, 3_600_000)
    minutes, rem_ms = divmod(rem_ms, 60_000)
    secs, ms = divmod(rem_ms, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def format_mmss(seconds: float) -> str:
    """Format seconds into MM:SS for reporting."""
    total_secs = max(0, int(round(seconds)))
    minutes, secs = divmod(total_secs, 60)
    return f"{minutes:02d}:{secs:02d}"


def slugify(text: str, max_len: int = 48) -> str:
    """Convert text into a lowercase filesystem-safe slug."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or "clip"


def get_video_duration(video_path: Path) -> float | None:
    """Return video duration in seconds via ffprobe, or None if unavailable."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(video_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        return None
    try:
        return float(result.stdout.strip())
    except ValueError:
        return None


def create_proxy_video(input_video: Path, proxy_path: Path) -> None:
    """Stage 1: Build a lightweight 480p 2fps H.264/AAC mono proxy, trying CUDA decode first."""
    proxy_path.parent.mkdir(parents=True, exist_ok=True)

    common_output_args = [
        "-vf",
        "scale=-2:480,fps=2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "28",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ac",
        "1",
        "-b:a",
        "64k",
        "-movflags",
        "+faststart",
        str(proxy_path),
    ]

    cuda_cmd = ["ffmpeg", "-y", "-hwaccel", "cuda", "-i", str(input_video), *common_output_args]
    print("[Stage 1/4] Creating 480p 2fps proxy (trying CUDA hwaccel)...", file=sys.stderr)
    cuda_res = subprocess.run(cuda_cmd, capture_output=True, text=True)
    if cuda_res.returncode == 0 and proxy_path.exists() and proxy_path.stat().st_size > 0:
        size_mb = proxy_path.stat().st_size / (1024 * 1024)
        print(f"[Stage 1/4] Proxy ready via CUDA ({size_mb:.2f} MB): {proxy_path.name}", file=sys.stderr)
        return

    print("[Stage 1/4] CUDA decode failed; falling back to CPU decoding...", file=sys.stderr)
    cpu_cmd = ["ffmpeg", "-y", "-i", str(input_video), *common_output_args]
    cpu_res = subprocess.run(cpu_cmd, capture_output=True, text=True)
    if cpu_res.returncode != 0 or not proxy_path.exists():
        raise RuntimeError(
            "FFmpeg failed to create proxy video.\n"
            f"CUDA stderr:\n{cuda_res.stderr.strip()}\n"
            f"CPU stderr:\n{cpu_res.stderr.strip()}"
        )

    size_mb = proxy_path.stat().st_size / (1024 * 1024)
    print(f"[Stage 1/4] Proxy ready via CPU ({size_mb:.2f} MB): {proxy_path.name}", file=sys.stderr)


def get_file_state_name(file_obj: Any) -> str:
    """Normalize Gemini File state enum or string to an uppercase state name."""
    state = getattr(file_obj, "state", None)
    if state is None:
        return "UNKNOWN"
    name = getattr(state, "name", None)
    if isinstance(name, str):
        return name.upper()
    return str(state).split(".")[-1].upper()


def upload_and_wait_active(client: genai.Client, proxy_path: Path, poll_interval: int = 3) -> Any:
    """Stage 2: Upload the proxy to Gemini Files API and poll until ACTIVE."""
    print("[Stage 2/4] Uploading proxy to Gemini Files API...", file=sys.stderr)
    uploaded_file = client.files.upload(file=str(proxy_path))
    print(f"[Stage 2/4] Uploaded as {uploaded_file.name}. Waiting for ACTIVE state...", file=sys.stderr)

    while True:
        current = client.files.get(name=uploaded_file.name)
        state_name = get_file_state_name(current)
        if state_name == "ACTIVE":
            print(f"[Stage 2/4] File {uploaded_file.name} is ACTIVE.", file=sys.stderr)
            return current
        if state_name == "FAILED":
            error_info = getattr(current, "error", None)
            raise RuntimeError(f"Gemini file processing failed for {uploaded_file.name}: {error_info}")
        print(f"[Stage 2/4] Current state: {state_name}. Polling again in {poll_interval}s...", file=sys.stderr)
        time.sleep(poll_interval)


def is_rate_limit_error(exc: Exception) -> bool:
    """Return True if an exception represents an HTTP 429 / quota rate-limit error."""
    if isinstance(exc, APIError) and getattr(exc, "code", None) == 429:
        return True
    msg = str(exc).upper()
    return "429" in msg or "RESOURCE_EXHAUSTED" in msg or "RATE LIMIT" in msg


def analyze_video_with_retry(
    client: genai.Client,
    uploaded_file: Any,
    model_name: str,
    game_name: str | None,
    max_retries: int = 5,
) -> list[HighlightClip]:
    """Stage 3: Analyze uploaded gameplay video with Gemini using structured output."""
    resolved_game = game_name.strip() if game_name and game_name.strip() else "this video game"
    prompt = ANALYSIS_PROMPT_TEMPLATE.format(game_name=resolved_game)

    print(f"[Stage 3/4] Analyzing gameplay with model '{model_name}'...", file=sys.stderr)
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=list[HighlightClip],
    )

    delay = 4.0
    last_exc: Exception | None = None
    for attempt in range(1, max_retries + 1):
        try:
            # Video file MUST come before the text prompt.
            response = client.models.generate_content(
                model=model_name,
                contents=[uploaded_file, prompt],
                config=config,
            )
            if response.parsed is not None:
                return list(response.parsed)
            raw_text = (response.text or "[]").strip()
            payload = json.loads(raw_text)
            return [HighlightClip.model_validate(item) for item in payload]
        except Exception as exc:
            last_exc = exc
            if is_rate_limit_error(exc) and attempt < max_retries:
                print(
                    f"[Stage 3/4] Rate limited (HTTP 429). Retrying in {delay:.0f}s "
                    f"(attempt {attempt}/{max_retries})...",
                    file=sys.stderr,
                )
                time.sleep(delay)
                delay *= 2
                continue
            raise

    assert last_exc is not None
    raise last_exc


def prepare_segments(
    clips: list[HighlightClip],
    min_score: int,
    pad_seconds: float,
    duration: float | None,
    merge_gap_seconds: float = 3.0,
) -> list[PreparedSegment]:
    """Filter clips by score, apply padding, and merge clips within merge_gap_seconds."""
    qualified: list[PreparedSegment] = []
    for clip in clips:
        if clip.hype_score < min_score:
            continue
        raw_start = parse_timestamp(clip.start_time)
        raw_end = parse_timestamp(clip.end_time)
        if raw_end <= raw_start:
            continue

        start_sec = max(0.0, raw_start - pad_seconds)
        end_sec = raw_end + pad_seconds
        if duration is not None:
            start_sec = min(start_sec, duration)
            end_sec = min(end_sec, duration)
        if end_sec <= start_sec:
            continue

        qualified.append(
            PreparedSegment(
                start_sec=start_sec,
                end_sec=end_sec,
                title=slugify(clip.title),
                event_type=clip.event_type,
                reason=clip.reason,
                hype_score=clip.hype_score,
                source_clips=[clip.model_dump()],
            )
        )

    if not qualified:
        return []

    qualified.sort(key=lambda seg: (seg.start_sec, seg.end_sec))
    merged: list[PreparedSegment] = [qualified[0]]

    for current in qualified[1:]:
        prev = merged[-1]
        if current.start_sec <= prev.end_sec + merge_gap_seconds:
            prev.end_sec = max(prev.end_sec, current.end_sec)
            prev.source_clips.extend(current.source_clips)
            if current.hype_score > prev.hype_score:
                prev.title = current.title
                prev.event_type = current.event_type
                prev.hype_score = current.hype_score
            if current.reason not in prev.reason:
                prev.reason = f"{prev.reason}; {current.reason}"
        else:
            merged.append(current)

    return merged


def cut_segments(
    input_video: Path,
    segments: list[PreparedSegment],
    output_dir: Path,
) -> list[PreparedSegment]:
    """Stage 4: Cut merged highlight segments from the original video with stream copy."""
    clip_folder = output_dir / input_video.stem
    clip_folder.mkdir(parents=True, exist_ok=True)

    print(f"[Stage 4/4] Exporting {len(segments)} clip(s) to {clip_folder}...", file=sys.stderr)
    for idx, seg in enumerate(segments, start=1):
        out_name = f"{idx:02d}_{seg.title}_score{seg.hype_score}.mp4"
        out_path = clip_folder / out_name
        start_ts = format_ffmpeg_timestamp(seg.start_sec)
        end_ts = format_ffmpeg_timestamp(seg.end_sec)

        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            start_ts,
            "-to",
            end_ts,
            "-i",
            str(input_video),
            "-c",
            "copy",
            "-avoid_negative_ts",
            "make_zero",
            str(out_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg failed cutting {out_name}:\n{res.stderr.strip()}")
        seg.output_file = str(out_path)
        print(
            f"[Stage 4/4] Saved {out_name} ({format_mmss(seg.start_sec)} -> {format_mmss(seg.end_sec)})",
            file=sys.stderr,
        )

    return segments


def write_report(
    report_path: Path,
    input_video: Path,
    model_name: str,
    game_name: str | None,
    min_score: int,
    pad_seconds: float,
    duration: float | None,
    raw_clips: list[HighlightClip],
    exported_segments: list[PreparedSegment],
) -> None:
    """Write clips_report.json alongside the exported highlight clips."""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_payload = {
        "input_video": str(input_video),
        "duration_seconds": duration,
        "model": model_name,
        "game": game_name,
        "min_score": min_score,
        "pad_seconds": pad_seconds,
        "detected_clips": [c.model_dump() for c in raw_clips],
        "exported_clips": [
            {
                **asdict(seg),
                "padded_start": format_mmss(seg.start_sec),
                "padded_end": format_mmss(seg.end_sec),
            }
            for seg in exported_segments
        ],
    }
    report_path.write_text(json.dumps(report_payload, indent=2), encoding="utf-8")
    print(f"[Stage 4/4] Wrote report: {report_path}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    """Configure CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Automatically find and cut highlight clips from raw NVIDIA gameplay recordings using FFmpeg and Gemini."
    )
    parser.add_argument("input_video", type=Path, help="Path to the gameplay MP4 file.")
    parser.add_argument(
        "--model",
        default="gemini-3.8-flash",
        help="Gemini model ID to use (default: gemini-3.8-flash; e.g. gemini-4-hydrogen, gemini-3.5-flash-lite).",
    )
    parser.add_argument(
        "--game",
        default=None,
        help='Optional game title for prompt context (e.g. "Ghost of Tsushima", "Valorant").',
    )
    parser.add_argument(
        "--min-score",
        type=int,
        default=7,
        help="Minimum hype score (1-10) required to export a clip (default: 7).",
    )
    parser.add_argument(
        "--pad",
        type=float,
        default=2.0,
        help="Seconds of buffer to add before start_time and after end_time (default: 2).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_DIR / "output_clips",
        help="Base directory where clipped videos and clips_report.json are saved (default: ./output_clips).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Analyze and print detected timestamps/JSON without cutting video files.",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if not 1 <= args.min_score <= 10:
        parser.error("--min-score must be between 1 and 10.")
    if args.pad < 0:
        parser.error("--pad must be non-negative.")

    input_video: Path = args.input_video.expanduser().resolve()
    if not input_video.is_file():
        print(f"Error: Input video not found: {input_video}", file=sys.stderr)
        return 1

    load_dotenv(dotenv_path=PROJECT_DIR / ".env")
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("Error: GEMINI_API_KEY is not set in .env or environment.", file=sys.stderr)
        return 1

    client = genai.Client(api_key=api_key)
    temp_dir = PROJECT_DIR / "temp"
    proxy_path = temp_dir / f"{slugify(input_video.stem, 32)}_{uuid.uuid4().hex[:8]}_proxy.mp4"
    uploaded_file: Any = None

    try:
        duration = get_video_duration(input_video)
        create_proxy_video(input_video, proxy_path)
        uploaded_file = upload_and_wait_active(client, proxy_path)
        raw_clips = analyze_video_with_retry(
            client=client,
            uploaded_file=uploaded_file,
            model_name=args.model,
            game_name=args.game,
        )

        print(json.dumps([c.model_dump() for c in raw_clips], indent=2))

        if args.dry_run:
            print("[Dry Run] Skipping video cutting.", file=sys.stderr)
            return 0

        segments = prepare_segments(
            clips=raw_clips,
            min_score=args.min_score,
            pad_seconds=args.pad,
            duration=duration,
        )
        if not segments:
            print(
                f"[Stage 4/4] No clips met --min-score {args.min_score}. Nothing exported.",
                file=sys.stderr,
            )
            clip_folder = args.output_dir.expanduser().resolve() / input_video.stem
            write_report(
                report_path=clip_folder / "clips_report.json",
                input_video=input_video,
                model_name=args.model,
                game_name=args.game,
                min_score=args.min_score,
                pad_seconds=args.pad,
                duration=duration,
                raw_clips=raw_clips,
                exported_segments=[],
            )
            return 0

        resolved_output_dir = args.output_dir.expanduser().resolve()
        exported = cut_segments(input_video, segments, resolved_output_dir)
        write_report(
            report_path=resolved_output_dir / input_video.stem / "clips_report.json",
            input_video=input_video,
            model_name=args.model,
            game_name=args.game,
            min_score=args.min_score,
            pad_seconds=args.pad,
            duration=duration,
            raw_clips=raw_clips,
            exported_segments=exported,
        )
        return 0
    finally:
        if proxy_path.exists():
            try:
                proxy_path.unlink()
                print(f"[Cleanup] Deleted local proxy: {proxy_path.name}", file=sys.stderr)
            except OSError as exc:
                print(f"[Cleanup] Warning: failed to delete local proxy {proxy_path}: {exc}", file=sys.stderr)

        if uploaded_file is not None:
            try:
                client.files.delete(name=uploaded_file.name)
                print(f"[Cleanup] Deleted remote Gemini file: {uploaded_file.name}", file=sys.stderr)
            except Exception as exc:
                print(
                    f"[Cleanup] Warning: failed to delete remote Gemini file {uploaded_file.name}: {exc}",
                    file=sys.stderr,
                )


if __name__ == "__main__":
    raise SystemExit(main())
