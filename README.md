# Gameplay Clipper

Turn raw gameplay recordings into clips that are ready to post. Point your AI coding agent at this repo, tell it what you want from each video, and get back one tidy folder: horizontal videos for YouTube, vertical versions for Shorts and Reels, titles, descriptions, and thumbnails if you ask for them.

It runs on your own PC with **FFmpeg**, uses the **Google Gemini API** (the free tier is enough) to find highlights, and never changes your original recordings. It is built for footage with game audio only, without microphone commentary.

![Your recordings and short instructions go to your agent. Gemini finds the best moments, FFmpeg cuts them, and the agent writes the titles. You get one tidy folder.](docs/how-it-works.svg)

## Why I built this

I play a lot of video games, and I wanted one place to keep my best moments. Not for views, just a record I can show my friends.

NVIDIA Instant Replay saved the gameplay, but I still had to find the good parts, cut them, and turn each one into a vertical video. I couldn't find an app that did this quickly, and even in Premiere Pro every clip adds more export time. So I built this.

I used it on my *Senua's Saga: Hellblade II* playthrough: 18 recordings, about 2.5 hours of gameplay. I got 10 horizontal videos and 13 highlights in 4 vertical versions each, and the video work took a little over 30 minutes on an RTX 5060. See the [full example](.agents/skills/gameplay-clipper-workflow/references/hellblade-2-example.md).

## Use it with your coding agent

Finish the [setup](#setup), open this repo in Claude Code, Antigravity, Codex, or Cursor, and say what you want from each video:

```text
Clip the videos in C:\Videos\Hellblade II

01 auto
02 till 8:15
03 6:39 to 9:55
04 full + 05 till 1:22, merge
```

`auto` lets Gemini find the highlights and exports vertical clips. Everything else is cut exactly as you say, without Gemini. You can also run every command yourself, see [Usage](#usage).

<details>
<summary><strong>See the full process</strong></summary>

![Detailed flow: the agent picks a route for each video. Auto finds highlights with Gemini and exports vertical clips. Timestamps, full copies, and merges export horizontal videos. Optional thumbnails and metadata follow.](docs/how-it-works-detailed.svg)

</details>

## Why it's fast (and different from typical clippers)

1. **Lossless stream copy instead of re-encoding (`-c copy`):** Most video editors and Python wrappers (like MoviePy) decode and re-encode every frame when exporting clips. `clipper.py` puts `-ss` and `-to` before `-i` with `-c copy`, so FFmpeg jumps directly to the timestamps and copies the compressed packets verbatim—exporting clips in ~1 second with zero quality loss.
2. **Tiny GPU-decoded proxy for AI analysis (`-hwaccel cuda` → `480p`, `1 fps`):** Instead of uploading multi-gigabyte raw recordings straight to an AI model, Stage 1 decodes on the GPU (`-hwaccel cuda`, with automatic CPU fallback) and compresses the video down to a lightweight `480p`, `1 fps` (Gemini's default sampling rate), mono `64k` AAC proxy just for Gemini to scan, while still cutting the final clips from your original full-resolution file.
3. **Zero-AI bypass in manual mode (`--clips`):** When you already know the timestamps (`A1–A2`, `B1–B2`), `--clips` skips proxy generation, upload, and Gemini inference completely—going straight to `-c copy`. *(Use `--accurate` only when you need frame-exact re-encoding.)*

## Features

- **4-Stage AI Highlight Pipeline (vertical-only by default):**
  1. **Fast Proxy (`temp/`):** Transcodes a lightweight 480p, 1 fps H.264 + 64k mono AAC proxy using CUDA hardware decoding (`-hwaccel cuda`) with automatic CPU fallback (macOS decodes on the CPU, which is faster there).
  2. **Upload & Poll:** Uploads the proxy to the Gemini Files API and polls until `ACTIVE`.
  3. **Structured Analysis:** Analyzes visual HUD/combat peaks and in-game audio cues with Pydantic-validated JSON output and exponential backoff on HTTP 429 rate limits, transient 5xx errors, and dropped or timed-out requests. Malformed clips are skipped with a warning.
  4. **Vertical Export & Cleanup:** Filters by `--min-score`, merges nearby/overlapping segments within 3s (never into a clip longer than `--max-clip-len`), pads timestamps, exports **every distinct vertical `1080×1920` preset** (up to 4) directly into `vertical/` (no intermediate 16:9 AI highlight files kept), writes `clips_report_auto.json` (with Gemini token counts), and deletes both local proxies and remote Gemini files in a `finally` block.
- **Manual Time-Range Clipping (`--clips`):** Cut user-specified `A1-A2`, `B1-B2` timestamps directly with FFmpeg into `horizontal/`—skipping proxy generation, Gemini uploads, and API calls completely.
- **Re-Export Without Gemini (`--from-report`):** Change the score threshold, padding, clip length, or format of a previous AI run from its saved report, with no upload and no tokens.
- **Multi-File Trim & Merge (`--merge`):** Combine 2+ videos (each full or trimmed via `FILE@START-END`, `FILE@START-`, `FILE@-END`) into one seamless horizontal `16:9` MP4 inside `horizontal/`.
- **Opt-In Vertical Export & Auto Black-Bar Cropping (`--format`, `--all-vertical`, `--crop-bars`):** Generate `1080×1920` H.264/AAC vertical clips for YouTube Shorts & Instagram Reels with optional automatic removal of baked-in letterbox/pillarbox black bars (via FFmpeg `cropdetect`) before applying blur/crop layouts. The picture is never enlarged. Exporting several presets decodes the source once and falls back to one export per preset if the GPU can't run them together.
- **GPU-Accelerated Frame-Exact Cuts (`--accurate`):** Uses `h264_nvenc` on NVIDIA GPUs or `h264_videotoolbox` on macOS (with automatic `libx264` CPU fallback) for fast frame-exact trims, merges, and vertical encodes.
- **Thumbnails (`--find-thumbnails`):** Shortlists sharp, well-lit frames from the raw recording. Your coding agent or Gemini picks the best, and they are saved without black bars, cropped around the action. Use `--thumbnail` to save one exact frame.
- **Cross-Agent Workflow Skill (`AGENTS.md` + `.agents/skills/`):** Ships a full reusable skill bundle covering source-file safety guardrails, session-start metadata and thumbnail opt-in checks, `horizontal/` & `vertical/` folder structure, and research-backed YouTube/Instagram title & metadata generation.

## Prerequisites

- **Python** 3.10+
- **FFmpeg** and **FFprobe** available on `PATH`
- **Gemini API key** in `.env` *(only required for AI highlight mode — the **free tier** from [Google AI Studio](https://aistudio.google.com/apikey) works fine! `--clips`, `--merge`, `--thumbnail`, and `--from-report` work completely offline, and `--find-thumbnails` does with `--agent-review`)*
- *(Optional)* NVIDIA GPU (NVDEC/NVENC) for faster proxies and encodes. Apple Silicon Macs use VideoToolbox encoding automatically

## Setup

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

On macOS:

```bash
brew install ffmpeg
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

The examples below use Windows paths. On macOS, run `python clipper.py` with the same flags.

Create a `.env` file in the project root:

```env
GEMINI_API_KEY=your_api_key_here
```

> **Free tier works fine:** No paid billing plan is required for AI highlight mode—you can grab a free API key from [Google AI Studio](https://aistudio.google.com/apikey). `clipper.py` includes exponential backoff for rate limits and server errors, and deletes uploaded proxies immediately in a `finally` block so you stay well under the Files API storage cap. `--clips`, `--merge`, `--thumbnail`, and `--from-report` require no API key at all, and `--find-thumbnails` only uses one for its optional Gemini review.

## Usage

### 1. AI Highlight Detection (Vertical-Only by Default)

Preview detected highlights without cutting video files (`--dry-run`):

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\path\to\replay.mp4" --game "Senua's Saga: Hellblade II" --crop-bars --sequential --out-folder "C:\path\to\output\07 - Boss Fight" --dry-run
```

The analysis is saved to `clips_report_auto.json` before anything is cut, even with `--dry-run`. Export from it, or re-export with different settings, without calling Gemini again:

```powershell
.\.venv\Scripts\python.exe clipper.py --from-report "C:\path\to\output\07 - Boss Fight\clips_report_auto.json" --min-score 8 --max-clip-len 45
```

Settings you don't pass (`--min-score`, `--pad`, `--merge-gap`, `--max-clip-len`, `--format`, `--crop-bars`, `--sequential`) are taken from the report. Pass the video path as well if the recording has moved. Files from an earlier export are never deleted; leftovers are listed.

Or detect and export in one go: the vertical presets into `<out-folder>/vertical/` (removing cinemascope black bars automatically, leaving zero 16:9 AI highlight files behind):

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\path\to\replay.mp4" --game "Senua's Saga: Hellblade II" --crop-bars --sequential --out-folder "C:\path\to\output\07 - Boss Fight"
```

### 2. Manual Time-Range Clipping (Horizontal 16:9)

Cut exact user-specified intervals (`START-END`, `START-` to the end, or `START-END=TITLE`, space- or comma-separated) without calling Gemini:

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\path\to\replay.mp4" --clips "00:00-08:15" --accurate --sequential --out-folder "C:\path\to\output\02 - Fight"
```

Use `--accurate` for frame-exact timestamped cuts (`h264_nvenc` GPU with `libx264` CPU fallback). On macOS the GPU encoder is `h264_videotoolbox`. Omit `--accurate` for instant lossless `-c copy` (ideal for untrimmed full-video copies).

### 3. Multi-File Trim & Merge (`--merge`)

Trim and concatenate 2+ recordings into one horizontal `16:9` file (`FILE`, `FILE@START-END`, `FILE@START-`, or `FILE@-END`):

```powershell
.\.venv\Scripts\python.exe clipper.py `
  --merge "C:\path\to\12.mp4@02:40-09:42" "C:\path\to\13.mp4@00:35-" "C:\path\to\14.mp4@-02:02" `
  --accurate --sequential `
  --out-folder "C:\path\to\output\12-14 - Freeing Sjavarrisi"
```

Parts with different resolutions are fitted to the first part's size, which requires `--accurate`. No output is ever allowed to overwrite an input video.

### 4. Vertical Presets & Auto Black-Bar Cropping

AI auto-clip mode exports the vertical presets below into `vertical/` by default (pass `--format <preset>` to export only one, or `--format original` if you explicitly want 16:9):

| `--format` Preset | Layout (all output `1080×1920`) | Best For |
| --- | --- | --- |
| `original` *(manual/merge default)* | Unchanged `16:9` aspect ratio | Standard YouTube videos and compilations |
| `9x16-crop` | Center crop, up to full screen (`1080×1920`) | Fast FPS action and tightly centered duels |
| `9x16-4x5-blur` | Center crop, up to `1080×1350`, over blurred background | Close-quarters third-person combat |
| `9x16-1x1-blur` | Center crop, up to `1080×1080`, over blurred background | Balanced framing for cinematic third-person games |
| `9x16-blur` | Full wide frame over blurred background | Vistas, cutscenes, and wide set-pieces |

**The picture is never enlarged**, because that only makes it softer. If the recording is not tall enough to fill a preset, it keeps its own height and the blurred background fills the rest. When that makes two presets look the same, only one is exported:

| Recording | Picture height | Exported by default |
| --- | --- | --- |
| 1080p with black bars (*Hellblade II*) | `802` | `9x16-1x1-blur`, `9x16-blur` |
| 1080p | `1080` | `9x16-1x1-blur`, `9x16-blur` |
| 1440p with the same black bars | about `1070` | `9x16-1x1-blur`, `9x16-blur` |
| 1440p | `1440` | All 4 (`9x16-crop` fills three quarters of the screen) |
| 4K, with or without black bars | `1604` to `2160` | All 4 |

To fill more of the screen, run the game and record it at a higher resolution.

Add `--crop-bars` when a game has baked-in black bars (e.g., `2.39:1` cinemascope letterboxing like *Hellblade II*). It strips the bars **before** building the foreground crop and blurred background. Detection samples 21 points across the whole recording with `cropdetect`, so dark scenes, fades, and brief subtitles don't skew it. Clips that fill the frame, such as full-screen cutscenes, are left uncropped. It is ignored for `--format original`.

### 5. Thumbnails (`--find-thumbnails`)

Optional, and never run unless you ask. After exporting clips, pass the report from the clip folder:

```powershell
.\.venv\Scripts\python.exe clipper.py --find-thumbnails "C:\path\to\output\07 - Boss Fight\clips_report_auto.json"
```

It scans the raw recording on your computer and shortlists 12 frames per clip, from all parts of the clip, in `thumbnails/candidates/`. Blurry, very dark, blown-out, and symbol-covered frames rank lower. Add `--thumb-style cinematic` to prefer still frames, or `--thumb-style action` to allow more movement. Who chooses depends on how you run it:

| You are using | Who reviews the frames | How |
| --- | --- | --- |
| Claude Code, Antigravity, or another coding agent | The agent, with no Gemini quota used | Ask for thumbnails. The skill adds `--agent-review` and `--pick` for you |
| The CLI on its own (or commands from a chat app) | Gemini, if `GEMINI_API_KEY` is set | Run the command above. It saves up to 3 per clip and tries up to 3 rounds of new frames |
| The CLI without a key | You | Open the candidates, then run the command again with `--pick` |

Each Gemini round is one request per clip, at roughly 13,000 tokens for 12 frames. If no frame is good enough, it says so instead of saving a weak one.

To choose frames yourself, name them with `--pick`. The number after `@` is where the action is, from `0` (left) to `1` (right):

```powershell
.\.venv\Scripts\python.exe clipper.py --find-thumbnails "C:\path\to\output\07 - Boss Fight\clips_report_auto.json" --pick v01-02 v02-08@0.45
```

Horizontal clips get a 16:9 image, up to 1920x1080, and vertical clips a 1080x1920 cover. As with clips, the picture is never enlarged. For a merged video, pass the merged file instead of a report. To search one moment, pass `"FILE@07:46-07:48"`.

#### One exact frame (`--thumbnail`)

Save the frame at a given time in a clip, exactly as it is. Use `*` to save the same moment for every vertical preset:

```powershell
.\.venv\Scripts\python.exe clipper.py --thumbnail "C:\path\to\output\02 - Fight\horizontal\01.mp4@02:15" "C:\path\to\output\07 - Boss Fight\vertical\01_*.mp4@00:12"
```

Images are saved as `thumbnails/01.jpg` and `thumbnails/01_<preset>.jpg` in each video folder. Running it again for the same clip replaces its image. For a video outside `horizontal/` or `vertical/`, such as a raw recording, they go to `<output-dir>/<video name>/thumbnails/` or `--out-folder`.

### Output Structure & Agent Skill

See [`AGENTS.md`](AGENTS.md) and the full skill bundle in [`.agents/skills/gameplay-clipper-workflow/`](.agents/skills/gameplay-clipper-workflow/SKILL.md) (compatible with Antigravity, Codex CLI, Cursor, and Gemini CLI; thin Claude Code pointers live in [`CLAUDE.md`](CLAUDE.md) and [`.claude/skills/gameplay-clipper-workflow/`](.claude/skills/gameplay-clipper-workflow/SKILL.md)) for:

- Source-file protection guardrails (never renames/modifies/deletes raw recordings)
- Session-start opt-in prompts for auto title & metadata generation, and for thumbnails
- Structured `horizontal/` & `vertical/` folders with sequential filenames (`01.mp4`, `01_<preset>.mp4`), one `metadata.md` per video subfolder, and opt-in `thumbnails/`
- One report per mode (`clips_report_auto.json`, `clips_report_manual.json`, `clips_report_merge.json`)
- Research-backed [YouTube SEO](.agents/skills/gameplay-clipper-workflow/references/youtube-seo.md) & [Instagram Reels](.agents/skills/gameplay-clipper-workflow/references/instagram-reels.md) guides
- Full real-world [18-video *Senua's Saga: Hellblade II* example](.agents/skills/gameplay-clipper-workflow/references/hellblade-2-example.md)

### CLI Options

| Flag | Default | Description |
| --- | --- | --- |
| `--model` | `gemini-3.8-flash` | Gemini model ID (`gemini-3.8-flash`, `gemini-4-hydrogen`, `gemini-3.5-flash-lite`) |
| `--ai-timeout` | `300` | Seconds to wait for each Gemini request. A timed-out request is retried once, then the run stops cleanly |
| `--game` | `None` | Game title passed into the analysis prompt for context |
| `--min-score` | `7` | Minimum hype score (`1`–`10`) required to export in AI mode |
| `--from-report` | `None` | Re-export AI clips from a saved `clips_report_auto.json` without calling Gemini |
| `--clips` | `None` | Manual ranges (`START-END`, `START-` to the end, or `START-END=TITLE`) to cut directly without Gemini |
| `--merge` | `None` | Trim & concatenate 2+ videos (`FILE`, `FILE@START-END`, `FILE@START-`, `FILE@-END`) |
| `--thumbnail` | `None` | Save the frame at `FILE@TIME` as a JPEG in `thumbnails/` (`*` in the file name matches several clips) |
| `--find-thumbnails` | `None` | Shortlist thumbnail frames for a `clips_report_*.json`, `FILE`, or `FILE@START-END`, then review them with Gemini if a key is set |
| `--agent-review` | `False` | With `--find-thumbnails`: never call Gemini; stop after the shortlist so an agent or you can choose |
| `--round` | `1` | With `--find-thumbnails`: which batch of 12 candidates to start from (`1`–`3`) |
| `--thumb-style` | `balanced` | With `--find-thumbnails`: `cinematic` prefers still frames, `action` allows more movement |
| `--pick` | `None` | With `--find-thumbnails`: finish the named candidates (`v02-08` or `v02-08@0.45`); `--format` changes the shape |
| `--output-name` | `None` | Explicit output filename for `--merge` (a plain filename, not a path) |
| `--pad` | `2` (AI) / `0` (manual) | Seconds of buffer added before start and after end |
| `--merge-gap` | `3` (AI) / disabled (manual) | Merge overlapping or nearby clips within `N` seconds (measured before padding) |
| `--max-clip-len` | `60` (AI) / no limit (manual) | Don't merge neighbours into a clip longer than `N` seconds, padding included (`0` = no limit). A single longer clip is kept whole, and neighbours kept apart can share a few seconds of padding |
| `--accurate` | `False` | Frame-exact re-encode (`h264_nvenc`, or `h264_videotoolbox` on macOS, w/ `libx264` CPU fallback + AAC) |
| `--cpu-encode` | `False` | Force `libx264` CPU encoding instead of the GPU encoder |
| `--format` | `all-vertical` (AI) / `original` (manual/merge) | Single aspect-ratio preset (`original`, `9x16-crop`, `9x16-blur`, `9x16-4x5-blur`, `9x16-1x1-blur`) |
| `--all-vertical` | `False` (auto-on in AI mode) | Export every vertical preset that looks different for this recording (up to 4) into `vertical/` (no 16:9 kept) |
| `--crop-bars` | `False` | Auto-detect and crop baked-in black letterbox/pillarbox bars before vertical formatting (`--no-crop-bars` turns off a setting saved in a report) |
| `--sequential` | `False` | Sequential numeric filenames (`01.mp4` / `01_<preset>.mp4`; `--no-sequential` turns off a setting saved in a report) |
| `--start-index` | `1` | Starting sequence number for clip filenames |
| `--out-folder` | `None` | Explicit clip subfolder path (overrides `<output-dir>/<input_stem>`) |
| `--output-dir` | `./output_clips` | Base directory for exported clips and reports |
| `--no-report` | `False` | Skip writing `clips_report_<mode>.json` (AI runs can then not be re-exported) |
| `--dry-run` | `False` | Print resolved/detected JSON timestamps without cutting files (AI mode still saves its report) |

## Tests

No GPU, API key, or video needed:

```bash
python -m unittest discover tests
```

## License

This project is licensed under the [MIT License](LICENSE).
