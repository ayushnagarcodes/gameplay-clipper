# Real-World Example: Senua's Saga: Hellblade II (18-Video Session)

Demonstrates how `gameplay-clipper` handles a full game playthrough using mixed `auto` (vertical-only), manual range cuts, full copies, multi-file merges, and hybrid (`full` + `auto`) instructions—without ever touching raw source files.

> **Recorded with an earlier version of `clipper.py`.** The figures below are kept as measured. Since then: the proxy is `1 fps` instead of `2 fps`, all 4 presets are exported in one pass, reports are saved per mode (`clips_report_auto.json`, ...), Gemini token counts are logged, metadata is written as `metadata.md` with saved thumbnails, and `--max-clip-len` (default `60`) stops neighbouring highlights from chaining. Folder `07`'s single `02:35` clip would now be 3 clips of `44`–`59s`.

## Game Quirks Discovered

- **Source format:** 18 NVIDIA recordings, AV1 `1920×1080` ~60 fps SDR (`bt709`), 48 kHz stereo AAC, ~12.3 Mbps.
- **Baked-in black bars:** *Hellblade II* renders in **`2.39:1` cinemascope letterboxing** (`1920×802` active picture centered inside `1920×1080`, ~139 px black bars top & bottom). Pass `--crop-bars` on **all vertical exports** so both the foreground crop and blurred backdrop are completely borderless.
- **Subtitles in bottom bar:** Brief subtitles flash inside the bottom bar (`y2 ≈ 1024`). `clipper.py`'s `--crop-bars` uses the **most frequent** `cropdetect` rectangle across the recording's sampled frames, cleanly locking onto `crop=1920:802:0:140`.

## IGN Walkthrough Chapter & Glossary Reference

Source: [IGN Senua's Saga: Hellblade 2 Walkthrough](https://www.ign.com/wikis/senuas-saga-hellblade-2/Walkthrough)

| Chapter | Official Name | Key Characters / Bosses / Events |
| --- | --- | --- |
| Chapter 1 | **Reykjanesta** | Shipwreck, storm landing, slavers, **Thorgestr** duel |
| Chapter 2 | **Freyslaug** | Northmen, **Draugr** / **Draugar**, **Fargrimr**, first giant **Illtauga** reveal |
| Chapter 3 | **Rauðhólar** (*Raudholar*) | Red hills, Draugr ambush, searching for Illtauga's secret |
| Chapter 4 | **Huldufólk** (*Huldufolk*) | Hiddenfolk caves, cave creatures/trials, freeing **Illtauga** (*Ingunn*) |
| Chapter 5 | **Bárðarvík** (*Bardarvik*) | Coastal village, **Ástríðr** (*Astridr*) & allies vs Draugr, freeing **Sjávarrisi** (*Saegeirr*) |
| Chapter 6 | **Borgarvirki** | **Goði** (*Aleifr*) fortress, Thorgestr confronts his father, final boss & Senua's inner struggle |

### Canonical Spellings vs Search Variants (for tags/descriptions)

- `Sjávarrisi` → also tag `Sjavarrisi`, `Sjavarisi`, `Sjavarissi`
- `Draugr` (plural: `Draugar`) → avoid "Draugars" in titles
- `Goði` → also tag `Godi`, `Aleifr`
- `Ástríðr` → also tag `Astridr`
- `Rauðhólar` → also tag `Raudholar`
- `Huldufólk` → also tag `Huldufolk`
- `Bárðarvík` → also tag `Bardarvik`
- `Senua's Saga: Hellblade II` → short suffix `Hellblade 2` in titles; full name in description line 1, tags, and Studio Game field

## Original Session Instructions (01–18)

| Source # | Instruction | Mode & Output |
| --- | --- | --- |
| `01` | `auto` *(already had 4 16:9 cuts)* | Convert existing 4 cuts → all 4 vertical presets (`--crop-bars`) in `vertical/`, then delete those 4 intermediate 16:9 MP4s |
| `02` | `till 8:15` | Manual cut `00:00-08:15` (`--accurate`) → `horizontal/01.mp4` |
| `03` | `6:39 to 9:55` | Manual cut `06:39-09:55` (`--accurate`) → `horizontal/01.mp4` |
| `04` + `05` | `04 full & 05 till 1:22 -> merge` | `--merge` (`--accurate`) → `04-05 - .../horizontal/01.mp4` |
| `06` | `2:52 to end` | Manual cut `02:52-end` (`--accurate`) → `horizontal/01.mp4` |
| `07` | `auto` | AI detect → all 4 vertical presets (`--crop-bars`) in `vertical/` (no 16:9 kept) |
| `08` | `0:01 to end` | Manual cut `00:01-end` (`--accurate`) → `horizontal/01.mp4` |
| `09` | `0:22 to 9:45` | Manual cut `00:22-09:45` (`--accurate`) → `horizontal/01.mp4` |
| `10` | `4:42 to end` | Manual cut `04:42-end` (`--accurate`) → `horizontal/01.mp4` |
| `11` | `full` (16:9) + `auto` (vertical) | Full lossless copy → `horizontal/01.mp4` **AND** AI detect → `vertical/` (no 16:9 AI cuts kept) |
| `12` + `13` + `14` | `12: 2:40-9:42`, `13: 0:35-end`, `14: start-2:02` → merge | `--merge` (`--accurate`) → `12-14 - .../horizontal/01.mp4` |
| `15` | `auto` | AI detect → all 4 vertical presets (`--crop-bars`) in `vertical/` (no 16:9 kept) |
| `16` + `17` + `18` | `16 full`, `17 full`, `18: start-2:46` → merge | `--merge` (`--accurate`) → `16-18 - .../horizontal/01.mp4` |

## Session Output & Real-World Metrics

### Deliverables Produced

| Metric | Result |
| --- | --- |
| **Source footage processed** | `18` MP4 files (`13.10 GB`, `152.77 min` / `2h 32m 46s`) — **all untouched** |
| **Organized output folders** | `13` researched, chapter-mapped folders |
| **Horizontal 16:9 clips exported** | `10` files (`13.42 GB`, `100.19 min` / `1h 40m 11s`) — 9 frame-exact `h264` (`h264_nvenc`) + 1 lossless `av1` full copy (`11`) |
| **Vertical 9:16 clips exported** | `52` files (`6.38 GB`, `41.07 min` total across 4 presets) — `13` AI highlights × `4` borderless presets (`1080×1920`, `h264`, `0` errors) |
| **Black-bar auto-crops** | `100%` of vertical clips (`13/13` highlights) locked onto `crop=1920:802:0:140` |
| **Intermediate 16:9 AI cuts left behind** | `0` (all deleted per vertical-only rule) |
| **Researched `metadata.txt` files** | `13` (`1` per folder — titles ≤ 60 chars, IGN chapter/boss glossary, YouTube descriptions/tags/Studio notes, Instagram Reels captions/5-tag sets where applicable) |
| **Temp files left behind (`temp/`)** | `0` (all proxies, merge parts, and remote Gemini files deleted) |

### Per-Folder Output Breakdown

| Folder | Horizontal (`horizontal/01.mp4`) | Vertical (`vertical/`) | `metadata.txt` Scope |
| --- | --- | --- | --- |
| `01 - Reykjanesta Shipwreck & Beach Duels` | — *(4 prior 16:9 cuts removed)* | `16` files (`01`–`04` × 4 presets) | Vertical (YT Shorts + IG Reels) |
| `02 - Thorgestr Boss Fight (Reykjanesta)` | `495s` (`08:15`, `h264`, `1,234.7 MB`) | — | Horizontal (YT only) |
| `03 - Northmen Ambush Fight (Reykjanesta)` | `196s` (`03:16`, `h264`, `612.5 MB`) | — | Horizontal (YT only) |
| `04-05 - Draugr Village & Escape with Fargrimr` | `682.15s` (`11:22`, `h264`, `1,543.7 MB`) | — | Horizontal (YT only) |
| `06 - First Giant Illtauga Reveal (Raudholar)` | `428.35s` (`07:08`, `h264`, `931.5 MB`) | — | Horizontal (YT only) |
| `07 - Draugr Camp Battle (Raudholar)` | — | `4` files (`01` merged `02:35` × 4 presets) | Vertical (YT Shorts + IG Reels) |
| `08 - Huldufolk Cave & Hidden Creatures` | `599.25s` (`09:59`, `h264`, `1,430.6 MB`) | — | Horizontal (YT only) |
| `09 - Freeing Illtauga (Fire Giant)` | `563s` (`09:23`, `h264`, `1,751.9 MB`) | — | Horizontal (YT only) |
| `10 - Sea Giant Sjavarrisi Mystery (Bardarvik)` | `318.3s` (`05:18`, `h264`, `807.9 MB`) | — | Horizontal (YT only) |
| `11 - Fighting Draugr with Allies (Bardarvik)` | `600.38s` (`10:00`, lossless `av1`, `836.5 MB`) | `16` files (`01`–`04` × 4 presets) | Hybrid (YT + YT Shorts + IG Reels) |
| `12-14 - Freeing Sjavarrisi (Sea Giant)` | `922.97s` (`15:23`, `h264`, `2,431.5 MB`) | — | Horizontal (YT only) |
| `15 - Godi's Men Battle (Borgarvirki)` | — | `16` files (`01`–`04` × 4 presets) | Vertical (YT Shorts + IG Reels) |
| `16-18 - Thorgestr, Godi Boss Fight & Ending` | `1,205.95s` (`20:06`, `h264`, `2,162.9 MB`) | — | Horizontal (YT only) |

### Runtime & Compute Breakdown

*Hardware: NVIDIA RTX 5060 (`-hwaccel cuda` proxy decode + `h264_nvenc` encodes, AV1 CPU decode via `libdav1d`), `gemini-3.8-flash`.*

| Stage | Duration | Notes |
| --- | --- | --- |
| Prior AI scan of `01` (`auto`) | `2m 49s` | Proxy `22.07 MB` → Gemini analysis → 4 highlights |
| `01` vertical exports (16 files) | `3m 11s` | 4 pre-cut clips × 4 borderless presets (`--crop-bars`) |
| AI `auto` batch (`07`, `11`, `15`) | `17m 25s` | 3 proxies (`29.97 MB`, `20.78 MB`, `16.51 MB`) → 9 highlights × 4 presets (`36` files) |
| Manual & merge batch (`02`–`18`) | `26m 58s` | 9 NVENC frame-exact trims/merges + 1 instant lossless copy (`11`); ran concurrently with the AI batch |
| **Total wall-clock batch time** | **`30m 37s`** | Overlapping jobs (`01` + AI batch + manual/merge batch); **`~33.5 min`** including the earlier `01` AI scan |

### Gemini API Token Usage (Estimated)

- **Only `4` of `18` videos called Gemini** (`01`, `07`, `11`, `15` — `40.0 min` total). The other `14` source files used **`0` Gemini API tokens**.
- **Proxy upload footprint:** `89.33 MB` total (`22.07` + `29.97` + `20.78` + `16.51 MB`), deleted immediately after each run.
- **Estimated token consumption:** *Exact `usage_metadata` counts were not logged by `clipper.py` during this run.* Based on Google's documented default static video rate (`~100 tokens/sec` at 1 FPS default low resolution, `~6,000 tokens/min`):
  - **Video input (4 × ~10-min videos):** `~240,000` tokens (`~60,000` per video)
  - **Prompt + structured JSON output:** `~5,000–15,000` tokens combined *(approximate)*
  - **Estimated total (`gemini-3.8-flash`):** **`~245k–255k` tokens** total across all 4 AI scans

### Approximate Manual Time Saved

| Task Done Manually (Premiere / CapCut / Browser) | Typical Manual Time | Automated / Assisted Time |
| --- | --- | --- |
| Scrubbing 40 min of raw footage to pick 13 highlight moments (`01`, `07`, `11`, `15`) | ~1.5–2.0 hrs | ~5 min review (AI detected) |
| Removing 2.39:1 black bars & exporting 52 vertical files (4 layout variants × 13 clips) | ~2.0–3.0 hrs | Unattended (inside `30m 37s` batch) |
| Frame-exact trimming, multi-file merging & exporting 10 horizontal videos (`100 min` total) | ~1.5–2.5 hrs | Unattended (inside `30m 37s` batch) |
| Researching IGN chapters/Norse spellings + writing 13 SEO `metadata.txt` files & organizing folders | ~1.0–1.5 hrs | ~2–3 min agent research + write |
| **Total** | **~6.0–9.0 hrs active work** | **~5 min user effort** + `~33.5 min` background run |

*(Time-saved figures are conservative estimates based on standard manual NLE editing and metadata workflows; actual savings depend on editor speed and machine hardware.)*
