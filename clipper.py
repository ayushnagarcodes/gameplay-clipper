"""Automated highlight clipper for raw gameplay recordings using FFmpeg and Gemini."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from google import genai
from google.genai import types
from google.genai.errors import APIError
from pydantic import BaseModel, Field

PROJECT_DIR = Path(__file__).resolve().parent

VERTICAL_FORMATS = (
    "9x16-crop",
    "9x16-blur",
    "9x16-4x5-blur",
    "9x16-1x1-blur",
)
OUTPUT_FORMATS = ("original", *VERTICAL_FORMATS)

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
    hype_score: int | None
    source_clips: list[dict[str, Any]]
    output_file: str | None = None


def parse_timestamp(ts: str) -> float:
    """Parse SS(.ms), MM:SS(.ms), or HH:MM:SS(.ms) into total seconds."""
    cleaned = ts.strip()
    parts = cleaned.split(":")
    if len(parts) == 1:
        return float(parts[0])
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


def build_padded_segment(
    raw_start: float,
    raw_end: float,
    title: str,
    event_type: str,
    reason: str,
    hype_score: int | None,
    source_clip: dict[str, Any],
    pad_seconds: float,
    duration: float | None,
) -> PreparedSegment | None:
    """Clamp and pad a raw [start, end] interval against video duration."""
    if raw_end <= raw_start:
        return None
    start_sec = max(0.0, raw_start - pad_seconds)
    end_sec = raw_end + pad_seconds
    if duration is not None:
        start_sec = min(start_sec, duration)
        end_sec = min(end_sec, duration)
    if end_sec <= start_sec:
        return None
    return PreparedSegment(
        start_sec=start_sec,
        end_sec=end_sec,
        title=slugify(title),
        event_type=event_type,
        reason=reason,
        hype_score=hype_score,
        source_clips=[source_clip],
    )


def merge_segments(segments: list[PreparedSegment], merge_gap_seconds: float) -> list[PreparedSegment]:
    """Sort and merge segments that overlap or sit within merge_gap_seconds."""
    if not segments:
        return []

    ordered = sorted(segments, key=lambda seg: (seg.start_sec, seg.end_sec))
    merged: list[PreparedSegment] = [ordered[0]]

    for current in ordered[1:]:
        prev = merged[-1]
        if current.start_sec <= prev.end_sec + merge_gap_seconds:
            prev.end_sec = max(prev.end_sec, current.end_sec)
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


def prepare_segments(
    clips: list[HighlightClip],
    min_score: int,
    pad_seconds: float,
    duration: float | None,
    merge_gap_seconds: float | None = 3.0,
) -> list[PreparedSegment]:
    """Filter AI clips by score, apply padding, and optionally merge nearby segments."""
    qualified: list[PreparedSegment] = []
    for clip in clips:
        if clip.hype_score < min_score:
            continue
        seg = build_padded_segment(
            raw_start=parse_timestamp(clip.start_time),
            raw_end=parse_timestamp(clip.end_time),
            title=clip.title,
            event_type=clip.event_type,
            reason=clip.reason,
            hype_score=clip.hype_score,
            source_clip=clip.model_dump(),
            pad_seconds=pad_seconds,
            duration=duration,
        )
        if seg is not None:
            qualified.append(seg)

    if merge_gap_seconds is None:
        return qualified
    return merge_segments(qualified, merge_gap_seconds)


def parse_manual_clip_specs(
    raw_specs: list[str],
    pad_seconds: float,
    duration: float | None,
    merge_gap_seconds: float | None = None,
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

        if "-" not in range_part:
            raise ValueError(f"Invalid clip range {token!r}. Expected START-END (e.g. 01:15-01:45 or 01:15-01:45=intro).")

        start_str, end_str = range_part.split("-", 1)
        raw_start = parse_timestamp(start_str)
        raw_end = parse_timestamp(end_str)
        if raw_end <= raw_start:
            raise ValueError(f"Clip end time must be after start time in {token!r}.")

        resolved_title = label.strip() if label and label.strip() else (
            f"clip_{format_filename_time(raw_start)}_to_{format_filename_time(raw_end)}"
        )
        seg = build_padded_segment(
            raw_start=raw_start,
            raw_end=raw_end,
            title=resolved_title,
            event_type="manual",
            reason=f"User-specified range {start_str.strip()} -> {end_str.strip()}",
            hype_score=None,
            source_clip={
                "start_time": start_str.strip(),
                "end_time": end_str.strip(),
                "title": slugify(resolved_title),
            },
            pad_seconds=pad_seconds,
            duration=duration,
        )
        if seg is None:
            raise ValueError(f"Clip range {token!r} falls outside the video duration.")
        segments.append(seg)

    if merge_gap_seconds is not None:
        return merge_segments(segments, merge_gap_seconds)
    return segments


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
        return f"{prefix}scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1"
    if output_format == "9x16-blur":
        fg_filter = "scale=1080:1920:force_original_aspect_ratio=decrease"
    elif output_format == "9x16-4x5-blur":
        fg_filter = "scale=1080:1350:force_original_aspect_ratio=increase,crop=1080:1350"
    elif output_format == "9x16-1x1-blur":
        fg_filter = "scale=1080:1080:force_original_aspect_ratio=increase,crop=1080:1080"
    else:
        raise ValueError(f"Unsupported vertical output format: {output_format!r}")

    return (
        f"{prefix}split=2[bg][fg];"
        "[bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,"
        "boxblur=10:2,scale=1080:1920,eq=brightness=-0.08[bgb];"
        f"[fg]{fg_filter}[fgc];"
        "[bgb][fgc]overlay=(W-w)/2:(H-h)/2,setsar=1"
    )


def is_nvenc_available() -> bool:
    """Return True if FFmpeg reports h264_nvenc encoder support."""
    res = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
    return res.returncode == 0 and "h264_nvenc" in res.stdout


def build_video_encode_args(use_nvenc: bool) -> list[str]:
    """Return H.264 encode flags for NVENC (fast GPU) or libx264 (CPU fallback)."""
    if use_nvenc:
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
    cmd_builder: Any,
    prefer_nvenc: bool,
    label: str,
) -> None:
    """Execute an FFmpeg encode trying h264_nvenc first and falling back to libx264 on failure."""
    if prefer_nvenc:
        nvenc_cmd = cmd_builder(True)
        res = subprocess.run(nvenc_cmd, capture_output=True, text=True)
        if res.returncode == 0:
            return
        print(
            f"[FFmpeg] h264_nvenc failed for {label}; falling back to libx264 CPU encode...",
            file=sys.stderr,
        )
        cpu_cmd = cmd_builder(False)
        cpu_res = subprocess.run(cpu_cmd, capture_output=True, text=True)
        if cpu_res.returncode != 0:
            raise RuntimeError(
                f"FFmpeg failed encoding {label}.\n"
                f"NVENC stderr:\n{res.stderr.strip()}\n"
                f"CPU stderr:\n{cpu_res.stderr.strip()}"
            )
        return

    cpu_cmd = cmd_builder(False)
    cpu_res = subprocess.run(cpu_cmd, capture_output=True, text=True)
    if cpu_res.returncode != 0:
        raise RuntimeError(f"FFmpeg failed encoding {label}:\n{cpu_res.stderr.strip()}")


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
        start_sec: float | None = None
        end_sec: float | None = None
        if "@" in cleaned:
            path_str, range_str = cleaned.rsplit("@", 1)
            if "-" not in range_str:
                raise ValueError(
                    f"Invalid merge range {spec!r}. Expected FILE@START-END, FILE@START-, or FILE@-END."
                )
            start_str, end_str = range_str.split("-", 1)
            start_sec = parse_timestamp(start_str) if start_str.strip() else None
            end_sec = parse_timestamp(end_str) if end_str.strip() else None
            if start_sec is not None and end_sec is not None and end_sec <= start_sec:
                raise ValueError(f"Merge part end time must be after start time in {spec!r}.")
        else:
            path_str = cleaned

        video_path = Path(path_str.strip()).expanduser().resolve()
        if not video_path.is_file():
            raise FileNotFoundError(f"Merge input video not found: {video_path}")
        parts.append(MergePart(video_path=video_path, start_sec=start_sec, end_sec=end_sec, raw_spec=spec))

    if len(parts) < 2:
        raise ValueError("--merge requires at least 2 input video specifications.")
    return parts


def merge_videos(
    parts: list[MergePart],
    out_folder: Path,
    accurate: bool = False,
    sequential: bool = False,
    start_index: int = 1,
    output_name: str | None = None,
    prefer_nvenc: bool = True,
) -> PreparedSegment:
    """Trim (if requested) and concatenate multiple videos into one horizontal 16:9 MP4.

    Never modifies source files. When accurate=True, re-encodes every part with identical
    H.264/AAC settings (trying h264_nvenc first with libx264 fallback) before concatenating
    so joins are frame-exact and seamless.
    """
    horiz_folder = out_folder / "horizontal"
    horiz_folder.mkdir(parents=True, exist_ok=True)

    if output_name:
        clean_name = output_name if output_name.lower().endswith(".mp4") else f"{output_name}.mp4"
    elif sequential:
        clean_name = f"{start_index:02d}.mp4"
    else:
        clean_name = f"{start_index:02d}_merged.mp4"
    out_path = horiz_folder / clean_name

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
                raise ValueError(f"Merge part {part.raw_spec!r} falls outside the video duration.")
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
                def _build_cmd(use_nvenc: bool, _part=part, _start=start_ts, _dur=clip_dur, _out=part_out) -> list[str]:
                    cmd = ["ffmpeg", "-y", "-hide_banner"]
                    if _part.start_sec is not None:
                        cmd.extend(["-ss", _start])
                    cmd.extend(["-i", str(_part.video_path)])
                    if _dur is not None:
                        cmd.extend(["-t", _dur])
                    cmd.extend([
                        "-map", "0:v:0",
                        "-map", "0:a:0?",
                        *build_video_encode_args(use_nvenc),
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
                run_ffmpeg_encode(_build_cmd, prefer_nvenc=prefer_nvenc, label=part_out.name)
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
    prefer_nvenc: bool = True,
) -> list[PreparedSegment]:
    """Cut prepared segments from the original video (never modifies source files).

    - When all_vertical=True or output_format is a 9x16-* preset: writes ONLY vertical
      1080x1920 H.264/AAC outputs into <folder>/vertical/ (no intermediate 16:9 files kept).
    - When output_format == 'original' and not all_vertical: writes 16:9 outputs into
      <folder>/horizontal/ (when sequential/out_folder is used) or directly in <output_dir>/<stem>.
    """
    clip_folder = out_folder if out_folder is not None else (output_dir / input_video.stem)
    clip_folder.mkdir(parents=True, exist_ok=True)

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
        score_suffix = f"_score{seg.hype_score}" if seg.hype_score is not None else ""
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

            saved_paths: list[str] = []
            for fmt in target_formats:
                if sequential:
                    out_name = f"{idx:02d}_{fmt}.mp4"
                else:
                    out_name = f"{idx:02d}_{seg.title}{score_suffix}_{fmt}.mp4"
                out_path = export_dir / out_name
                filter_expr = f"{build_vertical_filter(fmt, pre_crop=pre_crop)}[v]"

                def _build_vert(use_nvenc: bool, _filt=filter_expr, _out=out_path) -> list[str]:
                    return [
                        "ffmpeg",
                        "-y",
                        "-hide_banner",
                        "-ss",
                        start_ts,
                        "-i",
                        str(input_video),
                        "-t",
                        clip_dur_val,
                        "-filter_complex",
                        _filt,
                        "-map",
                        "[v]",
                        "-map",
                        "0:a?",
                        *build_video_encode_args(use_nvenc),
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

                clip_dur_val = clip_duration
                run_ffmpeg_encode(_build_vert, prefer_nvenc=prefer_nvenc, label=out_name)
                saved_paths.append(str(out_path))
                print(
                    f"[Stage 4/4] Saved {out_name} ({format_mmss(seg.start_sec)} -> {format_mmss(seg.end_sec)})",
                    file=sys.stderr,
                )
            seg.output_file = saved_paths[0] if len(saved_paths) == 1 else ", ".join(saved_paths)
        elif accurate:
            out_name = f"{idx:02d}.mp4" if sequential else f"{idx:02d}_{seg.title}{score_suffix}.mp4"
            out_path = export_dir / out_name

            def _build_acc(use_nvenc: bool, _out=out_path, _dur=clip_duration) -> list[str]:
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
                    *build_video_encode_args(use_nvenc),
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

            run_ffmpeg_encode(_build_acc, prefer_nvenc=prefer_nvenc, label=out_name)
            seg.output_file = str(out_path)
            print(
                f"[Stage 4/4] Saved {out_name} ({format_mmss(seg.start_sec)} -> {format_mmss(seg.end_sec)})",
                file=sys.stderr,
            )
        else:
            out_name = f"{idx:02d}.mp4" if sequential else f"{idx:02d}_{seg.title}{score_suffix}.mp4"
            out_path = export_dir / out_name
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
) -> None:
    """Write clips_report.json alongside the exported highlight clips."""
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
        help="Path to the gameplay MP4 file (omitted when using --merge).",
    )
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
        "--clips",
        nargs="+",
        default=None,
        help='Manual time ranges to cut directly without Gemini, e.g. "01:15-01:45" "03:10-03:50=boss-fight".',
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
        "--output-name",
        default=None,
        help="Optional explicit filename for --merge output (e.g. 01 or boss-fight.mp4).",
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
        help="Merge overlapping/adjacent clips within N seconds (default: 3 in AI mode, disabled with --clips).",
    )
    parser.add_argument(
        "--accurate",
        action="store_true",
        help="Re-encode cuts (h264_nvenc with libx264 fallback + AAC) for frame-exact timestamps.",
    )
    parser.add_argument(
        "--cpu-encode",
        action="store_true",
        help="Disable h264_nvenc GPU encoding and force libx264 CPU encoding for re-encodes.",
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
        action="store_true",
        help=(
            "Auto-detect and remove baked-in black letterbox/pillarbox bars before applying a vertical "
            "preset (e.g. cinemascope games like Hellblade II). Ignored for 'original'."
        ),
    )
    parser.add_argument(
        "--sequential",
        action="store_true",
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
        help="Base directory where clipped videos and clips_report.json are saved (default: ./output_clips).",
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
        help="Skip writing clips_report.json (useful when appending extra vertical exports to an existing folder).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Analyze/resolve timestamps and print JSON without cutting video files.",
    )
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    is_merge = bool(args.merge)
    is_manual = bool(args.clips)
    if is_merge and is_manual:
        parser.error("Use either --clips or --merge, not both.")
    if args.start_index < 1:
        parser.error("--start-index must be >= 1.")

    resolved_output_dir = args.output_dir.expanduser().resolve()
    resolved_out_folder = args.out_folder.expanduser().resolve() if args.out_folder is not None else None
    prefer_nvenc = (not args.cpu_encode) and is_nvenc_available()

    if is_merge:
        if resolved_out_folder is None:
            resolved_out_folder = resolved_output_dir / "merged"
        try:
            parts = parse_merge_specs(args.merge)
        except (ValueError, FileNotFoundError) as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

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
            sequential=args.sequential,
            start_index=args.start_index,
            output_name=args.output_name,
            prefer_nvenc=prefer_nvenc,
        )
        if not args.no_report:
            write_report(
                report_path=resolved_out_folder / "clips_report.json",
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

    if args.input_video is None:
        parser.error("input_video is required unless using --merge.")

    pad_seconds = args.pad if args.pad is not None else (0.0 if is_manual else 2.0)
    merge_gap = args.merge_gap if args.merge_gap is not None else (None if is_manual else 3.0)

    if not 1 <= args.min_score <= 10:
        parser.error("--min-score must be between 1 and 10.")
    if pad_seconds < 0:
        parser.error("--pad must be non-negative.")
    if merge_gap is not None and merge_gap < 0:
        parser.error("--merge-gap must be non-negative.")

    input_video: Path = args.input_video.expanduser().resolve()
    if not input_video.is_file():
        print(f"Error: Input video not found: {input_video}", file=sys.stderr)
        return 1

    duration = get_video_duration(input_video)
    target_folder = resolved_out_folder if resolved_out_folder is not None else (resolved_output_dir / input_video.stem)

    if is_manual:
        all_vertical = bool(args.all_vertical)
        output_format = args.output_format or "original"
        try:
            segments = parse_manual_clip_specs(
                raw_specs=args.clips,
                pad_seconds=pad_seconds,
                duration=duration,
                merge_gap_seconds=merge_gap,
            )
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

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
        if args.dry_run:
            print("[Dry Run] Skipping video cutting.", file=sys.stderr)
            return 0

        exported = cut_segments(
            input_video,
            segments,
            resolved_output_dir,
            accurate=args.accurate,
            output_format=output_format,
            crop_bars=args.crop_bars,
            all_vertical=all_vertical,
            sequential=args.sequential,
            start_index=args.start_index,
            out_folder=resolved_out_folder,
            prefer_nvenc=prefer_nvenc,
        )
        if not args.no_report:
            write_report(
                report_path=target_folder / "clips_report.json",
                input_video=input_video,
                mode="manual",
                model_name=None,
                game_name=args.game,
                min_score=None,
                pad_seconds=pad_seconds,
                duration=duration,
                raw_clips=[],
                exported_segments=exported,
                output_format="all-vertical" if all_vertical else output_format,
            )
        return 0

    # AI auto-clip mode: rule is vertical-only (all 4 presets by default, no 16:9 highlight cuts kept)
    # unless the caller explicitly requests a single --format.
    all_vertical = bool(args.all_vertical) or (args.output_format is None)
    output_format = args.output_format or "all-vertical"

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
            pad_seconds=pad_seconds,
            duration=duration,
            merge_gap_seconds=merge_gap,
        )
        if not segments:
            print(
                f"[Stage 4/4] No clips met --min-score {args.min_score}. Nothing exported.",
                file=sys.stderr,
            )
            if not args.no_report:
                write_report(
                    report_path=target_folder / "clips_report.json",
                    input_video=input_video,
                    mode="auto",
                    model_name=args.model,
                    game_name=args.game,
                    min_score=args.min_score,
                    pad_seconds=pad_seconds,
                    duration=duration,
                    raw_clips=raw_clips,
                    exported_segments=[],
                    output_format=output_format,
                )
            return 0

        exported = cut_segments(
            input_video,
            segments,
            resolved_output_dir,
            accurate=args.accurate,
            output_format="original" if all_vertical else output_format,
            crop_bars=args.crop_bars,
            all_vertical=all_vertical,
            sequential=args.sequential,
            start_index=args.start_index,
            out_folder=resolved_out_folder,
            prefer_nvenc=prefer_nvenc,
        )
        if not args.no_report:
            write_report(
                report_path=target_folder / "clips_report.json",
                input_video=input_video,
                mode="auto",
                model_name=args.model,
                game_name=args.game,
                min_score=args.min_score,
                pad_seconds=pad_seconds,
                duration=duration,
                raw_clips=raw_clips,
                exported_segments=exported,
                output_format=output_format,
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
