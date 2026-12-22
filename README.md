# Video Clipper

Automated highlight clipper and fast manual range cutter for raw gameplay and video footage (game audio only, no microphone commentary) using **FFmpeg** and the **Google Gemini API** (`google-genai`).

## Why it's fast (and different from typical clippers)

1. **Lossless stream copy instead of re-encoding (`-c copy`):** Most video editors and Python wrappers (like MoviePy) decode and re-encode every frame when exporting clips. `clipper.py` puts `-ss` and `-to` before `-i` with `-c copy`, so FFmpeg jumps directly to the timestamps and copies the compressed packets verbatim—exporting clips in ~1 second with zero quality loss.
2. **Tiny GPU-decoded proxy for AI analysis (`-hwaccel cuda` → `480p`, `2 fps`):** Instead of uploading multi-gigabyte raw recordings straight to an AI model, Stage 1 decodes on the GPU (`-hwaccel cuda`, with automatic CPU fallback) and compresses the video down to a lightweight `480p`, `2 fps`, mono `64k` AAC proxy just for Gemini to scan, while still cutting the final clips from your original full-resolution file.
3. **Zero-AI bypass in manual mode (`--clips`):** When you already know the timestamps (`A1–A2`, `B1–B2`), `--clips` skips proxy generation, upload, and Gemini inference completely—going straight to `-c copy`. *(Use `--accurate` only when you need frame-exact re-encoding.)*

## Features

- **4-Stage AI Highlight Pipeline:**
  1. **Fast Proxy (`temp/`):** Transcodes a lightweight 480p, 2 fps H.264 + 64k mono AAC proxy using CUDA hardware decoding (`-hwaccel cuda`) with automatic CPU fallback.
  2. **Upload & Poll:** Uploads the proxy to the Gemini Files API and polls until `ACTIVE`.
  3. **Structured Analysis:** Analyzes visual HUD/combat peaks and in-game audio cues with Pydantic-validated JSON output and exponential backoff on HTTP 429 rate limits.
  4. **Lossless Cutting & Cleanup:** Filters by `--min-score`, pads timestamps, merges nearby/overlapping segments within 3s, cuts from the original high-res MP4 via `-c copy`, writes `clips_report.json`, and deletes both local proxies and remote Gemini files in a `finally` block.
- **Manual Time-Range Clipping (`--clips`):** Cut user-specified `A1-A2`, `B1-B2` timestamps directly with FFmpeg—skipping proxy generation, Gemini uploads, and API calls completely.
- **Opt-In Vertical Shorts/Reels Export (`--format` & `--crop-bars`):** Defaults to your original 16:9 lossless output. When requested, export `1080×1920` H.264/AAC vertical clips with optional automatic removal of baked-in letterbox/pillarbox black bars (via FFmpeg `cropdetect`) before applying blur/crop layouts.

## Prerequisites

- **Python** 3.10+
- **FFmpeg** and **FFprobe** available on `PATH`
- **Gemini API key** in `.env` *(only required for AI highlight mode; `--clips` works offline)*
- *(Optional)* NVIDIA GPU with NVDEC support for faster proxy creation

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Create a `.env` file in the project root:

```env
GEMINI_API_KEY=your_api_key_here
```

## Usage

### 1. AI Highlight Detection

Preview detected highlights without cutting video files (`--dry-run`):

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\path\to\replay.mp4" --game "Senua's Saga: Hellblade II" --dry-run
```

Export highlight clips:

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\path\to\replay.mp4" --game "Senua's Saga: Hellblade II" --output-dir "C:\path\to\output"
```

### 2. Manual Time-Range Clipping

Cut exact user-specified intervals (`START-END` or `START-END=TITLE`, space- or comma-separated) without calling Gemini:

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\path\to\replay.mp4" --clips "01:15-01:45=intro" "03:10-03:50=boss-fight" --output-dir "C:\path\to\output"
```

Use `--accurate` if you need frame-exact cuts instead of fast lossless `-c copy` keyframe snapping.

### 3. Vertical Export for YouTube Shorts & Instagram Reels (Optional)

By default, `clipper.py` exports your original `16:9` aspect ratio losslessly. Pass `--format` to generate `1080×1920` vertical clips (appends `_<preset>` to filenames so original `16:9` exports are never overwritten):

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\path\to\replay.mp4" --clips "05:22-05:52=duel" --format 9x16-1x1-blur --crop-bars --output-dir "C:\path\to\output"
```

| `--format` Preset | Layout (all output `1080×1920`) | Best For |
| --- | --- | --- |
| `original` *(default)* | Unchanged aspect ratio, lossless `-c copy` | Standard YouTube videos and compilations |
| `9x16-crop` | Full-screen center crop | Fast FPS action and tightly centered duels |
| `9x16-4x5-blur` | Centered `4:5` crop over blurred background | Close-quarters third-person combat |
| `9x16-1x1-blur` | Centered `1:1` square crop over blurred background | Balanced framing for cinematic third-person games |
| `9x16-blur` | Full wide frame over blurred background | Vistas, cutscenes, and wide set-pieces |

Add `--crop-bars` when a game has baked-in black bars (e.g., `2.39:1` cinemascope letterboxing like *Hellblade II*). It samples 7 frames per clip with `cropdetect` (ignoring rare fades and brief subtitles inside the bars) and strips the bars **before** building the foreground crop and blurred background. It is ignored for `--format original`.

### CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `--model` | `gemini-3.8-flash` | Gemini model ID (`gemini-3.8-flash`, `gemini-4-hydrogen`, `gemini-3.5-flash-lite`) |
| `--game` | `None` | Game title passed into the analysis prompt for context |
| `--min-score` | `7` | Minimum hype score (`1`–`10`) required to export in AI mode |
| `--clips` | `None` | Manual ranges (`START-END` or `START-END=TITLE`) to cut directly without Gemini |
| `--pad` | `2` (AI) / `0` (manual) | Seconds of buffer added before start and after end |
| `--merge-gap` | `3` (AI) / disabled (manual) | Merge overlapping or nearby clips within `N` seconds |
| `--accurate` | `False` | Re-encode (`libx264`/`aac`) for frame-exact cuts instead of lossless `-c copy` |
| `--format` | `original` | Output aspect-ratio preset (`original`, `9x16-crop`, `9x16-blur`, `9x16-4x5-blur`, `9x16-1x1-blur`) |
| `--crop-bars` | `False` | Auto-detect and crop baked-in black letterbox/pillarbox bars before vertical formatting |
| `--output-dir` | `./output_clips` | Base directory for exported clips and `clips_report.json` |
| `--dry-run` | `False` | Print resolved/detected JSON timestamps without cutting files |

## License

This project is licensed under the [MIT License](LICENSE).
