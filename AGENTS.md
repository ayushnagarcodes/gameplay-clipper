# Gameplay Clipper — Agent Instructions

This repository uses the open `AGENTS.md` + `.agents/skills/` standard (compatible with Antigravity, OpenAI Codex CLI, Cursor, and Gemini CLI).

For full clipping, vertical export, merge, folder organization, and SEO metadata procedures, load:

- **Skill:** [`.agents/skills/gameplay-clipper-workflow/SKILL.md`](.agents/skills/gameplay-clipper-workflow/SKILL.md)

## Non-Negotiable Guardrails

1. **NEVER modify source files.** Do not rename, move, edit, overwrite, or delete any raw input video file. Only read from source paths and write outputs into the requested output directory (and ephemeral proxies/merge parts inside `temp/`, which must be cleaned up).
2. **Always ask at session start:** Before beginning a new clipping session, confirm whether the user wants **auto title & metadata generation with structured `horizontal/` / `vertical/` folders** (default opt-in unless the user opts out). Also ask whether they want **thumbnails** (off unless they say yes).
3. **Auto/AI clip rule = vertical-only (no 16:9 kept):** Only run the AI auto-detection workflow when the user explicitly says `auto`, `auto clip`, or `ai clip`. In AI mode, export **every distinct vertical preset** (`9x16-crop`, `9x16-4x5-blur`, `9x16-1x1-blur`, `9x16-blur`) into `vertical/` (with `--crop-bars` if the game has baked-in black bars) and **do not keep** intermediate 16:9 AI highlight cuts. Use platform-neutral terminology ("vertical clips", not "Instagram clips").
4. **Manual / merge rule = horizontal 16:9 only:** When the user gives timestamps or merge instructions without saying `auto`/`ai clip`, export **horizontal `16:9` only** into `horizontal/` using `--accurate` for timestamped cuts (NVENC GPU, or VideoToolbox on macOS, with `libx264` CPU fallback) and omit Shorts/Reels metadata from that folder's `metadata.md`.
5. **Sequential filenames + single `metadata.md` per video subfolder:** Export video files strictly numbered (`01.mp4`, `02.mp4` in `horizontal/`; `01_<preset>.mp4` in `vertical/`), and place one `metadata.md` in the parent video subfolder. If the user opted in to thumbnails, find them with `--find-thumbnails --agent-review`, review the frames yourself at full size, and save the best to `thumbnails/` with `--pick`.
6. **Never expose or commit secrets:** Never print or commit `.env`, `GEMINI_API_KEY`, `.venv/`, `temp/`, or `output_clips/`.
7. **Git commits:** Use lowercase conventional commit prefixes (`feat:`, `chore:`, `fix:`).
