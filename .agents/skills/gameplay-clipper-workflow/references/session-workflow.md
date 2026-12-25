# Session Workflow Playbook

Step-by-step procedure for running a complete clipping session using `clipper.py`.

## Stage 1: Session Intake & Opt-In Confirmation

At the start of a new clipping session, always ask/confirm:

1. **Title & metadata opt-in:** Do you want auto title & metadata generation (`metadata.md` per video subfolder) with structured `horizontal/` and `vertical/` folders?
2. **Source & output paths:** Confirm the raw footage folder (read-only) and target output root (e.g., `C:\Users\ayush\Videos\gameplay-clipper\<Game Name>`).
3. **Black bars check (only if any `auto` / vertical clip is requested):** Note whether the game has baked-in letterbox/pillarbox bars (if unsure, run a quick `cropdetect` check on one clip).

> **Reminder:** Never rename, move, or edit raw source files.

## Stage 2: Inventory & Instruction Parsing

1. List all files in the source folder (sorted numerically/alphabetically) and map each serial number (`01`, `02`, ...) to its exact filename.
2. Check if any output folders already exist (resume work instead of re-running completed AI detections unless asked). If a folder has a `clips_report_auto.json`, continue with `--from-report` (template G), including after a failed export or a `--dry-run`.
3. Classify every instruction:
   - `auto` / `auto clip` / `ai clip` → AI highlight detection → **vertical-only** (all 4 presets in `vertical/`, **no 16:9 kept**).
   - `till MM:SS` → manual cut `00:00-MM:SS` with `--accurate`.
   - `MM:SS to MM:SS` → manual cut `MM:SS-MM:SS` with `--accurate`.
   - `MM:SS to end` → manual cut `MM:SS-` with `--accurate`.
   - `full` → untouched full-length copy (lossless `-c copy`, no `--accurate` needed since there are no trim points).
   - `merge` → combine 2+ specs with `--merge`, using `--accurate` whenever any part is trimmed (ensures identical H.264/AAC codec parameters and frame-exact joins).
   - `full` + `auto` (hybrid) → full 16:9 copy into `horizontal/01.mp4` **and** AI auto-detection into `vertical/`.

## Stage 3: Game & SEO Research

Before creating renamed output folders or writing `metadata.md`:

1. Search the web for the game's official **chapter/mission list**, **boss names**, **key characters**, and **locations** (e.g., IGN wikis/walkthroughs, official wikis).
2. Verify canonical spellings vs common search variants (e.g., `Sjávarrisi` vs `Sjavarrisi` / `Sjavarissi`, `Draugr` vs `Draugars`).
3. Draft concise, hook-first titles (≤ 60 chars) following [`youtube-seo.md`](youtube-seo.md) and captions/hashtags following [`instagram-reels.md`](instagram-reels.md).

## Stage 4: Pre-Flight Technical Check (for vertical exports)

If the session includes any vertical export, check one representative video with `cropdetect` (or let `--crop-bars` auto-detect per clip):

```powershell
ffmpeg -hide_banner -ss 00:05:30 -i "source.mp4" -frames:v 10 -vf "cropdetect=limit=24:round=2:reset=0" -an -f null -
```

- If active height/width is smaller than the container (e.g. `1920x802` inside `1920x1080` for 2.39:1 cinemascope), pass `--crop-bars` on vertical exports.
- `clipper.py`'s `--crop-bars` samples 7 evenly spaced positions across each clip and takes the **most frequent** crop box (tie-breaking toward larger area), so fade-to-black frames and brief subtitles inside black bars do not skew detection.

## Stage 5: CLI Command Templates

Run from the repository root with `.venv\Scripts\python.exe` (macOS: `.venv/bin/python`, `\` instead of a backtick for line continuation).

### A. AI Auto-Clip (vertical-only, all 4 presets, no 16:9 kept)

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\source\07 - Fight.mp4" `
  --game "Senua's Saga: Hellblade II" `
  --crop-bars `
  --sequential `
  --out-folder "C:\output\Senua's Saga Hellblade II\07 - Researched Title"
```

*(AI mode defaults to `--all-vertical`, saving `01_9x16-crop.mp4`, `01_9x16-blur.mp4`, `01_9x16-4x5-blur.mp4`, `01_9x16-1x1-blur.mp4`, ... inside `vertical/` and keeping zero 16:9 AI highlight files.)*

If Gemini does not answer, the run stops after two `--ai-timeout` waits (default `300`s each) and cleans up after itself. Retry later or with another `--model` instead of killing the process, which would leave the uploaded proxy behind.

### B. Converting Already-Cut 16:9 AI Clips to Vertical (then deleting intermediates)

When resuming a folder where 16:9 AI cuts were previously exported:

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\output\...\01_clip.mp4" `
  --clips "00:00-" `
  --all-vertical `
  --crop-bars `
  --sequential `
  --start-index 1 `
  --no-report `
  --out-folder "C:\output\...\01 - Researched Title"
```

After verifying all 4 vertical files exist and pass `ffprobe`, remove the old **intermediate output** 16:9 highlight MP4s (never delete raw source files!).

### C. Manual Horizontal Cut (frame-exact `--accurate` via GPU)

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\source\02 - Fight.mp4" `
  --clips "00:00-08:15" `
  --accurate `
  --sequential `
  --out-folder "C:\output\Senua's Saga Hellblade II\02 - Researched Title"
```

### D. Full Untrimmed Horizontal Copy (lossless instant copy)

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\source\11 - Allies.mp4" `
  --clips "00:00-" `
  --sequential `
  --out-folder "C:\output\Senua's Saga Hellblade II\11 - Researched Title"
```

### E. Multi-File Trim & Merge (`--merge`)

Syntax per part: `FILE`, `FILE@START-END`, `FILE@START-`, or `FILE@-END`.

```powershell
.\.venv\Scripts\python.exe clipper.py `
  --merge "C:\source\12.mp4@02:40-09:42" "C:\source\13.mp4@00:35-" "C:\source\14.mp4@-02:02" `
  --accurate `
  --sequential `
  --out-folder "C:\output\Senua's Saga Hellblade II\12-14 - Researched Title"
```

### F. Force CPU Encoding (if needed)

Pass `--cpu-encode` to skip the GPU encoder and encode directly with `libx264`.

### G. Re-Export AI Clips With Different Settings (no Gemini call)

```powershell
.\.venv\Scripts\python.exe clipper.py `
  --from-report "C:\output\...\07 - Researched Title\clips_report_auto.json" `
  --min-score 8 `
  --max-clip-len 45
```

Settings not passed are reused from the report. If fewer clips are exported than before, the higher-numbered files from the earlier export stay in `vertical/`. The CLI lists them; confirm with the user before deleting any.

### H. Save Thumbnails (`--thumbnail`)

Times are positions **inside the exported clip**, not in the raw recording. Use one moment per clip; `01_*.mp4` saves it for all 4 presets.

```powershell
.\.venv\Scripts\python.exe clipper.py `
  --thumbnail "C:\output\...\02 - Researched Title\horizontal\01.mp4@02:15" `
    "C:\output\...\07 - Researched Title\vertical\01_*.mp4@00:12"
```

If you have not seen the footage, find the moment with a contact sheet first. This one has a tile every 3 seconds, 10 per row, so row 2, tile 4 is `00:39`. Keep `round=up:start_time=0`, otherwise the tiles do not match their times.

```powershell
ffmpeg -y -i "C:\output\...\vertical\01_9x16-1x1-blur.mp4" -vf "fps=1/3:round=up:start_time=0,scale=230:-2,tile=10x3" -frames:v 1 -update 1 "<scratch folder>\sheet.png"
```

Save the sheet outside the video folder and delete it afterwards.

Images go into each video folder's `thumbnails/`. After an AI run, subtract the clip's `start_sec` in `clips_report_auto.json` from a source time to get the clip time.

**Open every saved image before recommending it.** Fast combat frames are often motion-blurred, so if the frame is blurred, dark, or not the scene you described, shift the time by 0.2-1s (`00:12.5` works) and run it again. The new image replaces the old one.

## Stage 6: Verification & Metadata Delivery

1. Verify every expected file exists inside `horizontal/` and/or `vertical/` using `ffprobe` (resolution, codec, duration, audio stream).
2. Confirm no leftover intermediate 16:9 AI highlight files exist in `auto` folders.
3. Confirm `temp/` is empty (all proxies and temporary merge parts deleted).
4. Save one thumbnail moment per clip (template H) and check each image.
5. Write `metadata.md` inside **each** video subfolder using the templates in [`output-structure.md`](output-structure.md).
6. Present a concise summary table with folder links, clip counts, durations, and any notes (e.g., detected crop rectangle, skipped clips if score < `--min-score`, malformed clips skipped with a warning, Gemini `token_usage` from `clips_report_auto.json`).
