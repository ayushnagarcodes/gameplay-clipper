# Output Structure & Naming Specification

Defines the exact folder hierarchy, filename conventions, intermediate cleanup rules, and `metadata.txt` templates for `gameplay-clipper`.

## 1. Folder Hierarchy

```text
<output-root>\
└── <Game Name>\
    ├── 01 - <Researched Title>\              # auto-only video
    │   ├── vertical\
    │   │   ├── 01_9x16-crop.mp4
    │   │   ├── 01_9x16-4x5-blur.mp4
    │   │   ├── 01_9x16-1x1-blur.mp4
    │   │   ├── 01_9x16-blur.mp4
    │   │   ├── 02_9x16-crop.mp4
    │   │   └── ...
    │   ├── clips_report_auto.json
    │   └── metadata.txt                      # Vertical metadata (YouTube Shorts + Instagram Reels)
    ├── 02 - <Researched Title>\              # manual horizontal video
    │   ├── horizontal\
    │   │   └── 01.mp4
    │   ├── clips_report_manual.json
    │   └── metadata.txt                      # YouTube long-form metadata only
    ├── 04-05 - <Researched Title>\           # merged horizontal video
    │   ├── horizontal\
    │   │   └── 01.mp4
    │   ├── clips_report_merge.json
    │   └── metadata.txt                      # YouTube long-form metadata only
    └── 11 - <Researched Title>\              # hybrid (full horizontal + auto vertical)
        ├── horizontal\
        │   └── 01.mp4
        ├── vertical\
        │   ├── 01_9x16-crop.mp4
        │   ├── 01_9x16-4x5-blur.mp4
        │   ├── 01_9x16-1x1-blur.mp4
        │   ├── 01_9x16-blur.mp4
        │   └── ...
        ├── clips_report_auto.json + clips_report_manual.json
        └── metadata.txt                      # Both Horizontal (YT) + Vertical (YT Shorts & IG Reels)
```

## 2. Rules

- **Source file safety:** Raw source recordings are strictly read-only. Only output subfolders use researched titles.
- **Sequential clip filenames:**
  - Inside `horizontal/`: `01.mp4`, `02.mp4`, ... (no slug, no score tag).
  - Inside `vertical/`: `01_<preset>.mp4`, `02_<preset>.mp4`, ... where `<preset>` is `9x16-crop`, `9x16-4x5-blur`, `9x16-1x1-blur`, or `9x16-blur`.
- **Single `metadata.txt` per video subfolder:** All clip metadata for that video folder lives in one file: `<video-folder>/metadata.txt`.
- **One report per mode:** `clips_report_auto.json`, `clips_report_manual.json`, or `clips_report_merge.json`, so hybrid folders keep both. Keep `clips_report_auto.json`: `--from-report` needs it. Older folders may still have a single `clips_report.json`, which `--from-report` also accepts if it came from an AI run.
- **No 16:9 AI highlight leftovers:** In `auto` / `ai clip` mode, export only the `vertical/` folder. Delete any intermediate 16:9 AI highlight files (never raw source files).
- **Merged folder naming:** Use the source index range, e.g., `04-05 - <Researched Title>`, `12-14 - <Researched Title>`, `16-18 - <Researched Title>`.
- **Platform-neutral vertical naming:** Call vertical assets **vertical clips** (used for both YouTube Shorts and Instagram Reels), not platform-specific names like "Instagram clips".
- **Skip unused sections in `metadata.txt`:** If a folder has no vertical clips, do **not** include Shorts/Reels instructions in its `metadata.txt`.

## 3. Windows Folder Name Safety

Avoid characters illegal on Windows paths (`<`, `>`, `:`, `"`, `/`, `\`, `|`, `?`, `*`). Replace `:` or `|` with `-` in folder names (while keeping `|` or `:` inside `metadata.txt` titles!).

## 4. `metadata.txt` Templates

### Template A: Horizontal Only (YouTube Long-Form)

```text
================================================================================
SOURCE: <original source filename(s) & trim/merge spec>
CHAPTER / ARC: <Chapter # and official name>
FORMAT: Horizontal 16:9 (YouTube)
================================================================================

CLIP 01  |  horizontal/01.mp4  |  Duration: <MM:SS>
--------------------------------------------------------------------------------
Title (shared across platforms, <= 60 chars):
<Action/Event Hook> | <Short Game Name>

YouTube Description:
<First 100-150 chars: full official game name + exact chapter/scene/boss context.>
<1-2 concise sentences summarizing what happens in the video (no fluff, no spoilers unless inherent).>

<3-5 focused hashtags>

YouTube Tags (paste into Tags field):
<Full Official Game Name>, <Short Name>, <Alt Spelling>, <Chapter Name>, <Boss/Character>, <Event Keywords>

YouTube Studio Notes:
- Category: Gaming
- Game Title: <Exact official game title>
- Made for Kids: No (verify rating/violence context)
- Thumbnail frame idea: <Suggested timestamp / visual moment>
- Suggested playlist: <Game Name - Full Gameplay / Boss Fights>
```

### Template B: Vertical Only (YouTube Shorts + Instagram Reels)

```text
================================================================================
SOURCE: <original source filename>
CHAPTER / ARC: <Chapter # and official name>
FORMAT: Vertical 9:16 (1080x1920) — 4 presets per clip in vertical/
NOTE: Pick your preferred preset (recommended starting check: 9x16-1x1-blur or 9x16-4x5-blur) and delete unused variants if desired.
================================================================================

CLIP 01  |  vertical/01_*.mp4  |  Source window: <MM:SS -> MM:SS>  |  Hype: <score>/10
--------------------------------------------------------------------------------
Title (same title for YouTube Shorts & Instagram Reels, <= 60 chars):
<Punchy Action Hook> | <Short Game Name>

Why this moment works (first-3s hook note):
<Brief cue on the action/visual/audio peak>

--- YOUTUBE SHORTS ---
Description:
<1-2 concise lines including full official game name + moment context.>
#Shorts #<GameTag> #<EventTag> #<GenreTag>

Tags:
<Comma-separated keywords & alternate spellings>

Studio Notes:
- Category: Gaming | Game Title: <Exact official game title>
- Cover frame: <Suggested moment>
- Note: Keep aspect ratio 9:16 (duration <= 3:00; 15-45s performs best).

--- INSTAGRAM REELS ---
Caption (2-4 concise sentences, 50-100 words max, SEO keywords integrated naturally):
<Hook line matching the clip title.>
<1-2 sentences describing the moment with full game name & key search terms.>
<Light engagement prompt (save/share/rate) — optional.>

Hashtags (MAX 5 — strict rule):
#<broad> #<game> #<community/clips> #<character/event> #<platform-or-genre>

Reels Notes:
- Cover image: Pick a crisp high-contrast frame in the center 1:1/4:5 safe zone (keep clear of bottom 25% & right 15% UI).
- Audio: Keep original game audio loud and clean (no mic commentary).
- Posting tip: Peak gaming engagement tends to cluster late afternoon to evening (4-7 PM EST / 9 PM-12 AM UTC).
```

### Template C: Hybrid Folder (Both Horizontal + Vertical)

Include the **Horizontal (`horizontal/01.mp4`)** block using Template A first, followed by a divider and each **Vertical (`vertical/01_*.mp4`, ...)** block using Template B.
