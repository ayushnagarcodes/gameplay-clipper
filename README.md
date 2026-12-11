# Video Clipper

Automated highlight clipper and fast manual range cutter for raw NVIDIA Instant Replay gameplay recordings (game audio only, no microphone commentary) using **FFmpeg** and the **Google Gemini API** (`google-genai`).

## Features

- **4-Stage AI Highlight Pipeline:**
  1. **Fast Proxy (`temp/`):** Transcodes a lightweight 480p, 2 fps H.264 + 64k mono AAC proxy using CUDA hardware decoding (`-hwaccel cuda`) with automatic CPU fallback.
  2. **Upload & Poll:** Uploads the proxy to the Gemini Files API and polls until `ACTIVE`.
  3. **Structured Analysis:** Analyzes visual HUD/combat peaks and in-game audio cues with Pydantic-validated JSON output and exponential backoff on HTTP 429 rate limits.
  4. **Lossless Cutting & Cleanup:** Filters by `--min-score`, pads timestamps, merges nearby/overlapping segments within 3s, cuts from the original high-res MP4 via `-c copy`, writes `clips_report.json`, and deletes both local proxies and remote Gemini files in a `finally` block.
- **Manual Time-Range Clipping (`--clips`):** Cut user-specified `A1-A2`, `B1-B2` timestamps directly with FFmpeg—skipping proxy generation, Gemini uploads, and API calls completely.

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
| `--output-dir` | `./output_clips` | Base directory for exported clips and `clips_report.json` |
| `--dry-run` | `False` | Print resolved/detected JSON timestamps without cutting files |

## License

This project is licensed under the [MIT License](LICENSE).
