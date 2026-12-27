# Output Structure & Naming Specification

Defines the exact folder hierarchy, filename conventions, intermediate cleanup rules, and `metadata.md` templates for `gameplay-clipper`.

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
    │   ├── thumbnails\                       # Only if opted in: h01-04.jpg, v01-07.jpg, ...
    │   └── metadata.md                       # Vertical metadata (YouTube Shorts + Instagram Reels)
    ├── 02 - <Researched Title>\              # manual horizontal video
    │   ├── horizontal\
    │   │   └── 01.mp4
    │   ├── clips_report_manual.json
    │   ├── thumbnails\                       # Only if opted in: h01-04.jpg, v01-07.jpg, ...
    │   └── metadata.md                       # YouTube long-form metadata only
    ├── 04-05 - <Researched Title>\           # merged horizontal video
    │   ├── horizontal\
    │   │   └── 01.mp4
    │   ├── clips_report_merge.json
    │   ├── thumbnails\                       # Only if opted in: h01-04.jpg, v01-07.jpg, ...
    │   └── metadata.md                       # YouTube long-form metadata only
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
        ├── thumbnails\                       # Only if opted in: h01-04.jpg, v01-07.jpg, ...
        └── metadata.md                       # Both Horizontal (YT) + Vertical (YT Shorts & IG Reels)
```

## 2. Rules

- **Source file safety:** Raw source recordings are strictly read-only. Only output subfolders use researched titles.
- **Sequential clip filenames:**
  - Inside `horizontal/`: `01.mp4`, `02.mp4`, ... (no slug, no score tag).
  - Inside `vertical/`: `01_<preset>.mp4`, `02_<preset>.mp4`, ... where `<preset>` is `9x16-crop`, `9x16-4x5-blur`, `9x16-1x1-blur`, or `9x16-blur`. Presets that would look the same are not exported, so a 1080p recording gives only `9x16-1x1-blur` and `9x16-blur`.
- **Single `metadata.md` per video subfolder:** All clip metadata for that video folder lives in one file: `<video-folder>/metadata.md`.
- **Thumbnails (opt-in):** Up to 3 per clip in `thumbnails/`, named by clip and candidate: `h01-04.jpg` is candidate 4 of horizontal clip 01, `v01-07.jpg` is candidate 7 of vertical clip 01, and `t07m46s-05.jpg` came from a search around 07:46. `--thumbnail` saves `01.jpg` or `01_<preset>.jpg`. The shortlist in `thumbnails/candidates/` can be deleted once the user has chosen.
- **Older folders** may still have a `metadata.txt`. Leave it as is unless the user asks to convert it.
- **One report per mode:** `clips_report_auto.json`, `clips_report_manual.json`, or `clips_report_merge.json`, so hybrid folders keep both. Keep `clips_report_auto.json`: `--from-report` needs it. Older folders may still have a single `clips_report.json`, which `--from-report` also accepts if it came from an AI run.
- **No 16:9 AI highlight leftovers:** In `auto` / `ai clip` mode, export only the `vertical/` folder. Delete any intermediate 16:9 AI highlight files (never raw source files).
- **Merged folder naming:** Use the source index range, e.g., `04-05 - <Researched Title>`, `12-14 - <Researched Title>`, `16-18 - <Researched Title>`.
- **Platform-neutral vertical naming:** Call vertical assets **vertical clips** (used for both YouTube Shorts and Instagram Reels), not platform-specific names like "Instagram clips".
- **Skip unused sections in `metadata.md`:** If a folder has no vertical clips, do **not** include Shorts/Reels instructions in its `metadata.md`.

## 3. Windows Folder Name Safety

Avoid characters illegal on Windows paths (`<`, `>`, `:`, `"`, `/`, `\`, `|`, `?`, `*`). Replace `:` or `|` with `-` in folder names (while keeping `|` or `:` inside `metadata.md` titles!).

## 4. `metadata.md` Templates

Write real Markdown so the file previews cleanly. Two rules:

- Put every field the user pastes somewhere (titles, descriptions, captions, tags, hashtags) in its own `text` code block. It stays exactly as typed and gets a copy button in most viewers.
- Embed saved thumbnails with relative paths (`thumbnails/h01-04.jpg`), best first, so the preview still works if the folder is moved. Leave the thumbnail lines out if the user did not opt in or no frame was good enough.

### Template A: Horizontal Only (YouTube Long-Form)

````markdown
# <Researched Title>

- **Source:** <original source filename(s) & trim/merge spec>
- **Chapter / arc:** <Chapter # and official name>
- **Format:** Horizontal 16:9 (YouTube)

## Clip 01

`horizontal/01.mp4` · <MM:SS>

![Clip 01 thumbnail, option 1](thumbnails/h01-04.jpg)

**Thumbnail options:**

1. `thumbnails/h01-04.jpg` (recommended): <what it shows and why it works>
2. `thumbnails/h01-09.jpg`: <what it shows>

### Title

```text
<Action/Event Hook> | <Short Game Name>
```

### YouTube description

```text
<First 100-150 chars: full official game name + exact chapter/scene/boss context.>
<1-2 concise sentences summarizing what happens in the video (no fluff, no spoilers unless inherent).>

<3-5 focused hashtags>
```

### YouTube tags

```text
<Full Official Game Name>, <Short Name>, <Alt Spelling>, <Chapter Name>, <Boss/Character>, <Event Keywords>
```

### YouTube Studio

- **Category:** Gaming
- **Game title:** <Exact official game title>
- **Made for kids:** No (verify rating/violence context)
- **Suggested playlist:** <Game Name - Full Gameplay / Boss Fights>
````

### Template B: Vertical Only (YouTube Shorts + Instagram Reels)

````markdown
# <Researched Title>

- **Source:** <original source filename>
- **Chapter / arc:** <Chapter # and official name>
- **Format:** Vertical 9:16 (1080x1920), <number> presets per clip in `vertical/`

> Pick your preferred preset (start with `9x16-1x1-blur`) and delete the unused variants if desired.

## Clip 01

`vertical/01_*.mp4` · Source window <MM:SS> to <MM:SS> · Hype <score>/10

| Cover 1 (recommended) | Cover 2 | Cover 3 |
| --- | --- | --- |
| ![cover 1](thumbnails/v01-07.jpg) | ![cover 2](thumbnails/v01-02.jpg) | ![cover 3](thumbnails/v01-11.jpg) |
| <what it shows> | <what it shows> | <what it shows> |

**Why this moment works (first 3s):** <Brief cue on the action/visual/audio peak>

### Title

Same title for YouTube Shorts and Instagram Reels, <= 60 characters.

```text
<Punchy Action Hook> | <Short Game Name>
```

### YouTube Shorts

Description:

```text
<1-2 concise lines including full official game name + moment context.>
#Shorts #<GameTag> #<EventTag> #<GenreTag>
```

Tags:

```text
<Comma-separated keywords & alternate spellings>
```

- **Category:** Gaming
- **Game title:** <Exact official game title>
- **Length:** <= 3:00 (15-45s performs best)

### Instagram Reels

Caption, 2-4 concise sentences, 50-100 words max, with at most 5 hashtags:

```text
<Hook line matching the clip title.>
<1-2 sentences describing the moment with full game name & key search terms.>
<Light engagement prompt (save/share/rate), optional.>

#<broad> #<game> #<community/clips> #<character/event> #<platform-or-genre>
```

- **Audio:** Keep original game audio loud and clean (no mic commentary).
- **Posting tip:** Gaming engagement tends to cluster late afternoon to evening (4-7 PM EST / 9 PM-12 AM UTC).
````

### Template C: Hybrid Folder (Both Horizontal + Vertical)

Use one `# <Researched Title>` heading, then a `## Horizontal` section with the Template A clip blocks and a `## Vertical` section with the Template B clip blocks (clip headings become `###`, field headings `####`).
