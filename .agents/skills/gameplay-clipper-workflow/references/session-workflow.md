# Session Workflow Playbook

Step-by-step procedure for running a complete clipping session using `clipper.py`.

## Stage 1: Session Intake & Opt-In Confirmation

At the start of a new clipping session, always ask/confirm:

1. **Title & metadata opt-in:** Do you want auto title & metadata generation (`metadata.md` per video subfolder) with structured `horizontal/` and `vertical/` folders?
2. **Thumbnails opt-in (off unless they say yes):** Do you want me to find thumbnails for the clips? I review the frames myself, which uses your agent allowance and no Gemini quota.
3. **Source & output paths:** Confirm the raw footage folder (read-only) and target output root (e.g., `C:\Users\ayush\Videos\gameplay-clipper\<Game Name>`).
4. **Black bars check (only if any `auto` / vertical clip is requested):** Note whether the game has baked-in letterbox/pillarbox bars (if unsure, run a quick `cropdetect` check on one clip).

> **Reminder:** Never rename, move, or edit raw source files.

## Stage 2: Inventory & Instruction Parsing

1. List all files in the source folder (sorted numerically/alphabetically) and map each serial number (`01`, `02`, ...) to its exact filename.
2. Check if any output folders already exist (resume work instead of re-running completed AI detections unless asked). If a folder has a `clips_report_auto.json`, continue with `--from-report` (template G), including after a failed export or a `--dry-run`.
3. Classify every instruction:
   - `auto` / `auto clip` / `ai clip` → AI highlight detection → **vertical-only** (every distinct preset in `vertical/`, **no 16:9 kept**).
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

If the session includes any vertical export, check one representative video with `cropdetect` (or let `--crop-bars` detect them):

```powershell
ffmpeg -hide_banner -ss 00:05:30 -i "source.mp4" -frames:v 10 -vf "cropdetect=limit=24:round=2:reset=0" -an -f null -
```

- If active height/width is smaller than the container (e.g. `1920x802` inside `1920x1080` for 2.39:1 cinemascope), pass `--crop-bars` on vertical exports.
- `clipper.py`'s `--crop-bars` samples 21 evenly spaced positions across the whole recording and takes the **most frequent** crop box (tie-breaking toward larger area), so dark scenes, fades, and brief subtitles inside black bars do not skew detection. Clips that fill the frame, such as full-screen cutscenes, are left uncropped.

## Stage 5: CLI Command Templates

Run from the repository root with `.venv\Scripts\python.exe` (macOS: `.venv/bin/python`, `\` instead of a backtick for line continuation).

### A. AI Auto-Clip (vertical-only, every distinct preset, no 16:9 kept)

```powershell
.\.venv\Scripts\python.exe clipper.py "C:\source\07 - Fight.mp4" `
  --game "Senua's Saga: Hellblade II" `
  --crop-bars `
  --sequential `
  --out-folder "C:\output\Senua's Saga Hellblade II\07 - Researched Title"
```

*(AI mode defaults to `--all-vertical`, saving `01_9x16-1x1-blur.mp4`, `01_9x16-blur.mp4`, ... inside `vertical/` and keeping zero 16:9 AI highlight files. Taller recordings, such as 4K, also get `9x16-4x5-blur` and `9x16-crop`.)*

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

After verifying the vertical files exist and pass `ffprobe`, remove the old **intermediate output** 16:9 highlight MP4s (never delete raw source files!).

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

### H. Find Thumbnails (opt-in, `--find-thumbnails`)

Only when the user asked for thumbnails. The CLI scans the raw recording and shortlists frames locally, and **you review them**. Always pass `--agent-review`, so no Gemini quota is used.

**1. Shortlist** 12 frames per clip. Pass the clip report, so frames come from the recording instead of the cropped exports. If the recording has moved, pass its path first.

```powershell
.\.venv\Scripts\python.exe clipper.py --find-thumbnails "C:\output\...\07 - Researched Title\clips_report_auto.json" --agent-review
```

The 12 come from all parts of the clip, and blurry, very dark, blown-out, and symbol-covered frames rank lower. Add `--thumb-style cinematic` to prefer still frames, or `--thumb-style action` to allow more movement (default: `balanced`).

For a merged video, pass the merged file instead: `--find-thumbnails "...\horizontal\01.mp4"`. The whole range is decoded, so expect a long clip to take a while.

**2. Look at the contact sheet**, `thumbnails/candidates/<clip>-sheet1.jpg`. Frames run left to right, then down, in ID order: the sixth tile of `v02` is `v02-06`. Note 3-5 finalists.

**3. Open every finalist at full size** (`candidates/v02-06.jpg`). This step is not optional: motion blur and hidden faces do not show on the sheet. Reject a frame if:

- the character, face, or weapon is blurred, smeared, or glitched (sharp sparks do not make up for a blurred subject)
- hair, a hand, an object, or an effect covers the face or the main action
- nothing is happening: walking, an empty view, or a back view with no action
- it is too dark to read at phone size

**4. If none pass, loop:**

- For a great moment with a bad frame, search around it: `--find-thumbnails "<recording>@07:46.5-07:47.5" --agent-review --out-folder "<video folder>"`. These IDs start with `t`, such as `t07m46s-05`.
- For new moments, run step 1 again with `--round 2`, then `--round 3`. Keep the same `--thumb-style`, or frames can repeat.
- After round 3, tell the user the clip has no good thumbnail. Quiet clips often don't. Offer a frame from a neighbouring clip of the same scene.

**5. Finish the best, up to 3 per clip.** The number after `@` is where the action is, from `0` (left edge) to `1` (right edge); the default is `0.5`.

```powershell
.\.venv\Scripts\python.exe clipper.py --find-thumbnails "C:\output\...\07 - Researched Title\clips_report_auto.json" --pick v01-02 v02-08@0.45
```

This removes black bars, crops around the action, lifts dark frames, and saves `thumbnails/v02-08.jpg`. Horizontal clips get a 16:9 image, up to 1920x1080 and never enlarged. Vertical clips get a 1080x1920 cover in the `9x16-1x1-blur` layout; add `--format 9x16-4x5-blur` or another preset to change it. A `t` candidate is 16:9 unless you pass `--format`.

**6. Open the finished images** and check the crop did not cut off the action. If it did, change the position and pick again. Then embed them in `metadata.md` and let the user choose.

`thumbnails/candidates/` is only working material. Offer to delete it once the user has chosen.

**One exact frame:** when the user names the moment, use `--thumbnail "<clip>@<time>"` instead. The time is inside the exported clip, and `01_*.mp4` saves it for every preset. It saves the frame as it is, bars included.

## Stage 6: Verification & Metadata Delivery

1. Verify every expected file exists inside `horizontal/` and/or `vertical/` using `ffprobe` (resolution, codec, duration, audio stream).
2. Confirm no leftover intermediate 16:9 AI highlight files exist in `auto` folders.
3. Confirm `temp/` is empty (all proxies and temporary merge parts deleted).
4. If the user opted in, find thumbnails (template H).
5. Write `metadata.md` inside **each** video subfolder using the templates in [`output-structure.md`](output-structure.md).
6. Present a concise summary table with folder links, clip counts, durations, and any notes (e.g., detected crop rectangle, skipped clips if score < `--min-score`, malformed clips skipped with a warning, Gemini `token_usage` from `clips_report_auto.json`).
