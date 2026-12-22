# Real-World Example: Senua's Saga: Hellblade II (18-Video Session)

Demonstrates how `video-clipper` handles a full game playthrough using mixed `auto` (vertical-only), manual range cuts, full copies, multi-file merges, and hybrid (`full` + `auto`) instructions—without ever touching raw source files.

## Game Quirks Discovered

- **Source format:** 18 NVIDIA recordings, AV1 `1920×1080` ~60 fps SDR (`bt709`), 48 kHz stereo AAC, ~12.3 Mbps.
- **Baked-in black bars:** *Hellblade II* renders in **`2.39:1` cinemascope letterboxing** (`1920×802` active picture centered inside `1920×1080`, ~139 px black bars top & bottom). Pass `--crop-bars` on **all vertical exports** so both the foreground crop and blurred backdrop are completely borderless.
- **Subtitles in bottom bar:** Brief subtitles flash inside the bottom bar (`y2 ≈ 1024`). `clipper.py`'s `--crop-bars` uses the **most frequent** `cropdetect` rectangle across 7 sampled frames, cleanly locking onto `crop=1920:802:0:140`.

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
