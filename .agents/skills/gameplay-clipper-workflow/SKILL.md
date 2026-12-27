---
name: gameplay-clipper-workflow
description: End-to-end clipping, merging, vertical Shorts/Reels formatting, black-bar removal, re-exports, opt-in thumbnails, structured folder organization, and researched YouTube/Instagram title & metadata generation workflow for the gameplay-clipper CLI. Activate at the start of any video clipping session or whenever editing clipping conventions.
compatibility: Requires Python 3.10+, FFmpeg/FFprobe on PATH, and optional NVIDIA GPU (CUDA/NVENC) or Apple Silicon Mac (VideoToolbox) for faster encodes (NVIDIA also speeds up the proxy step). Gemini API key (.env) required only for AI auto-clip mode; thumbnails are reviewed by the agent.
---

# Gameplay Clipper Workflow Skill

This skill defines the complete, repeatable workflow for clipping raw gameplay and video footage with `clipper.py`, organizing outputs into clean `horizontal/` and `vertical/` folders, removing baked-in black bars when present, and generating research-backed titles and platform metadata.

## Companion Reference Docs (same directory)

Read the relevant reference doc before executing that stage:

- [`references/session-workflow.md`](references/session-workflow.md) — Step-by-step intake, instruction parsing (`auto`, ranges, merges), CLI command templates, NVENC/accuracy rules, and QA checks.
- [`references/output-structure.md`](references/output-structure.md) — Exact `horizontal/` and `vertical/` directory layout, sequential naming rules, intermediate 16:9 deletion rule, and `metadata.md` templates.
- [`references/youtube-seo.md`](references/youtube-seo.md) — Research-backed YouTube long-form and Shorts title, description, tags, and Studio field rules (mobile truncation, hook-first naming, walkthrough lookup workflow).
- [`references/instagram-reels.md`](references/instagram-reels.md) — Research-backed Instagram Reels caption, 3–5 hashtag, length, visual framing, and engagement rules for vertical clips.
- [`references/hellblade-2-example.md`](references/hellblade-2-example.md) — Complete real-world 18-video *Senua's Saga: Hellblade II* session example, chapter/boss glossary, and cinemascope `--crop-bars` note.

## Hard Guardrails

1. **Never touch source files:** Never rename, move, overwrite, or delete raw input videos. Output folders and `metadata.md` hold the researched titles—source files stay intact.
2. **Always confirm opt-in at session start:** Ask the user at the start of each new clipping session whether they want **auto title & metadata generation with structured `horizontal/` / `vertical/` folders** (user prefers opt-in by default, opt-out when requested). In the same message, ask whether they also want **thumbnails** (off unless they say yes, because reviewing them uses the agent's own allowance).
3. **Auto/AI clip trigger words:** Only run AI auto-detection when the user explicitly writes `auto`, `auto clip`, or `ai clip`.
4. **Auto/AI clip output rule (vertical-only):** When running AI auto-clip mode, export **every distinct vertical preset** (`9x16-crop`, `9x16-4x5-blur`, `9x16-1x1-blur`, `9x16-blur`) into `vertical/` so the user can pick the best framing manually. **Never keep** intermediate 16:9 AI highlight cuts. The CLI never enlarges the picture and skips presets that would look the same, so expect 2 files per clip from a 1080p recording and 4 from 4K. Don't treat skipped presets as an error. Refer to them as **vertical clips** (platform-neutral; used for both YouTube Shorts and Instagram Reels).
5. **Non-auto output rule (horizontal-only):** Manual cuts and merges without an `auto`/`ai clip` instruction export **16:9 horizontal only** into `horizontal/`. Omit vertical/Shorts/Reels sections from that folder's `metadata.md`.
6. **Black-bar cropping (`--crop-bars`):** Only check/enable `--crop-bars` for **vertical** exports. Most games are true 16:9 and do not need it; cinemascope games (e.g., *Senua's Saga: Hellblade II*) have baked-in letterbox bars that must be removed before creating the foreground crop and blurred backdrop.
7. **Sequential clip filenames:** Export clips numbered strictly in sequence (`01.mp4`, `02.mp4` inside `horizontal/`; `01_<preset>.mp4`, `02_<preset>.mp4` inside `vertical/`). Keep the single `metadata.md` in the parent video subfolder.
8. **Use `--accurate` for timestamped cuts/merges:** Whenever the user specifies explicit timestamps, pass `--accurate` so cuts are frame-exact (`h264_nvenc` GPU first, or `h264_videotoolbox` on macOS, automatic `libx264` CPU fallback). For untrimmed full-file copies with no edit points, lossless `-c copy` is safe and instant.
9. **Never pay for the same analysis twice:** To change score, padding, clip length, or format after an AI run, use `--from-report <folder>/clips_report_auto.json` instead of re-running AI detection.
10. **Thumbnails are opt-in, and you are the reviewer:** Only when the user opted in, follow template H in [`references/session-workflow.md`](references/session-workflow.md): run `--find-thumbnails <report> --agent-review`, judge the shortlist yourself, and finish the best with `--pick`. Always pass `--agent-review`; without it the CLI spends the user's Gemini quota on a job you can do. **Never pick a frame you have not opened at full size**, because small previews hide blur. If nothing is good enough, say so instead of saving a weak one.
11. **Research before naming:** Look up official chapter/mission/boss names (e.g., IGN wikis/walkthroughs) and search-friendly spellings before finalizing folder names, titles, descriptions, and tags.

## Quick Mode Decision Matrix

| User Instruction | CLI Mode | Output Folder | Files Kept | `metadata.md` Sections |
| --- | --- | --- | --- | --- |
| `auto` / `auto clip` / `ai clip` | AI detect + `--all-vertical --sequential` (+ `--crop-bars` if letterboxed) | `<video>/vertical/` | Every distinct vertical preset per clip (`01_<preset>.mp4` ...); **no 16:9 kept** | Vertical (YouTube Shorts + Instagram Reels) |
| Manual timestamps (e.g. `till 8:15`, `6:39 to 9:55`) | `--clips ... --accurate --sequential` | `<video>/horizontal/` | `01.mp4`, `02.mp4`, ... | YouTube long-form only |
| Untrimmed full video (`full`) | `--clips 00:00- --sequential` (lossless copy) | `<video>/horizontal/` | `01.mp4` | YouTube long-form only |
| Multi-file merge (`04 full & 05 till 1:22 -> merge`) | `--merge ... --accurate --sequential` | `<start-end> - <Title>/horizontal/` | `01.mp4` | YouTube long-form only |
| Change score, padding, length, or format of a finished `auto` run | `--from-report <folder>/clips_report_auto.json` + changed flags (no Gemini call) | `<video>/vertical/` | Re-exported vertical clips; ask before deleting leftovers the CLI lists | Update to match the new clips |
| Thumbnails (opt-in) | `--find-thumbnails "<video>/clips_report_<mode>.json" --agent-review`, then the same with `--pick <ids>` | `<video>/thumbnails/` | Up to 3 per clip, e.g. `h01-04.jpg`, `v01-07.jpg` | Embed each image |
| One exact frame the user names | `--thumbnail "<video>/horizontal/01.mp4@02:15"` or `"<video>/vertical/01_*.mp4@00:12"` | `<video>/thumbnails/` | `01.jpg` or `01_<preset>.jpg` | Embed the image and its time |
| Both (`full` + `auto`) | Full copy into `horizontal/` + AI mode into `vertical/` | `<video>/horizontal/` & `<video>/vertical/` | Full 16:9 + every distinct vertical preset for AI highlights (no 16:9 AI cuts) | YouTube long-form + Vertical (Shorts & Reels) |
