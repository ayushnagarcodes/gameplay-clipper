"""Automated highlight clipper for raw gameplay recordings using FFmpeg and Gemini."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import APIError
from pydantic import BaseModel, Field, ValidationError

PROJECT_DIR = Path(__file__).resolve().parent

VERTICAL_FORMATS = (
    "9x16-crop",
    "9x16-blur",
    "9x16-4x5-blur",
    "9x16-1x1-blur",
)
OUTPUT_FORMATS = ("original", *VERTICAL_FORMATS)

FULL_CROP_FILTER = "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1"
BLUR_FOREGROUND_FILTERS = {
    "9x16-blur": "scale=1080:1920:force_original_aspect_ratio=decrease",
    "9x16-4x5-blur": "scale=1080:1350:force_original_aspect_ratio=increase,crop=1080:1350",
    "9x16-1x1-blur": "scale=1080:1080:force_original_aspect_ratio=increase,crop=1080:1080",
}
BLUR_BACKGROUND_FILTER = (
    "scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
    "boxblur=10:2,scale=1080:1920,eq=brightness=-0.08"
)
BLUR_OVERLAY_FILTER = "overlay=(W-w)/2:(H-h)/2,setsar=1"

DEFAULT_MIN_SCORE = 7
DEFAULT_AI_PAD = 2.0
DEFAULT_AI_MERGE_GAP = 3.0
DEFAULT_AI_MAX_CLIP_LEN = 60.0
DEFAULT_AI_TIMEOUT = 300.0

RETRYABLE_HTTP_CODES = frozenset({429, 500, 502, 503, 504})
MAX_TIMEOUT_ATTEMPTS = 2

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


class UsageError(ValueError):
    """Problem the user can fix; reported as a one-line error instead of a traceback."""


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
    hype_score: int | None
    source_clips: list[dict[str, Any]]
    output_file: str | None = None


def parse_timestamp(ts: str) -> float:
    """Parse SS(.ms), MM:SS(.ms), or HH:MM:SS(.ms) into total seconds."""
    parts = ts.strip().split(":")
    if len(parts) > 3:
        raise ValueError(f"Unsupported timestamp format: {ts!r}")
    try:
        seconds = float(parts[-1])
        for unit, part in zip((60, 3600), reversed(parts[:-1])):
            seconds += int(part) * unit
    except ValueError:
        raise ValueError(f"Unsupported timestamp format: {ts!r}") from None
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"Unsupported timestamp format: {ts!r}")
    return seconds


def parse_time_range(range_str: str, spec: str) -> tuple[float | None, float | None]:
    """Parse START-END, START-, START-end, or -END. A missing side is returned as None."""
    if "-" not in range_str:
        raise UsageError(f"Invalid range {spec!r}. Expected START-END, START-, or -END (e.g. 01:15-01:45).")
    start_str, end_str = (side.strip() for side in range_str.split("-", 1))
    try:
        start_sec = parse_timestamp(start_str) if start_str else None
        end_sec = parse_timestamp(end_str) if end_str and end_str.lower() != "end" else None
    except ValueError as exc:
        raise UsageError(f"Invalid range {spec!r}: {exc}") from None
    if end_sec is not None and end_sec <= (start_sec or 0.0):
        raise UsageError(f"End time must be after start time in {spec!r}.")
    return start_sec, end_sec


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


def format_filename_time(seconds: float) -> str:
    """Format seconds into a compact filesystem-safe tag such as 01m15s."""
    total_secs = max(0, int(round(seconds)))
    hours, rem = divmod(total_secs, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours:02d}h{minutes:02d}m{secs:02d}s"
    return f"{minutes:02d}m{secs:02d}s"


def slugify(text: str, max_len: int = 48) -> str:
    """Convert text into a lowercase filesystem-safe slug."""
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    slug = slug[:max_len].strip("-")
    return slug or "clip"


def ensure_ffmpeg_installed() -> None:
    """Raise a readable error when ffmpeg/ffprobe are not on PATH."""
    missing = [tool for tool in ("ffmpeg", "ffprobe") if shutil.which(tool) is None]
    if missing:
        raise UsageError(
            f"{' and '.join(missing)} not found on PATH. Install FFmpeg first "
            "(Windows: winget install Gyan.FFmpeg, macOS: brew install ffmpeg)."
        )


def ensure_not_source(output_path: Path, sources: list[Path]) -> None:
    """Refuse to write to any path that is one of the input videos."""
    for source in sources:
        same = output_path.resolve() == source.resolve()
        if not same and output_path.exists() and source.exists():
            same = output_path.samefile(source)  # Case-insensitive filesystems and hard links.
        if same:
            raise UsageError(
                f"Refusing to overwrite source video: {source}. Choose a different --out-folder, "
                "--output-name, or --start-index."
            )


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
    """Stage 1: Build a lightweight 480p 1fps H.264/AAC mono proxy, trying CUDA decode first.

    1 fps matches Gemini's default static video sampling rate, so extra frames would go unused.
    """
    proxy_path.parent.mkdir(parents=True, exist_ok=True)

    common_output_args = [
        "-vf",
        "scale=-2:480,fps=1",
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

    cuda_stderr = ""
    if sys.platform == "darwin":
        # No CUDA on macOS, and VideoToolbox decode was 2-6x slower than CPU here (M4).
        print("[Stage 1/4] Creating 480p 1fps proxy (CPU decode)...", file=sys.stderr)
    else:
        cuda_cmd = ["ffmpeg", "-y", "-hwaccel", "cuda", "-i", str(input_video), *common_output_args]
        print("[Stage 1/4] Creating 480p 1fps proxy (trying CUDA hwaccel)...", file=sys.stderr)
        cuda_res = subprocess.run(cuda_cmd, capture_output=True, text=True)
        if cuda_res.returncode == 0 and proxy_path.exists() and proxy_path.stat().st_size > 0:
            size_mb = proxy_path.stat().st_size / (1024 * 1024)
            print(f"[Stage 1/4] Proxy ready via CUDA ({size_mb:.2f} MB): {proxy_path.name}", file=sys.stderr)
            return
        cuda_stderr = f"CUDA stderr:\n{cuda_res.stderr.strip()}\n"
        print("[Stage 1/4] CUDA decode failed; falling back to CPU decoding...", file=sys.stderr)

    cpu_cmd = ["ffmpeg", "-y", "-i", str(input_video), *common_output_args]
    cpu_res = subprocess.run(cpu_cmd, capture_output=True, text=True)
    if cpu_res.returncode != 0 or not proxy_path.exists():
        raise RuntimeError(f"FFmpeg failed to create proxy video.\n{cuda_stderr}CPU stderr:\n{cpu_res.stderr.strip()}")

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


def has_base_class(exc: Exception, name: str) -> bool:
    """Match by class name, because google-genai raises httpx or httpx2 errors depending on version."""
    return any(cls.__name__ == name for cls in type(exc).__mro__)


def is_timeout_error(exc: Exception) -> bool:
    """Return True if Gemini did not answer in time, on our side or on the server (504)."""
    return has_base_class(exc, "TimeoutException") or (isinstance(exc, APIError) and exc.code == 504)


def is_retryable_error(exc: Exception) -> bool:
    """Return True for rate limits (429), transient server errors (5xx), timeouts, and dropped connections."""
    if isinstance(exc, APIError):
        return getattr(exc, "code", None) in RETRYABLE_HTTP_CODES
    if has_base_class(exc, "TransportError"):
        return True
    msg = str(exc).upper()
    return any(marker in msg for marker in ("429", "RESOURCE_EXHAUSTED", "RATE LIMIT", "503 UNAVAILABLE"))


def call_with_retry(func: Callable[[], Any], label: str, max_retries: int = 5) -> Any:
    """Call func, retrying transient Gemini errors with exponential backoff.

    Timeouts get fewer attempts: each one already waited the full limit and may have used tokens.
    """
    delay = 4.0
    timeouts = 0
    for attempt in range(1, max_retries + 1):
        try:
            return func()
        except Exception as exc:
            timeouts += is_timeout_error(exc)
            if attempt == max_retries or timeouts >= MAX_TIMEOUT_ATTEMPTS or not is_retryable_error(exc):
                raise
            reason = f"HTTP {exc.code}" if isinstance(exc, APIError) else type(exc).__name__
            print(
                f"{label} Gemini is busy or not responding ({reason}). Retrying in {delay:.0f}s "
                f"(attempt {attempt}/{max_retries})...",
                file=sys.stderr,
            )
            time.sleep(delay)
            delay *= 2


def delete_remote_file(client: genai.Client, name: str) -> None:
    """Best-effort deletion of an uploaded Gemini file."""
    try:
        client.files.delete(name=name)
        print(f"[Cleanup] Deleted remote Gemini file: {name}", file=sys.stderr)
    except Exception as exc:
        print(f"[Cleanup] Warning: failed to delete remote Gemini file {name}: {exc}", file=sys.stderr)


def upload_and_wait_active(client: genai.Client, proxy_path: Path, poll_interval: int = 3) -> Any:
    """Stage 2: Upload the proxy to Gemini Files API and poll until ACTIVE.

    The caller only learns the remote file name on success, so any failure or Ctrl+C while
    polling deletes the upload here.
    """
    print("[Stage 2/4] Uploading proxy to Gemini Files API...", file=sys.stderr)
    uploaded_file = client.files.upload(file=str(proxy_path))
    try:
        print(f"[Stage 2/4] Uploaded as {uploaded_file.name}. Waiting for ACTIVE state...", file=sys.stderr)
        while True:
            current = call_with_retry(lambda: client.files.get(name=uploaded_file.name), "[Stage 2/4]")
            state_name = get_file_state_name(current)
            if state_name == "ACTIVE":
                print(f"[Stage 2/4] File {uploaded_file.name} is ACTIVE.", file=sys.stderr)
                return current
            if state_name == "FAILED":
                error_info = getattr(current, "error", None)
                raise RuntimeError(f"Gemini file processing failed for {uploaded_file.name}: {error_info}")
            print(f"[Stage 2/4] Current state: {state_name}. Polling again in {poll_interval}s...", file=sys.stderr)
            time.sleep(poll_interval)
    except BaseException:
        delete_remote_file(client, uploaded_file.name)
        raise


def validate_clips(items: list[Any]) -> list[HighlightClip]:
    """Validate clips one by one, warning about and skipping malformed entries."""
    clips: list[HighlightClip] = []
    for item in items:
        try:
            clips.append(HighlightClip.model_validate(item))
        except ValidationError as exc:
            print(f"[Warning] Skipping malformed clip {item!r}: {exc.error_count()} invalid field(s).", file=sys.stderr)
    return clips


def extract_token_usage(response: Any) -> dict[str, int] | None:
    """Return Gemini token counts for the report, or None if the API did not send them."""
    usage = getattr(response, "usage_metadata", None)
    fields = ("prompt_token_count", "candidates_token_count", "thoughts_token_count", "total_token_count")
    counts = {field: getattr(usage, field, None) for field in fields}
    return {field: count for field, count in counts.items() if count is not None} or None


def analyze_video_with_retry(
    client: genai.Client,
    uploaded_file: Any,
    model_name: str,
    game_name: str | None,
    max_retries: int = 5,
) -> tuple[list[HighlightClip], dict[str, int] | None]:
    """Stage 3: Analyze uploaded gameplay video with Gemini. Returns (clips, token usage)."""
    resolved_game = game_name.strip() if game_name and game_name.strip() else "this video game"
    prompt = ANALYSIS_PROMPT_TEMPLATE.format(game_name=resolved_game)

    print(f"[Stage 3/4] Analyzing gameplay with model '{model_name}' (can take a few minutes)...", file=sys.stderr)
    config = types.GenerateContentConfig(
        response_mime_type="application/json",
        response_schema=list[HighlightClip],
    )
    try:
        response = call_with_retry(
            # Video file MUST come before the text prompt.
            lambda: client.models.generate_content(model=model_name, contents=[uploaded_file, prompt], config=config),
            "[Stage 3/4]",
            max_retries=max_retries,
        )
    except Exception as exc:
        if not is_timeout_error(exc):
            raise
        raise UsageError(
            f"Gemini model '{model_name}' did not answer in time. Try again later, use another --model, "
            "or raise --ai-timeout for long videos."
        ) from exc
    usage = extract_token_usage(response)
    if usage:
        print(f"[Stage 3/4] Gemini tokens used: {usage.get('total_token_count', 'unknown')}", file=sys.stderr)
    if response.parsed is not None:
        return list(response.parsed), usage
    return validate_clips(json.loads((response.text or "[]").strip())), usage


def build_segment(
    raw_start: float,
    raw_end: float,
    title: str,
    event_type: str,
    reason: str,
    hype_score: int | None,
    source_clip: dict[str, Any],
    duration: float | None,
) -> PreparedSegment | None:
    """Clamp a raw [start, end] interval to the video duration, or return None if nothing is left."""
    end_sec = raw_end if duration is None else min(raw_end, duration)
    if end_sec <= raw_start:
        return None
    return PreparedSegment(
        start_sec=raw_start,
        end_sec=end_sec,
        title=slugify(title),
        event_type=event_type,
        reason=reason,
        hype_score=hype_score,
        source_clips=[source_clip],
    )


def pad_segments(
    segments: list[PreparedSegment], pad_seconds: float, duration: float | None
) -> list[PreparedSegment]:
    """Add pad_seconds on both sides of every segment, clamped to the video."""
    for seg in segments:
        seg.start_sec = max(0.0, seg.start_sec - pad_seconds)
        seg.end_sec += pad_seconds
        if duration is not None:
            seg.end_sec = min(seg.end_sec, duration)
    return segments


def merge_segments(
    segments: list[PreparedSegment],
    merge_gap_seconds: float,
    max_len_seconds: float | None = None,
) -> list[PreparedSegment]:
    """Sort and merge segments that overlap or sit within merge_gap_seconds.

    Neighbours stay separate when merging them would exceed max_len_seconds. A single segment
    already longer than the limit is kept whole rather than cut mid-action.
    """
    if not segments:
        return []

    ordered = sorted(segments, key=lambda seg: (seg.start_sec, seg.end_sec))
    merged: list[PreparedSegment] = [ordered[0]]

    for current in ordered[1:]:
        prev = merged[-1]
        merged_end = max(prev.end_sec, current.end_sec)
        within_gap = current.start_sec <= prev.end_sec + merge_gap_seconds
        # Extending nothing (a clip nested inside the previous one) is always fine.
        fits = max_len_seconds is None or merged_end == prev.end_sec or merged_end - prev.start_sec <= max_len_seconds
        if within_gap and fits:
            prev.end_sec = merged_end
            prev.source_clips.extend(current.source_clips)
            if (current.hype_score or 0) > (prev.hype_score or 0):
                prev.title = current.title
                prev.event_type = current.event_type
                prev.hype_score = current.hype_score
            if current.reason not in prev.reason:
                prev.reason = f"{prev.reason}; {current.reason}"
        else:
            merged.append(current)

    return merged


def merge_and_pad(
    segments: list[PreparedSegment],
    pad_seconds: float,
    duration: float | None,
    merge_gap_seconds: float | None,
    max_clip_len: float | None,
) -> list[PreparedSegment]:
    """Merge on the unpadded timestamps, then pad, so padding never widens the merge gap."""
    if merge_gap_seconds is not None:
        max_len = None if max_clip_len is None else max(0.0, max_clip_len - 2 * pad_seconds)
        segments = merge_segments(segments, merge_gap_seconds, max_len)
    return pad_segments(segments, pad_seconds, duration)


def prepare_segments(
    clips: list[HighlightClip],
    min_score: int,
    pad_seconds: float,
    duration: float | None,
    merge_gap_seconds: float | None = DEFAULT_AI_MERGE_GAP,
    max_clip_len: float | None = DEFAULT_AI_MAX_CLIP_LEN,
) -> list[PreparedSegment]:
    """Filter AI clips by score, skip unusable ones, then merge nearby segments and pad."""
    qualified: list[PreparedSegment] = []
    for clip in clips:
        if clip.hype_score < min_score:
            continue
        label = f"{clip.title!r} ({clip.start_time} -> {clip.end_time})"
        try:
            raw_start, raw_end = parse_timestamp(clip.start_time), parse_timestamp(clip.end_time)
        except ValueError as exc:
            print(f"[Warning] Skipping clip {label}: {exc}", file=sys.stderr)
            continue
        seg = build_segment(
            raw_start=raw_start,
            raw_end=raw_end,
            title=clip.title,
            event_type=clip.event_type,
            reason=clip.reason,
            hype_score=clip.hype_score,
            source_clip=clip.model_dump(),
            duration=duration,
        )
        if seg is None:
            print(f"[Warning] Skipping clip {label}: empty or outside the video.", file=sys.stderr)
            continue
        qualified.append(seg)

    return merge_and_pad(qualified, pad_seconds, duration, merge_gap_seconds, max_clip_len)


def parse_manual_clip_specs(
    raw_specs: list[str],
    pad_seconds: float,
    duration: float | None,
    merge_gap_seconds: float | None = None,
    max_clip_len: float | None = None,
) -> list[PreparedSegment]:
    """Parse manual START-END[=TITLE] ranges (comma- or space-separated) into segments."""
    tokens: list[str] = []
    for item in raw_specs:
        tokens.extend(part.strip() for part in item.split(",") if part.strip())

    segments: list[PreparedSegment] = []
    for token in tokens:
        label: str | None = None
        range_part = token
        if "=" in token:
            range_part, label = token.split("=", 1)
        elif "|" in token:
            range_part, label = token.split("|", 1)

        start_sec, end_sec = parse_time_range(range_part, token)
        raw_start = start_sec if start_sec is not None else 0.0
        raw_end = end_sec if end_sec is not None else duration
        if raw_end is None:
            raise UsageError(f"Cannot resolve {token!r}: the video duration is unknown, so give an explicit end time.")

        start_str, end_str = (side.strip() for side in range_part.split("-", 1))
        resolved_title = label.strip() if label and label.strip() else (
            f"clip_{format_filename_time(raw_start)}_to_{format_filename_time(raw_end)}"
        )
        seg = build_segment(
            raw_start=raw_start,
            raw_end=raw_end,
            title=resolved_title,
            event_type="manual",
            reason=f"User-specified range {start_str or 'start'} -> {end_str or 'end'}",
            hype_score=None,
            source_clip={
                "start_time": start_str or "start",
                "end_time": end_str or "end",
                "title": slugify(resolved_title),
            },
            duration=duration,
        )
        if seg is None:
            raise UsageError(f"Clip range {token!r} falls outside the video duration.")
        segments.append(seg)

    return merge_and_pad(segments, pad_seconds, duration, merge_gap_seconds, max_clip_len)


def get_video_dimensions(video_path: Path) -> tuple[int, int] | None:
    """Return (width, height) of the primary video stream via ffprobe, or None if unavailable."""
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "csv=p=0:s=x",
        str(video_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        return None
    raw = result.stdout.strip()
    if "x" not in raw:
        return None
    try:
        width_str, height_str = raw.splitlines()[0].split("x", 1)
        return int(width_str), int(height_str)
    except ValueError:
        return None


def detect_black_bars_crop(
    input_video: Path,
    start_sec: float,
    end_sec: float,
    src_dims: tuple[int, int] | None = None,
    samples: int = 7,
    min_bar_px: int = 16,
) -> str | None:
    """Detect baked-in black letterbox/pillarbox bars across a segment via FFmpeg cropdetect.

    Returns an FFmpeg crop filter string like 'crop=1920:802:0:140', or None when no
    meaningful black bars are detected. Uses the most frequent detected box (tie-breaking
    toward the larger area) so rare fades or brief subtitles inside the bars do not skew it.
    """
    if src_dims is None:
        src_dims = get_video_dimensions(input_video)
    if src_dims is None:
        return None
    src_w, src_h = src_dims
    span = max(0.5, end_sec - start_sec)

    crop_pattern = re.compile(r"crop=(\d+):(\d+):(\d+):(\d+)")
    detections: Counter[tuple[int, int, int, int]] = Counter()

    for idx in range(samples):
        frac = (idx + 0.5) / samples
        sample_ts = format_ffmpeg_timestamp(start_sec + span * frac)
        cmd = [
            "ffmpeg",
            "-hide_banner",
            "-ss",
            sample_ts,
            "-i",
            str(input_video),
            "-frames:v",
            "8",
            "-vf",
            "cropdetect=limit=24:round=2:reset=0",
            "-an",
            "-f",
            "null",
            "-",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        matches = crop_pattern.findall(res.stderr)
        if not matches:
            continue
        w, h, x, y = (int(val) for val in matches[-1])
        # Ignore degenerate frames (e.g. near-total fade to black).
        if w < src_w * 0.5 or h < src_h * 0.5:
            continue
        if x + w > src_w or y + h > src_h:
            continue
        detections[(w, h, x, y)] += 1

    if not detections:
        return None

    # Prefer the most frequent crop box; tie-break toward larger area to avoid over-cropping.
    best_w, best_h, best_x, best_y = max(
        detections.items(),
        key=lambda item: (item[1], item[0][0] * item[0][1]),
    )[0]

    removed_w = src_w - best_w
    removed_h = src_h - best_h
    if removed_w < min_bar_px and removed_h < min_bar_px:
        return None

    return f"crop={best_w}:{best_h}:{best_x}:{best_y}"


def build_vertical_filter(output_format: str, pre_crop: str | None = None) -> str:
    """Return an FFmpeg filtergraph that formats video into a 1080x1920 vertical canvas."""
    prefix = f"{pre_crop}," if pre_crop else ""
    if output_format == "9x16-crop":
        return f"{prefix}{FULL_CROP_FILTER}"
    if output_format not in BLUR_FOREGROUND_FILTERS:
        raise ValueError(f"Unsupported vertical output format: {output_format!r}")
    return (
        f"{prefix}split=2[bg][fg];"
        f"[bg]{BLUR_BACKGROUND_FILTER}[bgb];"
        f"[fg]{BLUR_FOREGROUND_FILTERS[output_format]}[fgc];"
        f"[bgb][fgc]{BLUR_OVERLAY_FILTER}"
    )


def build_all_vertical_filter(pre_crop: str | None = None) -> str:
    """Return one filtergraph that renders every VERTICAL_FORMATS preset as [v0], [v1], ...

    The source is decoded once and the blurred background is rendered once, then shared.
    """
    blur_ids = [i for i, fmt in enumerate(VERTICAL_FORMATS) if fmt in BLUR_FOREGROUND_FILTERS]
    source_pads = "".join(f"[s{i}]" for i in range(len(VERTICAL_FORMATS)))
    background_pads = "".join(f"[bg{i}]" for i in blur_ids)
    graphs = [
        f"[0:v:0]{f'{pre_crop},' if pre_crop else ''}split={len(VERTICAL_FORMATS) + 1}{source_pads}[bg]",
        f"[bg]{BLUR_BACKGROUND_FILTER},split={len(blur_ids)}{background_pads}",
    ]
    for i, fmt in enumerate(VERTICAL_FORMATS):
        if fmt in BLUR_FOREGROUND_FILTERS:
            graphs.append(f"[s{i}]{BLUR_FOREGROUND_FILTERS[fmt]}[fg{i}]")
            graphs.append(f"[bg{i}][fg{i}]{BLUR_OVERLAY_FILTER}[v{i}]")
        else:
            graphs.append(f"[s{i}]{FULL_CROP_FILTER}[v{i}]")
    return ";".join(graphs)


def export_all_presets(
    input_video: Path,
    start_ts: str,
    clip_duration: str,
    out_paths: list[Path],
    pre_crop: str | None,
    encoder: str,
) -> bool:
    """Export every vertical preset from one decode. Returns False if FFmpeg fails.

    This opens one encoder session per preset at the same time, so callers must be ready to
    fall back to separate exports on GPUs/drivers that allow fewer concurrent sessions.
    """
    cmd = [
        "ffmpeg", "-y", "-hide_banner",
        "-ss", start_ts,
        "-i", str(input_video),
        "-filter_complex", build_all_vertical_filter(pre_crop=pre_crop),
    ]
    for i, out_path in enumerate(out_paths):
        cmd += [
            "-map", f"[v{i}]",
            "-map", "0:a?",
            "-t", clip_duration,
            *build_video_encode_args(encoder),
            "-c:a", "aac",
            "-ar", "48000",
            "-ac", "2",
            "-b:a", "192k",
            "-movflags", "+faststart",
            str(out_path),
        ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        detail = (res.stderr.strip().splitlines() or ["no FFmpeg output"])[-1]
        print(f"[FFmpeg] Single-pass {encoder} export failed: {detail}", file=sys.stderr)
    return res.returncode == 0


def is_nvenc_available() -> bool:
    """Return True if FFmpeg reports h264_nvenc encoder support."""
    res = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
    return res.returncode == 0 and "h264_nvenc" in res.stdout


def is_videotoolbox_available() -> bool:
    """Return True on macOS when FFmpeg has the h264_videotoolbox encoder."""
    if sys.platform != "darwin":
        return False
    res = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
    return res.returncode == 0 and "h264_videotoolbox" in res.stdout


def select_encoder(force_cpu: bool) -> str:
    """Pick h264_nvenc when available, then h264_videotoolbox (macOS only), then libx264."""
    if force_cpu:
        return "libx264"
    if is_nvenc_available():
        return "h264_nvenc"
    if is_videotoolbox_available():
        return "h264_videotoolbox"
    return "libx264"


def build_video_encode_args(encoder: str) -> list[str]:
    """Return H.264 encode flags for NVENC, VideoToolbox (macOS), or libx264 (CPU fallback)."""
    if encoder == "h264_nvenc":
        return [
            "-c:v",
            "h264_nvenc",
            "-preset",
            "p4",
            "-cq",
            "19",
            "-b:v",
            "0",
            "-pix_fmt",
            "yuv420p",
        ]
    if encoder == "h264_videotoolbox":
        return [
            "-c:v",
            "h264_videotoolbox",
            "-q:v",
            "65",
            "-pix_fmt",
            "yuv420p",
        ]
    return [
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
    ]


def run_ffmpeg_encode(
    cmd_builder: Callable[[str], list[str]],
    encoder: str,
    label: str,
) -> None:
    """Execute an FFmpeg encode, falling back to libx264 if a hardware encoder fails."""
    hw_stderr = ""
    if encoder != "libx264":
        res = subprocess.run(cmd_builder(encoder), capture_output=True, text=True)
        if res.returncode == 0:
            return
        hw_stderr = f"{encoder} stderr:\n{res.stderr.strip()}\n"
        print(
            f"[FFmpeg] {encoder} failed for {label}; falling back to libx264 CPU encode...",
            file=sys.stderr,
        )

    cpu_res = subprocess.run(cmd_builder("libx264"), capture_output=True, text=True)
    if cpu_res.returncode != 0:
        raise RuntimeError(f"FFmpeg failed encoding {label}.\n{hw_stderr}CPU stderr:\n{cpu_res.stderr.strip()}")


@dataclass
class MergePart:
    """One input file with optional [start, end] trim range for --merge."""

    video_path: Path
    start_sec: float | None
    end_sec: float | None
    raw_spec: str


def parse_merge_specs(raw_specs: list[str]) -> list[MergePart]:
    """Parse merge specs of form FILE, FILE@START-END, FILE@START-, or FILE@-END."""
    parts: list[MergePart] = []
    for spec in raw_specs:
        cleaned = spec.strip()
        if not cleaned:
            continue
        path_str, start_sec, end_sec = cleaned, None, None
        if "@" in cleaned:
            path_str, range_str = cleaned.rsplit("@", 1)
            start_sec, end_sec = parse_time_range(range_str, spec)

        video_path = Path(path_str.strip()).expanduser().resolve()
        if not video_path.is_file():
            raise UsageError(f"Merge input video not found: {video_path}")
        parts.append(MergePart(video_path=video_path, start_sec=start_sec, end_sec=end_sec, raw_spec=spec))

    if len(parts) < 2:
        raise UsageError("--merge requires at least 2 input video specifications.")
    return parts


def merge_videos(
    parts: list[MergePart],
    out_folder: Path,
    accurate: bool = False,
    sequential: bool = False,
    start_index: int = 1,
    output_name: str | None = None,
    encoder: str = "h264_nvenc",
) -> PreparedSegment:
    """Trim (if requested) and concatenate multiple videos into one horizontal 16:9 MP4.

    Never modifies source files. When accurate=True, re-encodes every part with identical
    H.264/AAC settings (hardware encoder first with libx264 fallback) before concatenating
    so joins are frame-exact and seamless. Parts with mixed resolutions are fitted to the
    first part's size, which requires accurate=True.
    """
    horiz_folder = out_folder / "horizontal"

    if output_name:
        if Path(output_name).name != output_name or "\\" in output_name:
            raise UsageError(f"--output-name must be a plain filename, not a path: {output_name!r}. Use --out-folder.")
        clean_name = output_name if output_name.lower().endswith(".mp4") else f"{output_name}.mp4"
    elif sequential:
        clean_name = f"{start_index:02d}.mp4"
    else:
        clean_name = f"{start_index:02d}_merged.mp4"
    out_path = horiz_folder / clean_name
    ensure_not_source(out_path, [part.video_path for part in parts])

    dims = [get_video_dimensions(part.video_path) for part in parts]
    fit_filter: str | None = None
    if dims[0] is not None and any(d is not None and d != dims[0] for d in dims):
        sizes = ", ".join(f"{p.video_path.name}={d[0]}x{d[1]}" for p, d in zip(parts, dims) if d is not None)
        if not accurate:
            raise UsageError(f"Merge inputs have different resolutions ({sizes}). Add --accurate to merge them.")
        width, height = dims[0]
        fit_filter = (
            f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1"
        )
        print(f"[Merge] Mixed resolutions ({sizes}); fitting every part to {width}x{height}.", file=sys.stderr)

    horiz_folder.mkdir(parents=True, exist_ok=True)
    temp_merge_dir = PROJECT_DIR / "temp" / f"merge_{uuid.uuid4().hex[:8]}"
    temp_merge_dir.mkdir(parents=True, exist_ok=True)

    mode_label = "frame-accurate re-encode merge" if accurate else "lossless stream-copy merge"
    print(f"[Merge] Combining {len(parts)} part(s) ({mode_label}) -> {out_path}...", file=sys.stderr)

    concat_entries: list[Path] = []
    total_duration = 0.0
    try:
        for idx, part in enumerate(parts, start=1):
            src_dur = get_video_duration(part.video_path)
            part_start = part.start_sec or 0.0
            part_end = part.end_sec if part.end_sec is not None else src_dur
            if part_end is not None and part_end <= part_start:
                raise UsageError(f"Merge part {part.raw_spec!r} falls outside the video duration.")
            is_trimmed = part.start_sec is not None or part.end_sec is not None
            if part_end is not None:
                total_duration += max(0.0, part_end - part_start)

            if not accurate and not is_trimmed:
                concat_entries.append(part.video_path)
                print(f"[Merge] Part {idx}/{len(parts)}: full {part.video_path.name} (direct)", file=sys.stderr)
                continue

            part_out = temp_merge_dir / f"part_{idx:02d}.mp4"
            start_ts = format_ffmpeg_timestamp(part_start)
            clip_dur = f"{max(0.001, part_end - part_start):.3f}" if (is_trimmed and part_end is not None) else None

            if accurate:
                def _build_cmd(enc: str, _part=part, _start=start_ts, _dur=clip_dur, _out=part_out) -> list[str]:
                    cmd = ["ffmpeg", "-y", "-hide_banner"]
                    if _part.start_sec is not None:
                        cmd.extend(["-ss", _start])
                    cmd.extend(["-i", str(_part.video_path)])
                    if _dur is not None:
                        cmd.extend(["-t", _dur])
                    cmd.extend([
                        "-map", "0:v:0",
                        "-map", "0:a:0?",
                        *(["-vf", fit_filter] if fit_filter else []),
                        *build_video_encode_args(enc),
                        "-r", "60",
                        "-c:a", "aac",
                        "-ar", "48000",
                        "-ac", "2",
                        "-b:a", "192k",
                        "-video_track_timescale", "90000",
                        "-movflags", "+faststart",
                        str(_out),
                    ])
                    return cmd

                print(f"[Merge] Part {idx}/{len(parts)}: encoding {part.video_path.name}...", file=sys.stderr)
                run_ffmpeg_encode(_build_cmd, encoder=encoder, label=part_out.name)
            else:
                cmd = ["ffmpeg", "-y", "-hide_banner"]
                if part.start_sec is not None:
                    cmd.extend(["-ss", start_ts])
                if part.end_sec is not None:
                    cmd.extend(["-to", format_ffmpeg_timestamp(part.end_sec)])
                cmd.extend([
                    "-i", str(part.video_path),
                    "-c", "copy",
                    "-avoid_negative_ts", "make_zero",
                    str(part_out),
                ])
                print(f"[Merge] Part {idx}/{len(parts)}: trimming {part.video_path.name} (copy)...", file=sys.stderr)
                res = subprocess.run(cmd, capture_output=True, text=True)
                if res.returncode != 0:
                    raise RuntimeError(f"FFmpeg failed trimming {part.video_path.name}:\n{res.stderr.strip()}")
            concat_entries.append(part_out)

        concat_list_path = temp_merge_dir / "concat.txt"
        lines: list[str] = []
        for entry in concat_entries:
            escaped = str(entry).replace("\\", "/").replace("'", "'\\''")
            lines.append(f"file '{escaped}'")
        concat_list_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        concat_cmd = [
            "ffmpeg",
            "-y",
            "-hide_banner",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_list_path),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(out_path),
        ]
        res = subprocess.run(concat_cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"FFmpeg failed concatenating merge parts:\n{res.stderr.strip()}")
        print(f"[Merge] Saved merged output: {out_path}", file=sys.stderr)
    finally:
        if temp_merge_dir.exists():
            shutil.rmtree(temp_merge_dir, ignore_errors=True)

    return PreparedSegment(
        start_sec=0.0,
        end_sec=total_duration,
        title=Path(clean_name).stem,
        event_type="merge",
        reason="; ".join(p.raw_spec for p in parts),
        hype_score=None,
        source_clips=[
            {
                "video": str(p.video_path),
                "start_sec": p.start_sec,
                "end_sec": p.end_sec,
            }
            for p in parts
        ],
        output_file=str(out_path),
    )


def parse_thumbnail_specs(raw_specs: list[str]) -> list[tuple[Path, float]]:
    """Parse FILE@TIME specs into (clip, seconds). The file name may contain * to match all vertical presets."""
    shots: list[tuple[Path, float]] = []
    for spec in raw_specs:
        path_str, separator, time_str = spec.strip().rpartition("@")
        if not separator:
            raise UsageError(f"Invalid thumbnail {spec!r}. Expected FILE@TIME (e.g. 01.mp4@00:12).")
        try:
            time_sec = parse_timestamp(time_str)
        except ValueError as exc:
            raise UsageError(f"Invalid thumbnail {spec!r}: {exc}") from None

        path = Path(path_str).expanduser()
        path = path.parent.resolve() / path.name
        # Only the file name is a pattern, so folders with [ or * in their name still work.
        clips = [path] if path.is_file() else sorted(p for p in path.parent.glob(path.name) if p.is_file())
        if not clips:
            raise UsageError(f"Thumbnail video not found: {path}")
        for clip in clips:
            duration = get_video_duration(clip)
            if duration is not None and time_sec >= duration:
                raise UsageError(f"Thumbnail time {time_str} is past the end of {clip.name} ({format_mmss(duration)}).")
            shots.append((clip, time_sec))
    return shots


def save_thumbnails(shots: list[tuple[Path, float]], output_dir: Path, out_folder: Path | None) -> list[Path]:
    """Save one full-resolution JPEG per shot as <video folder>/thumbnails/<clip name>.jpg.

    Clips inside horizontal/ or vertical/ use their parent video folder. Any other video, such as a
    raw recording, uses <output_dir>/<stem>, so nothing is written next to source footage.
    """
    outputs: dict[Path, tuple[Path, float]] = {}
    for clip, time_sec in shots:
        if out_folder is not None:
            folder = out_folder
        elif clip.parent.name in ("horizontal", "vertical"):
            folder = clip.parent.parent
        else:
            folder = output_dir / clip.stem
        out_path = folder / "thumbnails" / f"{clip.stem}.jpg"
        if out_path in outputs:
            raise UsageError(f"Two thumbnails would be saved as {out_path}. Pass one time per clip.")
        outputs[out_path] = (clip, time_sec)

    for out_path, (clip, time_sec) in outputs.items():
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # FFmpeg reports success without writing anything when no frame is found, so write to a
        # temporary name and only replace an earlier thumbnail once a new one exists.
        temp_path = out_path.with_name(f".{out_path.stem}.tmp.jpg")
        cmd = [
            "ffmpeg", "-y", "-hide_banner",
            "-ss", format_ffmpeg_timestamp(time_sec),
            "-i", str(clip),
            "-map", "0:v:0",
            "-frames:v", "1",
            # JPEG viewers assume full-range BT.601, while HD video is limited-range BT.709.
            "-vf", "scale=out_color_matrix=bt601:out_range=pc",
            "-q:v", "2",
            "-update", "1",
            str(temp_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0 or not temp_path.exists():
            temp_path.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg failed saving a thumbnail from {clip.name}:\n{res.stderr.strip()}")
        temp_path.replace(out_path)
        print(f"[Thumbnail] Saved {out_path} (frame at {format_mmss(time_sec)})", file=sys.stderr)
    return list(outputs)


def cut_segments(
    input_video: Path,
    segments: list[PreparedSegment],
    output_dir: Path,
    accurate: bool = False,
    output_format: str = "original",
    crop_bars: bool = False,
    all_vertical: bool = False,
    sequential: bool = False,
    start_index: int = 1,
    out_folder: Path | None = None,
    encoder: str = "h264_nvenc",
) -> list[PreparedSegment]:
    """Cut prepared segments from the original video (never modifies source files).

    - When all_vertical=True or output_format is a 9x16-* preset: writes ONLY vertical
      1080x1920 H.264/AAC outputs into <folder>/vertical/ (no intermediate 16:9 files kept).
    - When output_format == 'original' and not all_vertical: writes 16:9 outputs into
      <folder>/horizontal/ (when sequential/out_folder is used) or directly in <output_dir>/<stem>.
    """
    clip_folder = out_folder if out_folder is not None else (output_dir / input_video.stem)

    target_formats: list[str] = list(VERTICAL_FORMATS) if all_vertical else [output_format]
    is_vertical = all_vertical or output_format != "original"
    use_crop_bars = bool(crop_bars and is_vertical)
    if crop_bars and not is_vertical:
        print(
            "[Stage 4/4] Note: --crop-bars only applies to vertical --format presets; ignoring for 'original'.",
            file=sys.stderr,
        )

    use_structured_subdir = is_vertical or sequential or out_folder is not None
    export_dir = (
        clip_folder / "vertical" if is_vertical else (clip_folder / "horizontal" if use_structured_subdir else clip_folder)
    )

    def _output_path(idx: int, seg: PreparedSegment, fmt: str) -> Path:
        score_suffix = f"_score{seg.hype_score}" if seg.hype_score is not None else ""
        base = f"{idx:02d}" if sequential else f"{idx:02d}_{seg.title}{score_suffix}"
        return export_dir / (f"{base}_{fmt}.mp4" if is_vertical else f"{base}.mp4")

    # Check every output before writing the first one, so a refused export leaves nothing behind.
    for offset, seg in enumerate(segments):
        for fmt in target_formats:
            ensure_not_source(_output_path(start_index + offset, seg, fmt), [input_video])
    export_dir.mkdir(parents=True, exist_ok=True)

    src_dims = get_video_dimensions(input_video) if use_crop_bars else None

    if all_vertical:
        mode_label = "all 4 vertical presets" + (" + auto bar crop" if use_crop_bars else "")
    elif is_vertical:
        mode_label = f"vertical {output_format} re-encode" + (" + auto bar crop" if use_crop_bars else "")
    elif accurate:
        mode_label = "frame-accurate re-encode"
    else:
        mode_label = "lossless stream copy"

    print(f"[Stage 4/4] Exporting {len(segments)} clip(s) ({mode_label}) to {export_dir}...", file=sys.stderr)
    for offset, seg in enumerate(segments):
        idx = start_index + offset
        start_ts = format_ffmpeg_timestamp(seg.start_sec)
        end_ts = format_ffmpeg_timestamp(seg.end_sec)
        clip_duration = f"{max(0.001, seg.end_sec - seg.start_sec):.3f}"

        if is_vertical:
            pre_crop: str | None = None
            if use_crop_bars:
                pre_crop = detect_black_bars_crop(input_video, seg.start_sec, seg.end_sec, src_dims=src_dims)
                if pre_crop:
                    print(f"[Stage 4/4] Detected black bars for clip {idx:02d}: {pre_crop}", file=sys.stderr)
                else:
                    print(f"[Stage 4/4] No black bars detected for clip {idx:02d}; keeping full frame.", file=sys.stderr)

            outputs = {fmt: _output_path(idx, seg, fmt) for fmt in target_formats}
            exported_together = all_vertical and export_all_presets(
                input_video, start_ts, clip_duration, list(outputs.values()), pre_crop, encoder
            )
            if all_vertical and not exported_together:
                print(
                    f"[FFmpeg] Exporting clip {idx:02d} presets one at a time instead...",
                    file=sys.stderr,
                )

            for fmt, out_path in outputs.items():
                if not exported_together:
                    filter_expr = f"{build_vertical_filter(fmt, pre_crop=pre_crop)}[v]"

                    def _build_vert(enc: str, _filt=filter_expr, _out=out_path) -> list[str]:
                        return [
                            "ffmpeg",
                            "-y",
                            "-hide_banner",
                            "-ss",
                            start_ts,
                            "-i",
                            str(input_video),
                            "-t",
                            clip_duration,
                            "-filter_complex",
                            _filt,
                            "-map",
                            "[v]",
                            "-map",
                            "0:a?",
                            *build_video_encode_args(enc),
                            "-c:a",
                            "aac",
                            "-ar",
                            "48000",
                            "-ac",
                            "2",
                            "-b:a",
                            "192k",
                            "-movflags",
                            "+faststart",
                            str(_out),
                        ]

                    run_ffmpeg_encode(_build_vert, encoder=encoder, label=out_path.name)
                print(
                    f"[Stage 4/4] Saved {out_path.name} ({format_mmss(seg.start_sec)} -> {format_mmss(seg.end_sec)})",
                    file=sys.stderr,
                )
            seg.output_file = ", ".join(str(path) for path in outputs.values())
        elif accurate:
            out_path = _output_path(idx, seg, output_format)
            out_name = out_path.name

            def _build_acc(enc: str, _out=out_path, _dur=clip_duration) -> list[str]:
                return [
                    "ffmpeg",
                    "-y",
                    "-hide_banner",
                    "-ss",
                    start_ts,
                    "-i",
                    str(input_video),
                    "-t",
                    _dur,
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0?",
                    *build_video_encode_args(enc),
                    "-c:a",
                    "aac",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-b:a",
                    "192k",
                    "-movflags",
                    "+faststart",
                    str(_out),
                ]

            run_ffmpeg_encode(_build_acc, encoder=encoder, label=out_name)
            seg.output_file = str(out_path)
            print(
                f"[Stage 4/4] Saved {out_name} ({format_mmss(seg.start_sec)} -> {format_mmss(seg.end_sec)})",
                file=sys.stderr,
            )
        else:
            out_path = _output_path(idx, seg, output_format)
            out_name = out_path.name
            cmd = [
                "ffmpeg",
                "-y",
                "-hide_banner",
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


def report_path_for(folder: Path, mode: str) -> Path:
    """One report per mode, so a manual cut never overwrites the AI analysis in the same folder."""
    return folder / f"clips_report_{mode}.json"


def write_report(
    report_path: Path,
    input_video: Path,
    mode: str,
    model_name: str | None,
    game_name: str | None,
    min_score: int | None,
    pad_seconds: float,
    duration: float | None,
    raw_clips: list[HighlightClip],
    exported_segments: list[PreparedSegment],
    output_format: str = "original",
    extra: dict[str, Any] | None = None,
) -> None:
    """Write clips_report_<mode>.json alongside the exported highlight clips."""
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_payload = {
        "input_video": str(input_video),
        "mode": mode,
        "output_format": output_format,
        "duration_seconds": duration,
        "model": model_name,
        "game": game_name,
        "min_score": min_score,
        "pad_seconds": pad_seconds,
        **(extra or {}),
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


def load_auto_report(report_path: Path) -> dict[str, Any]:
    """Load a saved AI report for --from-report."""
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise UsageError(f"Cannot read report {report_path}: {exc.strerror}") from None
    except ValueError:
        raise UsageError(f"Report is not valid JSON: {report_path}") from None
    if not isinstance(report, dict) or report.get("mode") != "auto" or not isinstance(report.get("detected_clips"), list):
        raise UsageError(f"--from-report needs a report from AI mode (clips_report_auto.json): {report_path}")
    return report


def export_auto_clips(
    args: argparse.Namespace,
    input_video: Path,
    out_folder: Path | None,
    target_folder: Path,
    duration: float | None,
    encoder: str,
    raw_clips: list[HighlightClip],
    model_name: str | None,
    game_name: str | None,
    token_usage: dict[str, int] | None,
    saved: dict[str, Any] | None = None,
) -> int:
    """Stage 4 for AI clips, whether fresh from Gemini or re-exported from a saved report.

    Each setting comes from the CLI if given, else from the saved report, else the default.
    """
    saved_options = saved or {}

    def _setting(cli_value: Any, key: str, default: Any) -> Any:
        if cli_value is not None:
            return cli_value
        return saved_options[key] if saved_options.get(key) is not None else default

    min_score = _setting(args.min_score, "min_score", DEFAULT_MIN_SCORE)
    pad_seconds = _setting(args.pad, "pad_seconds", DEFAULT_AI_PAD)
    merge_gap = _setting(args.merge_gap, "merge_gap_seconds", DEFAULT_AI_MERGE_GAP)
    max_clip_len = _setting(args.max_clip_len, "max_clip_len_seconds", DEFAULT_AI_MAX_CLIP_LEN)
    crop_bars = _setting(args.crop_bars, "crop_bars", False)
    sequential = _setting(args.sequential, "sequential", False)
    # Rule is vertical-only (all 4 presets, no 16:9 highlight cuts) unless a single --format is requested.
    cli_format = "all-vertical" if args.all_vertical else args.output_format
    output_format = _setting(cli_format, "output_format", "all-vertical")
    if output_format not in ("all-vertical", *OUTPUT_FORMATS):
        raise UsageError(f"Report has an unknown output_format: {output_format!r}")

    def _save_report(exported: list[PreparedSegment]) -> None:
        if args.no_report:
            return
        write_report(
            report_path=report_path_for(target_folder, "auto"),
            input_video=input_video,
            mode="auto",
            model_name=model_name,
            game_name=game_name,
            min_score=min_score,
            pad_seconds=pad_seconds,
            duration=duration,
            raw_clips=raw_clips,
            exported_segments=exported,
            output_format=output_format,
            extra={
                "merge_gap_seconds": merge_gap,
                "max_clip_len_seconds": max_clip_len,
                "crop_bars": crop_bars,
                "sequential": sequential,
                "token_usage": token_usage,
            },
        )

    if saved is None:
        # Save the paid analysis before cutting, so --dry-run or a failed export can be resumed.
        _save_report([])

    segments = prepare_segments(
        clips=raw_clips,
        min_score=min_score,
        pad_seconds=pad_seconds,
        duration=duration,
        merge_gap_seconds=merge_gap,
        max_clip_len=max_clip_len or None,
    )
    if args.dry_run:
        if saved is not None:
            print_segments(segments)
        print("[Dry Run] Skipping video cutting.", file=sys.stderr)
        return 0
    if not segments:
        print(f"[Stage 4/4] No clips met --min-score {min_score}. Nothing exported.", file=sys.stderr)
        return 0

    all_vertical = output_format == "all-vertical"
    exported = cut_segments(
        input_video,
        segments,
        args.output_dir.expanduser().resolve(),
        accurate=args.accurate,
        output_format="original" if all_vertical else output_format,
        crop_bars=crop_bars,
        all_vertical=all_vertical,
        sequential=sequential,
        start_index=args.start_index,
        out_folder=out_folder,
        encoder=encoder,
    )
    _save_report(exported)
    if saved is not None:
        export_dir = target_folder / ("horizontal" if output_format == "original" else "vertical")
        written = "\n".join(seg.output_file or "" for seg in exported)
        leftovers = sorted(path.name for path in export_dir.glob("*.mp4") if str(path) not in written)
        if leftovers:
            print(
                f"[Note] {export_dir} also holds files that are not part of this export: {', '.join(leftovers)}",
                file=sys.stderr,
            )
    return 0


def print_segments(segments: list[PreparedSegment]) -> None:
    """Print resolved segments as JSON on stdout."""
    print(
        json.dumps(
            [
                {
                    "start": format_mmss(seg.start_sec),
                    "end": format_mmss(seg.end_sec),
                    "title": seg.title,
                    "reason": seg.reason,
                }
                for seg in segments
            ],
            indent=2,
        )
    )


def build_parser() -> argparse.ArgumentParser:
    """Configure CLI arguments."""
    parser = argparse.ArgumentParser(
        description=(
            "Automatically find and cut highlight clips (vertical-only by default in AI mode), "
            "cut manual horizontal ranges (--clips), or trim+merge videos (--merge) using FFmpeg and Gemini. "
            "Never modifies source files."
        )
    )
    parser.add_argument(
        "input_video",
        type=Path,
        nargs="?",
        default=None,
        help="Path to the gameplay MP4 file (omit with --merge or --thumbnail; optional with --from-report).",
    )
    parser.add_argument(
        "--model",
        default="gemini-3.8-flash",
        help="Gemini model ID to use (default: gemini-3.8-flash; e.g. gemini-4-hydrogen, gemini-3.5-flash-lite).",
    )
    parser.add_argument(
        "--ai-timeout",
        type=float,
        default=DEFAULT_AI_TIMEOUT,
        help="Seconds to wait for each Gemini request before retrying once and then giving up (default: 300).",
    )
    parser.add_argument(
        "--game",
        default=None,
        help='Optional game title for prompt context (e.g. "Ghost of Tsushima", "Valorant").',
    )
    parser.add_argument(
        "--min-score",
        type=int,
        default=None,
        help="Minimum hype score (1-10) required to export a clip (default: 7).",
    )
    parser.add_argument(
        "--clips",
        nargs="+",
        default=None,
        help=(
            'Manual time ranges to cut directly without Gemini, e.g. "01:15-01:45" "03:10-03:50=boss-fight" '
            '"02:52-" (to the end).'
        ),
    )
    parser.add_argument(
        "--from-report",
        type=Path,
        default=None,
        help=(
            "Re-export AI clips from a saved clips_report_auto.json without calling Gemini. Settings you do not "
            "pass are taken from the report. Pass input_video too if the recording has moved."
        ),
    )
    parser.add_argument(
        "--merge",
        nargs="+",
        default=None,
        help=(
            "Trim and merge 2+ videos into one horizontal 16:9 file. "
            'Syntax: FILE, FILE@START-END, FILE@START-, FILE@-END (e.g. "04.mp4" "05.mp4@00:00-01:22").'
        ),
    )
    parser.add_argument(
        "--thumbnail",
        nargs="+",
        default=None,
        metavar="FILE@TIME",
        help=(
            "Save a full-resolution JPEG of the frame at TIME (within that file) into the video folder's "
            'thumbnails/, e.g. "horizontal/01.mp4@02:15" or "vertical/01_*.mp4@00:12" for every preset of clip 01.'
        ),
    )
    parser.add_argument(
        "--output-name",
        default=None,
        help="Optional plain filename, not a path, for --merge output (e.g. 01 or boss-fight.mp4).",
    )
    parser.add_argument(
        "--pad",
        type=float,
        default=None,
        help="Seconds of buffer before start_time and after end_time (default: 2 in AI mode, 0 with --clips).",
    )
    parser.add_argument(
        "--merge-gap",
        type=float,
        default=None,
        help=(
            "Merge overlapping/adjacent clips within N seconds, measured before padding "
            "(default: 3 in AI mode, disabled with --clips)."
        ),
    )
    parser.add_argument(
        "--max-clip-len",
        type=float,
        default=None,
        help=(
            "Do not merge neighbouring clips into one longer than N seconds, padding included "
            "(default: 60 in AI mode, no limit with --clips; 0 = no limit). Never shortens a single clip."
        ),
    )
    parser.add_argument(
        "--accurate",
        action="store_true",
        help="Re-encode cuts (GPU encoder with libx264 fallback + AAC) for frame-exact timestamps.",
    )
    parser.add_argument(
        "--cpu-encode",
        action="store_true",
        help="Disable GPU encoding (h264_nvenc, or h264_videotoolbox on macOS) and force libx264.",
    )
    parser.add_argument(
        "--format",
        dest="output_format",
        choices=OUTPUT_FORMATS,
        default=None,
        help=(
            "Single aspect-ratio preset: original, 9x16-crop, 9x16-blur, 9x16-4x5-blur, 9x16-1x1-blur. "
            "Defaults to 'original' for --clips/--merge, and to all 4 vertical presets (no 16:9 kept) in AI auto mode."
        ),
    )
    parser.add_argument(
        "--all-vertical",
        action="store_true",
        help="Export all 4 vertical 1080x1920 presets into vertical/ (no 16:9 highlight files kept).",
    )
    parser.add_argument(
        "--crop-bars",
        action=argparse.BooleanOptionalAction,
        default=None,
        help=(
            "Auto-detect and remove baked-in black letterbox/pillarbox bars before applying a vertical "
            "preset (e.g. cinemascope games like Hellblade II). Ignored for 'original'."
        ),
    )
    parser.add_argument(
        "--sequential",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="Use sequential numeric filenames (01.mp4 / 01_<preset>.mp4) inside horizontal/ or vertical/.",
    )
    parser.add_argument(
        "--start-index",
        type=int,
        default=1,
        help="Starting clip number for filenames (default: 1).",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_DIR / "output_clips",
        help="Base directory where clipped videos and reports are saved (default: ./output_clips).",
    )
    parser.add_argument(
        "--out-folder",
        type=Path,
        default=None,
        help="Explicit clip folder path (overrides <output-dir>/<input_stem>).",
    )
    parser.add_argument(
        "--no-report",
        action="store_true",
        help="Skip writing clips_report_<mode>.json. In AI mode this also gives up --from-report for this run.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Analyze/resolve timestamps and print JSON without cutting video files (AI mode still saves its report).",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return run(parser, args)
    except UsageError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


def run(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    is_merge = bool(args.merge)
    is_manual = bool(args.clips)
    is_thumbnail = bool(args.thumbnail)
    if sum((is_merge, is_manual, is_thumbnail, args.from_report is not None)) > 1:
        parser.error("Use only one of --clips, --merge, --thumbnail, or --from-report.")
    if is_thumbnail and args.input_video is not None:
        parser.error("Pass the video inside --thumbnail as FILE@TIME, not as input_video.")
    if args.start_index < 1:
        parser.error("--start-index must be >= 1.")
    if args.min_score is not None and not 1 <= args.min_score <= 10:
        parser.error("--min-score must be between 1 and 10.")
    for flag, value in (("--pad", args.pad), ("--merge-gap", args.merge_gap), ("--max-clip-len", args.max_clip_len)):
        if value is not None and value < 0:
            parser.error(f"{flag} must be non-negative.")
    if args.ai_timeout < 1:
        parser.error("--ai-timeout must be at least 1 second.")
    if args.input_video is None and not is_merge and not is_thumbnail and args.from_report is None:
        parser.error("input_video is required unless using --merge, --thumbnail, or --from-report.")

    ensure_ffmpeg_installed()
    resolved_output_dir = args.output_dir.expanduser().resolve()
    resolved_out_folder = args.out_folder.expanduser().resolve() if args.out_folder is not None else None

    if is_thumbnail:
        shots = parse_thumbnail_specs(args.thumbnail)
        print(json.dumps([{"video": str(clip), "time": format_mmss(time_sec)} for clip, time_sec in shots], indent=2))
        if args.dry_run:
            print("[Dry Run] Skipping thumbnails.", file=sys.stderr)
            return 0
        save_thumbnails(shots, resolved_output_dir, resolved_out_folder)
        return 0

    encoder = select_encoder(force_cpu=args.cpu_encode)

    if is_merge:
        if resolved_out_folder is None:
            resolved_out_folder = resolved_output_dir / "merged"
        parts = parse_merge_specs(args.merge)

        print(
            json.dumps(
                [
                    {
                        "video": str(p.video_path),
                        "start": format_mmss(p.start_sec) if p.start_sec is not None else "start",
                        "end": format_mmss(p.end_sec) if p.end_sec is not None else "end",
                    }
                    for p in parts
                ],
                indent=2,
            )
        )
        if args.dry_run:
            print("[Dry Run] Skipping merge.", file=sys.stderr)
            return 0

        merged_seg = merge_videos(
            parts=parts,
            out_folder=resolved_out_folder,
            accurate=args.accurate,
            sequential=bool(args.sequential),
            start_index=args.start_index,
            output_name=args.output_name,
            encoder=encoder,
        )
        if not args.no_report:
            write_report(
                report_path=report_path_for(resolved_out_folder, "merge"),
                input_video=parts[0].video_path,
                mode="merge",
                model_name=None,
                game_name=args.game,
                min_score=None,
                pad_seconds=0.0,
                duration=merged_seg.end_sec or None,
                raw_clips=[],
                exported_segments=[merged_seg],
                output_format="original",
            )
        return 0

    saved_report: dict[str, Any] | None = None
    if args.from_report is not None:
        saved_report_path = args.from_report.expanduser().resolve()
        saved_report = load_auto_report(saved_report_path)
        if resolved_out_folder is None:
            resolved_out_folder = saved_report_path.parent

    input_video = (args.input_video or Path(saved_report["input_video"])).expanduser().resolve()
    if not input_video.is_file():
        hint = " Pass its current path as input_video." if saved_report is not None and args.input_video is None else ""
        raise UsageError(f"Input video not found: {input_video}.{hint}")

    duration = get_video_duration(input_video)
    target_folder = resolved_out_folder if resolved_out_folder is not None else (resolved_output_dir / input_video.stem)

    if is_manual:
        output_format = args.output_format or "original"
        pad_seconds = args.pad if args.pad is not None else 0.0
        segments = parse_manual_clip_specs(
            raw_specs=args.clips,
            pad_seconds=pad_seconds,
            duration=duration,
            merge_gap_seconds=args.merge_gap,
            max_clip_len=args.max_clip_len or None,
        )
        print_segments(segments)
        if args.dry_run:
            print("[Dry Run] Skipping video cutting.", file=sys.stderr)
            return 0

        exported = cut_segments(
            input_video,
            segments,
            resolved_output_dir,
            accurate=args.accurate,
            output_format=output_format,
            crop_bars=bool(args.crop_bars),
            all_vertical=args.all_vertical,
            sequential=bool(args.sequential),
            start_index=args.start_index,
            out_folder=resolved_out_folder,
            encoder=encoder,
        )
        if not args.no_report:
            write_report(
                report_path=report_path_for(target_folder, "manual"),
                input_video=input_video,
                mode="manual",
                model_name=None,
                game_name=args.game,
                min_score=None,
                pad_seconds=pad_seconds,
                duration=duration,
                raw_clips=[],
                exported_segments=exported,
                output_format="all-vertical" if args.all_vertical else output_format,
            )
        return 0

    if saved_report is not None:
        saved_duration = saved_report.get("duration_seconds")
        if duration and saved_duration and abs(duration - saved_duration) > 1.0:
            print(
                f"[Warning] {input_video.name} is {duration:.0f}s but the report was made from a "
                f"{saved_duration:.0f}s video. Timestamps may not match.",
                file=sys.stderr,
            )
        return export_auto_clips(
            args,
            input_video,
            resolved_out_folder,
            target_folder,
            duration,
            encoder,
            raw_clips=validate_clips(saved_report["detected_clips"]),
            model_name=saved_report.get("model"),
            game_name=args.game or saved_report.get("game"),
            token_usage=saved_report.get("token_usage"),
            saved=saved_report,
        )

    load_dotenv(dotenv_path=PROJECT_DIR / ".env")
    load_dotenv()
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise UsageError("GEMINI_API_KEY is not set in .env or environment.")

    client = genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=round(args.ai_timeout * 1000)),  # Milliseconds.
    )
    proxy_path = PROJECT_DIR / "temp" / f"{slugify(input_video.stem, 32)}_{uuid.uuid4().hex[:8]}_proxy.mp4"
    uploaded_file: Any = None

    try:
        create_proxy_video(input_video, proxy_path)
        uploaded_file = upload_and_wait_active(client, proxy_path)
        raw_clips, token_usage = analyze_video_with_retry(
            client=client,
            uploaded_file=uploaded_file,
            model_name=args.model,
            game_name=args.game,
        )
        print(json.dumps([c.model_dump() for c in raw_clips], indent=2))
        return export_auto_clips(
            args,
            input_video,
            resolved_out_folder,
            target_folder,
            duration,
            encoder,
            raw_clips=raw_clips,
            model_name=args.model,
            game_name=args.game,
            token_usage=token_usage,
        )
    finally:
        if proxy_path.exists():
            try:
                proxy_path.unlink()
                print(f"[Cleanup] Deleted local proxy: {proxy_path.name}", file=sys.stderr)
            except OSError as exc:
                print(f"[Cleanup] Warning: failed to delete local proxy {proxy_path}: {exc}", file=sys.stderr)

        if uploaded_file is not None:
            delete_remote_file(client, uploaded_file.name)


if __name__ == "__main__":
    raise SystemExit(main())
